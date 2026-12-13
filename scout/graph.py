"""One bounded StateGraph. Checkpoints contain only plain JSON-compatible values."""

from datetime import UTC, datetime
from functools import partial
from operator import add
from typing import Annotated, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send, interrupt
from pydantic import ValidationError

from .analytics import aggregate, folded, limited_matches, scoped_analyses
from .config import COUNTRIES, Limits
from .model import batches, extract
from .normalise import LOCAL_CURRENCY, identities, normalise
from .provider import ProviderError, jobs_tool
from .reliability import MAX_CALLS, STOP, classify, current_budget, diagnose
from .report import make_brief
from .schema import SearchLog, SearchPlan, SearchQuery, Status


def merge_analyses(left: dict, right: dict) -> dict:
    """Each ID counts once. Disagreement from duplicate delivery becomes unknown."""
    merged = dict(left)
    for pid, analysis in right.items():
        if pid in merged and merged[pid] != analysis:
            analysis = {
                "id": pid,
                "relevance": "unknown",
                "reason": "Conflicting extraction results.",
                "skills": [],
            }
        merged[pid] = analysis
    return merged


def merge_warnings(left: list[str], right: list[str]) -> list[str]:
    return sorted(set(left) | set(right))


def high_water(left: int, right: int) -> int:
    return max(left, right)


class State(TypedDict, total=False):
    model_calls: Annotated[int, high_water]
    diagnostics: Annotated[list[dict], add]
    retry_count: int
    limited: dict[str, dict]
    approval: str
    declined: bool
    preferred_currency: str | None
    original: str
    as_of: str
    review: bool
    exchanges: list[dict]
    request: dict
    plan: dict
    minimum: int
    round: int
    query: dict
    page: int
    size: int
    logs: list[dict]
    keys: list[str]
    postings: dict[str, dict]
    new_ids: list[str]
    analyses: Annotated[dict[str, dict], merge_analyses]
    warnings: Annotated[list[str], merge_warnings]
    more: bool
    stopped: bool
    relevant_count: int
    metrics: dict
    brief: dict
    status: Status


def start_state(original: str, review=False, as_of=None) -> State:
    return State(
        original=original,
        review=review,
        as_of=as_of or datetime.now(UTC).isoformat(),
        exchanges=[],
        round=1,
        logs=[],
        keys=[],
        postings={},
        analyses={},
        warnings=[],
        status="running",
        stopped=False,
    )


def thread(thread_id):
    return {"configurable": {"thread_id": thread_id}, "recursion_limit": 100}


def fail(s, status, reason):
    return {"status": status, "warnings": [*s["warnings"], reason]}


def options(s: State, limits: Limits) -> list[SearchQuery]:
    req, plan = s["request"], s["plan"]
    seen = {(folded(log["query"]["title"]), log["query"]["days"]) for log in s["logs"]}
    days = plan["days"]
    titles = plan["titles"]
    if not seen:
        titles = titles[:1]
    if s["round"] >= 3 or all((folded(t), days) in seen for t in titles):
        days = min(limits.extended_days, req.get("max_age_days") or limits.extended_days)
    return [
        SearchQuery(
            title=t,
            country=req["country"],
            location=req["location"],
            days=days,
            geography=req["geography"],
        )
        for t in titles
        if (folded(t), days) not in seen
    ]


def build_graph(brain, provider, checkpointer, limits=None):
    limits = limits or Limits()

    def understand(s):
        if not 0 < len(s["original"].strip()) <= 2000:
            return fail(s, "needs_input", "Enter a hiring request between 1 and 2,000 characters.")
        try:
            req = brain.intake(s["original"], s["exchanges"])
        except Exception as exc:
            return fail(s, "analysis_failed", str(classify(exc)))
        if not req.questions:
            if not req.role:
                req.questions.append("Which occupation and discipline are you hiring for?")
            if not req.location or not req.country:
                req.questions.append("Which city or region and country should the search cover?")
        if (
            not req.currency
            and s.get("preferred_currency")
            and s["preferred_currency"] == LOCAL_CURRENCY.get(req.country)
        ):
            req.currency = s["preferred_currency"]
            req.assumptions = [
                *req.assumptions[:5],
                f"Applied saved currency preference ({req.currency}).",
            ]
        updates = {"request": req.model_dump()}
        if req.questions and len(s["exchanges"]) >= 2:
            updates.update(
                fail(
                    s,
                    "needs_input",
                    "The hiring scope is still unclear. Start again with one role and location.",
                )
            )
        elif not req.questions and req.country not in COUNTRIES:
            updates.update(
                fail(
                    s,
                    "unsupported_country",
                    "The selected country is outside this provider's coverage.",
                )
            )
        return updates

    def clarify(s):
        reply = interrupt({"kind": "clarification", "questions": s["request"]["questions"]})
        if isinstance(reply, dict) and reply.get("action") == "cancel":
            return {"status": "cancelled"}
        answer = reply.get("answer", "") if isinstance(reply, dict) else ""
        if not isinstance(answer, str) or not 0 < len(answer.strip()) <= 2000:
            return fail(s, "needs_input", "A clarification answer must contain 1–2,000 characters.")
        return {
            "exchanges": [
                *s["exchanges"],
                {"questions": s["request"]["questions"], "answer": answer.strip()},
            ]
        }

    def plan(s):
        warnings = list(s["warnings"])
        try:
            equivalents = brain.titles(s["request"]).equivalents
        except Exception:
            equivalents = []
            warnings.append("Title planning was unavailable. The requested title was retained.")
        titles = {folded(s["request"]["role"]): s["request"]["role"]}
        for title in equivalents:
            titles.setdefault(folded(title), title)
        days = min(limits.days, s["request"].get("max_age_days") or limits.days)
        p = SearchPlan(titles=list(titles.values()), target=limits.target, days=days)
        return {"plan": p.model_dump(), "minimum": limits.sufficient, "warnings": warnings}

    def approve(s):
        reply = interrupt({"kind": "plan", "request": s["request"], "plan": s["plan"]})
        if isinstance(reply, dict) and reply.get("action") == "cancel":
            return {"status": "cancelled"}
        try:
            if reply.get("action") != "approve":
                raise ValueError
            p = SearchPlan.model_validate({**s["plan"], **reply.get("edits", {})})
            if not set(p.titles) <= set(s["plan"]["titles"]) or p.days != s["plan"]["days"]:
                raise ValueError
        except (ValueError, TypeError, AttributeError, ValidationError):
            return fail(
                s,
                "needs_input",
                "Plan edits must use the offered titles and a target from 1 to 300.",
            )
        return {"plan": p.model_dump()}

    def choose(s):
        candidates = options(s, limits)
        size = min(limits.page_size, limits.records - sum(x["retrieved"] for x in s["logs"]))
        tool = jobs_tool(provider.page, 1, size)
        data = {
            "hiring_request": s["request"],
            "plan": s["plan"],
            "round": s["round"],
            "allowed": [q.model_dump() for q in candidates],
            "previous_pages": s["logs"],
            "relevant_so_far": s.get("relevant_count", 0),
        }
        for attempt in range(1, 3):
            try:
                query = brain.choose(tool, data)
                if query not in candidates:
                    raise ValueError
                return {"query": query.model_dump(), "page": 1, "size": size}
            except Exception as exc:
                failure = classify(exc)
                diagnose(failure, getattr(brain, "chat", brain), 0, attempt, "search")
                if failure.category in STOP:
                    break
                data["feedback"] = "Return one unused query exactly as offered in allowed."
        message = (
            str(failure)
            if failure.category != "invalid"
            else "The model did not produce an authorized tool call after one repair."
        )
        return {
            **fail(s, "running" if s["analyses"] else "analysis_failed", message),
            "stopped": True,
        }

    def confirm(s: State, config: RunnableConfig):
        if not getattr(provider, "require_fetch_confirmation", False):
            return {"approval": ""}
        reply = interrupt(
            {
                "kind": "quota",
                "query": s["query"],
                "page": s["page"],
                "size": s["size"],
                "round": s["round"],
                "relevant": s.get("relevant_count", 0),
            }
        )
        if reply != {"action": "fetch_once"}:
            if not s["logs"]:
                return {"status": "cancelled"}
            return {
                "stopped": True,
                "declined": True,
                "warnings": ["Further fetching was declined. Results use only the approved pages."],
            }
        run = config["configurable"]["thread_id"]
        return {"approval": f"{run}:{s['round']}:{s['page']}"}

    def fetch(s):
        q = SearchQuery.model_validate(s["query"])
        page = s["page"]
        log = SearchLog(
            query=q, round=s["round"], page=page, matches=None, retrieved=0, valid=0, added=0
        )
        try:
            read = provider.page
            if getattr(provider, "require_fetch_confirmation", False):
                read = partial(read, approval=s.get("approval", ""))
            response = jobs_tool(read, page, s["size"]).invoke(s["query"])
        except ProviderError as exc:
            log.error = str(exc)
            return {
                "logs": [*s["logs"], log.model_dump()],
                "stopped": True,
                "new_ids": [],
                "more": False,
                **fail(s, "running" if s["analyses"] else "provider_unavailable", str(exc)),
            }
        log.matches = response["count"]
        log.retrieved = len(response["results"])
        keys, postings, new_ids = set(s["keys"]), dict(s["postings"]), []
        for row in response["results"]:
            p = normalise(row, q.country)
            if p is None:
                continue
            log.valid += 1
            fingerprints = identities(p)
            duplicate = bool(keys & fingerprints)
            keys.update(fingerprints)
            if not duplicate:
                postings[p.id] = p.model_dump(mode="json")
                new_ids.append(p.id)
        log.added = len(new_ids)
        warnings = list(s["warnings"])
        if log.valid < log.retrieved:
            warnings.append("Some provider records lacked a usable title or stable identifier.")
        return {
            "logs": [*s["logs"], log.model_dump()],
            "keys": sorted(keys),
            "postings": postings,
            "new_ids": new_ids,
            "warnings": list(dict.fromkeys(warnings)),
            "page": page + 1,
            "more": log.retrieved == s["size"] and page * s["size"] < log.matches and bool(new_ids),
        }

    def dispatch(s: State):
        if s["status"] != "running":
            return END
        if not s["new_ids"]:
            return "assess"
        fields = (
            "id",
            "title",
            "location",
            "description",
            "basis",
            "contract",
            "created",
            "employer",
        )
        rows = [{k: s["postings"][i][k] for k in fields} for i in s["new_ids"]]
        groups = list(batches(rows, max_rows=limits.analysis_batch_size))
        workers = min(limits.workers, len(groups))
        request = {**s["request"], "as_of": s["as_of"]}
        return [
            Send("analyse", {"request": request, "groups": groups[i::workers]})
            for i in range(workers)
        ]

    def analyse(work):
        outputs, issues, diagnostics = {}, [], []
        for group in work["groups"]:
            records, warnings = extract(brain, work["request"], group, diagnostics)
            outputs.update(records)
            issues.extend(warnings)
            if (budget := current_budget.get()) and budget.blocked:
                break
        return {"analyses": outputs, "warnings": issues, "diagnostics": diagnostics}

    def assess(s: State):
        scoped, _ = scoped_analyses(s)
        return {"relevant_count": sum(a["relevance"] == "relevant" for a in scoped.values())}

    def after_analysis(s: State):
        relevant = s["relevant_count"]
        remaining = limits.records - sum(x["retrieved"] for x in s["logs"])
        if (
            s["stopped"]
            or relevant >= s["plan"]["target"]
            or len(s["logs"]) >= limits.pages
            or remaining <= 0
            or len(s["analyses"]) < len(s["postings"])
            or s.get("model_calls", 0) >= MAX_CALLS
        ):
            return "aggregate"
        # A full page with very few matches should not exhaust the entire search budget.
        poor_yield = relevant < min(limits.sufficient, s["plan"]["target"]) and relevant * 5 < len(
            s["postings"]
        )
        can_expand = s["round"] < limits.rounds and options({**s, "round": s["round"] + 1}, limits)
        if s["more"] and remaining >= s["size"] and not (poor_yield and can_expand):
            return "confirm"
        if relevant < min(limits.sufficient, s["plan"]["target"]) and can_expand:
            return "broaden"
        return "aggregate"

    def measure(s):
        scoped, warnings = scoped_analyses(s)
        limited = {}
        if len(scoped) < len(s["postings"]) and any(
            d["category"] in {"rate_limit", "unavailable", "timeout", "truncated", "budget"}
            for d in s.get("diagnostics", [])
        ):
            limited = limited_matches(s)
        m = aggregate(
            s["postings"],
            {**scoped, **limited},
            s["as_of"],
            s["request"].get("currency"),
            s["request"]["role"],
            country=s["request"]["country"],
        )
        if not m.relevant_ids:
            if s["postings"] and not s["analyses"]:
                return fail(
                    s,
                    "analysis_failed",
                    f"The analysis service could not process any of the {len(s['postings'])} unique postings.",
                )
            if s["postings"] and (len(s["postings"]) > m.analysed or m.unknown):
                return fail(
                    s,
                    "analysis_failed",
                    "No confirmed matches and some postings could not be classified.",
                )
            if s["stopped"] and not s.get("declined") and not s.get("retry_count"):
                status = (
                    "provider_unavailable"
                    if s["logs"] and s["logs"][-1]["error"]
                    else "analysis_failed"
                )
                return fail(
                    s, status, "The search stopped before a relevant sample could be verified."
                )
            if any(x["retrieved"] for x in s["logs"]) and not s["postings"]:
                return fail(s, "provider_unavailable", "All retrieved rows were malformed.")
            return fail(
                s, "no_results", "The completed searches yielded no confirmed relevant postings."
            )
        if len(m.relevant_ids) < s["plan"]["target"]:
            if len(s["logs"]) >= limits.pages:
                warnings.append(
                    "The logical page budget was exhausted before the target was reached."
                )
            if sum(item["retrieved"] for item in s["logs"]) >= limits.records:
                warnings.append("The retrieval budget was exhausted before the target was reached.")
        return {"metrics": m.model_dump(), "warnings": warnings, "limited": limited}

    def report(s):
        brief = make_brief(s, brain)
        return {
            "brief": brief.model_dump(mode="json"),
            "status": "completed_with_limitations" if brief.notes.warnings else "completed",
        }

    graph = StateGraph(State)
    nodes = {
        "understand": understand,
        "clarify": clarify,
        "plan": plan,
        "approve": approve,
        "choose": choose,
        "confirm": confirm,
        "fetch": fetch,
        "analyse": analyse,
        "assess": assess,
        "broaden": lambda s: {"round": s["round"] + 1},
        "aggregate": measure,
        "report": report,
    }

    def counted(node):
        def run(state):
            update = node(state)
            if budget := current_budget.get():
                update["model_calls"] = budget.used
            return update

        return run

    for name, node in nodes.items():
        graph.add_node(
            name,
            counted(node)
            if name in {"understand", "plan", "choose", "analyse", "report"}
            else node,
        )
    graph.add_edge(START, "understand")
    graph.add_conditional_edges(
        "understand",
        lambda s: (
            END if s["status"] != "running" else "clarify" if s["request"]["questions"] else "plan"
        ),
        ["clarify", "plan", END],
    )
    graph.add_conditional_edges(
        "clarify", lambda s: "understand" if s["status"] == "running" else END, ["understand", END]
    )
    graph.add_conditional_edges(
        "plan", lambda s: "approve" if s["review"] else "choose", ["approve", "choose"]
    )
    graph.add_conditional_edges(
        "approve", lambda s: "choose" if s["status"] == "running" else END, ["choose", END]
    )
    graph.add_conditional_edges(
        "choose",
        lambda s: END if s["status"] != "running" else "aggregate" if s["stopped"] else "confirm",
        ["confirm", "aggregate", END],
    )
    graph.add_conditional_edges(
        "confirm",
        lambda s: END if s["status"] == "cancelled" else "aggregate" if s["stopped"] else "fetch",
        ["fetch", "aggregate", END],
    )
    graph.add_conditional_edges("fetch", dispatch, ["analyse", "assess", END])
    graph.add_edge("analyse", "assess")
    graph.add_conditional_edges("assess", after_analysis, ["broaden", "confirm", "aggregate"])
    graph.add_edge("broaden", "choose")
    graph.add_conditional_edges(
        "aggregate", lambda s: "report" if s["status"] == "running" else END, ["report", END]
    )
    graph.add_edge("report", END)
    return graph.compile(checkpointer=checkpointer)
