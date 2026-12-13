"""Generate only real, completed runs. Exports stay local until separately reviewed."""

import argparse
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from langgraph.checkpoint.sqlite import SqliteSaver

from .analytics import aggregate, scoped_analyses
from .config import ROOT
from .graph import start_state, thread
from .normalise import LOCAL_CURRENCY, salary
from .report import make_brief, markdown
from .runtime import configuration, live_runner
from .schema import MarketBrief

CASES = {"clear_request": "Data Analyst, Bangalore", "ambiguous_request": "Engineer, Texas"}


def prepare(runner, case, run):
    state = runner.run(run, initial=start_state(CASES[case]))
    if case == "ambiguous_request":
        if not state.interrupts or state.interrupts[0].value["kind"] != "clarification":
            raise ValueError("The model did not ask for the expected clarification.")
        state = runner.run(
            run,
            interrupt_id=state.interrupts[0].id,
            reply={"action": "continue", "answer": "Mechanical engineer in Houston, Texas."},
        )
    if state.interrupts and state.interrupts[0].value["kind"] == "clarification":
        raise ValueError("Unexpected further clarification. No provider page was approved.")
    return state


def generate(runner, case, dest):
    if dest.exists():
        raise ValueError(f"Output already exists at {dest}. Choose an empty output directory.")
    run = uuid4().hex
    state = prepare(runner, case, run)
    while state.interrupts and state.interrupts[0].value["kind"] == "quota":
        pause = state.interrupts[0]
        data = pause.value
        q = data["query"]
        total, _ = runner.usage.counts()
        limit = runner.usage.policy.local_limit
        print(
            f"{q['title']} · {q['location']} ({q['country']}) · {q['days']} days · "
            f"page {data['page']} · up to {data['size']} ads · estimated {max(0, limit - total)}/{limit} left"
        )
        answer = input(
            "Spend one Adzuna call? Type YES to fetch, or Enter to finish with available evidence. "
        )
        action = "fetch_once" if answer == "YES" else "decline"
        state = runner.run(run, interrupt_id=pause.id, reply={"action": action})
    if state.values.get("brief"):
        verify_case(case, MarketBrief.model_validate(state.values["brief"]))
    export(state, dest)


def verify_case(case, brief):
    clear = case == "clear_request"
    expected = (
        ("data analyst", {"bengaluru", "bangalore"})
        if clear
        else ("mechanical engineer", {"houston"})
    )
    if (
        brief.role.casefold() != expected[0]
        or brief.location.casefold().split(",")[0].strip() not in expected[1]
        or brief.notes.original != CASES[case]
        or bool(brief.notes.exchanges) == clear
    ):
        raise ValueError("The completed search did not match the requested sample workflow.")


def export(state, dest):
    if state.interrupts or not state.values.get("brief"):
        raise ValueError(
            "Sample did not produce a completed brief. Outcome: "
            + state.values.get("status", "unknown")
        )
    b = MarketBrief.model_validate(state.values["brief"])
    if not b.notes.searches or any(log.error for log in b.notes.searches):
        raise ValueError("A failed provider page makes this run unsuitable as a submission sample.")
    lines = [f"# {b.notes.original}", f"Run date · {b.as_of.isoformat()}"]
    for e in b.notes.exchanges:
        lines.extend(e.questions + [e.answer])
    if not b.notes.exchanges:
        lines.append("The request proceeded without clarification.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    # Stage beside the destination to inherit its normal Windows/OneDrive permissions.
    output = dest.parent / f".{dest.name}-{uuid4().hex}.pending"
    output.mkdir()
    try:
        (output / "brief.json").write_text(b.model_dump_json(indent=2), encoding="utf-8")
        (output / "brief.md").write_text(markdown(b), encoding="utf-8")
        restored = MarketBrief.model_validate_json((output / "brief.json").read_bytes())
        if restored != b or markdown(restored) != (output / "brief.md").read_text(encoding="utf8"):
            raise ValueError("Export verification failed.")
        (output / "request.md").write_text("\n\n".join(lines) + "\n", encoding="utf-8")
        output.rename(dest)
    finally:
        if output.exists():
            for name in ("brief.json", "brief.md", "request.md"):
                (output / name).unlink(missing_ok=True)
            output.rmdir()


class OfflineOrder:
    def select(self, candidates):
        return list(candidates)[:5]


def reprocess(case, dest, folder=ROOT / ".local"):
    """Read the original snapshot without running a graph, model or HTTP adapter."""
    if dest.exists():
        raise ValueError("Choose a new output directory.")
    run = (folder / (case.split("_")[0] + ".run")).read_text(encoding="utf8").strip()
    with (
        sqlite3.connect(
            (folder / "research.sqlite").resolve().as_uri() + "?mode=ro", uri=True
        ) as source,
        sqlite3.connect(":memory:") as copy,
    ):
        source.backup(copy)
        saved = SqliteSaver(copy).get(thread(run))
    if not saved:
        raise ValueError("Missing local checkpoint.")
    state = saved["channel_values"]
    if (
        state.get("original") != CASES[case]
        or not state.get("brief")
        or state["postings"].keys() != state["analyses"].keys()
        or not state["postings"]
    ):
        raise ValueError("A matching complete saved run is required.")
    req = state["request"]
    for p in state["postings"].values():
        parsed = salary({"salary_is_predicted": p["predicted"]}, p["description"], req["country"])
        if parsed.get("pay_low") and not p.get("pay_low") and not p.get("period"):
            p.update(parsed)
        elif parsed.get("period") and (
            not p.get("period") or parsed.get("pay_excerpt") == p.get("pay_excerpt")
        ):
            p.update(parsed)
        elif p["disclosed"] and not p.get("period"):
            p["currency"] = p.get("currency") or LOCAL_CURRENCY.get(req["country"])
    scoped, warnings = scoped_analyses(state)
    metrics = aggregate(
        state["postings"],
        scoped,
        state["as_of"],
        req.get("currency"),
        req["role"],
        country=req["country"],
    )
    if not metrics.relevant_ids:
        raise ValueError("No confirmed evidence available.")
    note = "Offline recalculation from the original saved postings and model classifications. Updated skill, pay and reporting rules. Original provider bounds may be unavailable. No new retrieval or model evaluation."
    state.update(
        metrics=metrics.model_dump(), warnings=[note, *state.get("warnings", []), *warnings]
    )
    brief = make_brief(state, OfflineOrder())
    verify_case(case, brief)
    state["brief"] = brief.model_dump(mode="json")
    export(SimpleNamespace(interrupts=(), values=state), dest)


def confirm_model_call(number):
    if input(f"Allow Gemini request {number} in this run? Type YES to proceed. ") != "YES":
        raise SystemExit("Stopped before contacting Gemini.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=[*CASES, "all"], default="all")
    parser.add_argument("--output", type=Path, default=Path("samples"))
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Recalculate local checkpoints without contacting either service.",
    )
    args = parser.parse_args()
    try:
        cases = CASES if args.case == "all" else [args.case]
        if any((args.output / case).exists() for case in cases):
            raise ValueError("Output already exists. Choose a new destination.")
        if args.offline:
            for case in cases:
                reprocess(case, args.output / case)
            return
        runner = live_runner(
            {**configuration(), "REQUIRE_FETCH_CONFIRMATION": "true", "ANALYSIS_WORKERS": "1"},
            before_model_call=confirm_model_call,
        )
        for case in cases:
            print(CASES[case])
            generate(runner, case, args.output / case)
    except (OSError, sqlite3.Error) as exc:
        parser.exit(
            1, f"Could not read checkpoints or write sample output ({type(exc).__name__}).\n"
        )
    except ValueError as e:
        parser.exit(1, str(e) + "\n")


if __name__ == "__main__":
    main()
