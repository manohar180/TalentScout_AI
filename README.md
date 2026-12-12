# TalentScout

TalentScout turns a hiring question into a short market brief using job advertisements from Adzuna. A hiring manager can inspect the evidence behind a finding, see how much pay data is comparable, and download the same brief as JSON or Markdown.

## Run locally

Use Python **3.13**. From the repository root on Windows, run the following commands in PowerShell.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
if (-not (Test-Path -LiteralPath .env)) { Copy-Item .env.example .env }
notepad .env
.\.venv\Scripts\python.exe -m streamlit run app.py
```

On macOS or Linux, use the following commands. Fill in `.env` before starting a live search.

```bash
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.lock
cp -n .env.example .env
python -m streamlit run app.py
```

Open **http://127.0.0.1:8501**. The landing page works without credentials. Set the three keys to enable live research. System environment variables take precedence over the file.

| Setting | Purpose |
| --- | --- |
| `GOOGLE_API_KEY` | Gemini Developer API key from [Google AI Studio](https://aistudio.google.com/apikey) |
| `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` | Application ID and key from [Adzuna developer registration](https://developer.adzuna.com/signup) |
| `GEMINI_MODEL` | Defaults to `gemini-3.5-flash-lite`. Use a model available to your account with tool calling and native structured output. |
| `ANALYSIS_WORKERS` | Defaults to 1. Set to 2 to allow two simultaneous extraction workers per run if your quota permits. |
| `LOW_QUOTA` | Defaults to true. Only an explicit `false` enables automatic pages and retries for an evaluator using their own credentials. |

### Conserving a small API allowance

The default mode pauses at **Confirm one Adzuna request** after the model chooses a query. Check the title, place, period and page. Each approval permits one HTTP attempt for up to 50 ads. The next page or broader search requires a fresh decision. Choose **Finish with current results** to analyse the available evidence without another fetch. This confirmation is independent of hiring clarification and optional plan review. The sample command asks for a separate YES per page.

The local ledger in `.local/usage.sqlite` counts attempts immediately before sending, including failures. It prevents replay across restarts. A crash after reservation can conservatively overcount. The estimate starts at 25 on this installation and cannot see usage elsewhere or account resets. The provider’s account dashboard is authoritative. The protected development runner also enforces an eight-attempt ceiling across runs. Keep the ledger when clearing research checkpoints.

Try **Data Analyst, Bangalore** for a direct search, **Engineer, Texas** for clarification, or **Registered nurse in Toronto, night shifts** for a constrained search. Mark *Review search plan before fetching* to remove title variants, change the target or cancel before the first Adzuna call.

The default model supports function calling and structured output. Account access and quota are checked by a live run. [Gemini model documentation](https://ai.google.dev/gemini-api/docs/models/gemini-3.5-flash-lite)

## Graph and state

```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__([<p>__start__</p>]):::first
	understand(understand)
	clarify(clarify)
	plan(plan)
	approve(approve)
	choose(choose)
	confirm(confirm)
	fetch(fetch)
	analyse(analyse)
	assess(assess)
	broaden(broaden)
	aggregate(aggregate)
	report(report)
	__end__([<p>__end__</p>]):::last
	__start__ --> understand;
	aggregate -.-> __end__;
	aggregate -.-> report;
	analyse --> assess;
	approve -.-> __end__;
	approve -.-> choose;
	assess -.-> aggregate;
	assess -.-> broaden;
	assess -.-> confirm;
	broaden --> choose;
	choose -.-> __end__;
	choose -.-> aggregate;
	choose -.-> confirm;
	clarify -.-> __end__;
	clarify -.-> understand;
	confirm -.-> __end__;
	confirm -.-> aggregate;
	confirm -.-> fetch;
	fetch -.-> __end__;
	fetch -.-> analyse;
	fetch -.-> assess;
	plan -.-> approve;
	plan -.-> choose;
	understand -.-> __end__;
	understand -.-> clarify;
	understand -.-> plan;
	report --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc
```

SQLite checkpoints persist the original request, clarification history, plan, page log, unique postings, analyses and brief. The two pause nodes receive their questions or plan from upstream. A form submission resumes the matching interrupt ID on the original thread. A browser-bound run identifier and a per-thread execution lock prevent accidental repeats during refresh or concurrent submissions.

Gemini interprets the request, proposes equivalent titles and issues a LangChain tool call. Python checks the requested arguments against current options and supplies pagination. The only jobs endpoint is Adzuna search. A separate tool-free model call classifies each new ad and extracts quoted skill mentions. After the workers join, Python counts relevant IDs and chooses the next edge. Gemini can select the order of verified findings. Python supplies every figure. [LangGraph interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts) · [LangChain Gemini integration](https://docs.langchain.com/oss/python/integrations/chat/google_generative_ai)

## Search policy

Defaults live in `scout/config.py`. A search targets 100 relevant ads and considers 30 sufficient after pagination. The initial window is 30 days. A sparse search can use unused equivalent titles and extend to 60 days, subject to a requested age limit. Country, location, geographic scope and original constraints stay attached to every round. Relevance review checks requirements such as seniority and remote work against the available text.

The maximum is three rounds, 12 logical page requests and 300 retrieved rows. Automatic mode asks for 25 records per page. Protected mode asks for up to 50. Pages stop at the target, the provider’s final page, zero new records or the budget. Each HTTP call has a 10-second timeout. Automatic mode allows up to two transient retries. Protected mode disables retries. A long Retry-After stops the run gracefully. Model structure and invalid tool calls have separate one-repair budgets. Account quotas may be lower than the application limits. Provider match counts are recorded separately for each page/query. [Adzuna search](https://developer.adzuna.com/docs/search) · [Endpoint schema](https://developer.adzuna.com/swagger/spec/test2.json)

US states and other regions use the same free-text `where` parameter as localities. Country-wide searches omit it. The country endpoint stays fixed. The adapter rejects malformed keywords, locations, paging and unsupported countries before reserving an attempt. HTTP 400 stops the search for editing. Diagnostics record the status, country, scope, page, size, days and non-secret parameter names only.

## Reading the brief

Use Overview for hiring guidance, Compensation for pay coverage and exclusions, Skills and Employers for rankings, Evidence to inspect source snippets and Research details for coverage, assumptions and questions. These controls read the saved brief. New research and edited requests start separate threads. Older saved briefs keep their original results.

- **Relevance.** Gemini checks the occupation and constraints in the existing batch pass. A direct match needs the requested phrase in the title. Different wording requires a model judgement of equivalence and two distinct, verified duty excerpts of at least three words each. Unverified positives become uncertain. This favours precision and can miss equivalents in truncated snippets. Text checks verify support, while semantic judgement still depends on the model.

- **Demand.** Counts describe relevant unique ads in the retrieved sample. A provider ID, a posting-specific URL, or an exact informative employer/title/location/description fingerprint can establish a duplicate. Ads with only a matching employer and title stay distinct. Recency uses the UTC run start. Unknown dates and future dates have their own bucket.
- **Compensation.** Disclosure is confirmed advertised pay divided by relevant ads. The API documents numeric bounds and a prediction flag without establishing a period for every observation. A false prediction flag and a valid provider amount support disclosure. A clearly labelled, explicit pay clause can independently support disclosure and comparison. Predicted entries are excluded. The parser recognises closed ranges and point amounts with a currency and a period, including Indian LPA. Open ranges, ambiguous units, bonus-inclusive clauses and unknown periods can leave comparison unavailable. [Adzuna response schema](https://developer.adzuna.com/swagger/spec/test2.json)
- **Comparable pay.** Select the largest currency, period and working hours group, within the requested currency when supplied. Ties use alphabetical currency, period and working hours. Compute each ad’s midpoint, sort all midpoints, and linearly interpolate at index `(n−1) × p` for P25, median and P75. Five observations are required for a suggested middle-half band. Explicit monthly amounts use 12 payments per year. Hourly, daily and weekly rates stay separate. Unknown working hours form a separate group. No exchange rates or assumed working weeks are used. Contract length and benefits may still differ. Each excluded disclosure has one primary reason in JSON, with predictions counted separately.
- **Skills.** Verified mentions must appear in the supplied description. A small alias registry merges equivalents such as CPR and Cardiopulmonary Resuscitation. Punctuation-sensitive matching preserves distinctions such as C and C++. Each skill counts once per relevant ad with a usable description. Education, licences, certifications and experience are counted separately. Responsibility sentences stay out of rankings. Up to three leading skills must each occur in at least three postings, 10% of usable descriptions and two named employers. At least five descriptions, 60% description coverage and 60% resolved classification coverage are required. These practical cutoffs limit single-employer effects and isolated mentions. Only high-confidence leads are called strong. Other leads are directional.
- **Evidence.** Insights contain a metric ID, supporting count, denominator and posting IDs. JSON also includes underlying salary midpoints and the ID groups for ages, skills, titles and employers. Open Evidence locally to see a posting’s relevance explanation and quoted skill mentions. The generated reports omit raw descriptions.

### Confidence and hiring outlook

Evidence strength uses **Low** below 15 supporting ads or 60% quality, **Medium** at intermediate coverage, and **High** at 50 or more supporting ads and at least 85% quality. Quality starts as the share of unique ads successfully classified with known relevance. Warnings or a changed search window cap it below High. Date and description findings also use field coverage. Salary requires at least 50 comparable ads and 40% coverage for High, or 15 ads and 15% coverage for Medium, alongside the quality thresholds. These thresholds express a practical evidence judgement.

The outlook estimates demand-side competition in this sample. Below 30 relevant ads, or with Low overall, employer or date coverage, **Competitive** is an explicit Low-confidence planning assumption. Otherwise **Hard to fill** requires at least 15 named employers and at least half of relevant ads under seven days old. **Favourable** requires at most five employers and at most a fifth under seven days old. All other samples receive **Competitive**. Candidate supply, actual time-to-hire and realised pay require other evidence.

## Verification and samples

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\ruff.exe format --check .
.\.venv\Scripts\python.exe -m scout.samples --case all --output .local/new-samples
```

The first three commands are offline. Browse the [two completed live samples](samples/README.md) without spending quota. The sample command uses your keys and writes each successful case into `.local/new-samples/<case>/` as `request.md`, `brief.md` and `brief.json`. Run a single case with `--case clear_request` or `--case ambiguous_request`. Existing case folders are protected. Use `--output` to choose a fresh destination.

Offline tests use synthetic records, actual LangGraph interrupts, SQLite reopen, an HTTP test transport and a hand-calculated reference dataset. The optional browser check uses installed Google Chrome and an additional `playwright` Python package. Run `python -m streamlit run tests/ui_fixture.py --server.port 8512` in one terminal, then in another run `python -m tests.browser_check`. The fixture is labelled in the interface.

## Scope and operation

Adzuna descriptions can be truncated. Equivalent titles, discipline, relevance and geographic interpretations involve model judgement. Explicit salary evidence can be sparse. Fully failed analysis, exhausted clarification, unsupported geography, cancellation, provider failure and a successful empty search have distinct outcomes. Partial results retain coverage and warnings.

This is a loopback, single-process application. SQLite stores request text, normalized snippets and local evidence under ignored `.local/`. Browser refresh and local server restart can restore paused work when the original browser cookie and URL remain available. Without a browser cookie, access lasts for the current Streamlit session. A process failure during an external call can leave the run incomplete. Start a fresh search in that case. Public multi-user hosting would require authentication, database access controls, retention policies and shared quota management.

Vacancy and salary data come from [The Adzuna API](https://www.adzuna.co.uk/). Personal research, publication, attribution and commercial use have different conditions. Review the licence applicable to your intended use before distributing either raw listings or derived reports. [Adzuna terms](https://developer.adzuna.com/docs/terms_of_service)

The [one-page write-up](docs/architecture.md), [walkthrough script](docs/demo_script.md) and [verification checklist](docs/verification.md) accompany the application.
