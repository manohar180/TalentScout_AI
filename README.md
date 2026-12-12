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

## Configuration

Set `GOOGLE_API_KEY`, `ADZUNA_APP_ID` and `ADZUNA_APP_KEY` in the local file. Environment variables take precedence. See [.env.example](.env.example).

- `GEMINI_MODEL` selects the primary model. Optional `GEMINI_FALLBACK_MODEL` adds one fallback for structured requests with retries.
- `ANALYSIS_WORKERS` accepts 1 or 2. The default is sequential. `ANALYSIS_BATCH_SIZE` defaults to 9 and accepts 1–12.
- If analysis fails, reopen the original research URL in the same browser and choose **Retry analysis using saved postings**. This uses model requests only. Two manual retries share the run’s 64-call model budget.
- `REQUIRE_FETCH_CONFIRMATION=true` pauses before each HTTP attempt. Decline additional pages to finish with available evidence.
- For automatic paging with your own credentials, explicitly set `REQUIRE_FETCH_CONFIRMATION=false`. Transient retries also consume attempts.
- `ADZUNA_LOCAL_LIMIT` caps cumulative attempts across the local installation. Raising it cannot raise provider quota. Keep the SQLite ledger under `.local/`.
- `ADZUNA_MAX_PAGES` caps logical pages at 12 per run. `ADZUNA_PAGE_SIZE` accepts 1–50.

## Graph

Try **Data Analyst, Bangalore** for a clear request or **Engineer, Texas** to clarify discipline and location.
The model interprets the request and chooses a validated LangChain tool call. Python handles pagination, deduplication and evidence counts.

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

SQLite checkpoints save each thread. A matching interrupt ID resumes clarification, optional plan review or one-page approval. These decisions are independent. Remembering a currency is opt-in and browser-specific. The in-memory LangGraph Store resets on restart. Explicit requests take priority.

## Samples and testing

See [two historical live runs and regeneration instructions](samples/README.md). They predate the revised analysis.

```bash
python -m pip check
python -m pytest -q
python -m ruff check .
python -m ruff format --check .
```

For a synthetic walkthrough without keys, run `python -m streamlit run tests/ui_fixture.py --server.port 8512`. Enter **Engineer, Texas**, then answer **Mechanical engineer in Houston, Texas**. Optional browser checks use Chrome and Playwright via `python -m tests.browser_check`.

## Limitations and hosting

The [Adzuna API](https://www.adzuna.co.uk/) returns partial descriptions. Results describe advertisements, with limited visibility into pay and candidate supply. Review [source terms](https://developer.adzuna.com/docs/terms_of_service) before redistribution. SQLite stores snippets and requests locally. Protect that directory.

Run locally. For a controlled Streamlit environment, [requirements.txt](requirements.txt) includes the lock and [the secrets template](.streamlit/secrets.toml.example) shows server configuration. The shared ledger cannot survive an ephemeral filesystem reset. Public hosting needs authentication and persistent shared request controls.

Read the [one-page architecture write-up](docs/architecture.md) and [design notes](docs/design-notes.md) for thresholds and trade-offs.
