# Assessment verification and handoff

The five-page assessment was reviewed, including its reference graph, rubric and delivery instructions. The following checks were performed on Windows with Python 3.13. The public repository, recording link and provider-backed samples remain submission steps until explicitly completed.

The initial fresh installation passed 84 tests. The subsequent offline quota suite brought the total to 91 passing tests. Gemini successfully interpreted the clear request and issued a validated tool call for Bengaluru. One approved Bengaluru request returned 50 valid records and 49 unique advertisements. All 49 were analysed. The clear sample passed JSON, Markdown and Streamlit rendering checks. Houston is paused for independent approval.

| Requirement | Implementation | Verification and remaining limits |
| --- | --- | --- |
| Typed graph and visible routing | `scout/graph.py`, `scout/schema.py` | Compiled StateGraph. Automated comparison of its generated Mermaid diagram with the README. |
| Clarify or proceed | `understand`, `clarify`, `Gemini.intake` | Offline graph tests cover clear, ambiguous, vague, conflicting, empty, oversized and unsupported inputs. Gemini interpreted Bangalore as Bengaluru. The ambiguous live case asked for an engineering discipline and resumed with Mechanical Engineer in Houston. |
| Interrupt, resume and recovery | `scout/runtime.py`, SQLite saver | Genuine interrupt resumed after reopening SQLite. Concurrent duplicate submit and wrong-thread tests passed. Chrome restored the paused page after refresh and denied access in a new browser context. |
| Optional human approval | `approve`, Streamlit plan form | Verified plan review in Chrome and tested valid edits, invalid edits and cancellation in the graph. |
| Model-driven jobs tool | `scout/model.py`, `scout/provider.py` | Installed Gemini client constructed native structured and tool bindings. HTTP transport tests verified destination, parameters and response validation. The authenticated Gemini tool selection passed. The first authenticated Adzuna request succeeded. |
| Sparse search and budgets | `choose`, `fetch`, `assess`, `broaden` | Tested two-retry ceiling, fixed geographic scope, explicit age limit, page and record budgets, equivalent-query suppression, pagination and zero matches. |
| Normalization and deduplication | `scout/normalise.py` | Tested identity collisions, distinct similar ads, missing fields, unsafe URLs and malformed dates. Provider zero matches and unusable nonempty responses have distinct outcomes. |
| Market analysis and batching | `scout/analytics.py`, `scout/model.py` | Hand-calculated reference asserts denominator, quartiles, median, skill counts and employer ranking. A 250-ad run checked global aggregation. A synchronized two-worker Send test produced the same brief as sequential execution. |
| Grounded extraction | `extract`, `verified_skills` | Tested missing and duplicate IDs, foreign IDs, unverifiable mentions, case aliases, punctuation and untrusted instructions. Prompt-boundary tests do not establish real-model resistance to every instruction in an ad. |
| Structured brief, confidence and outlook | `scout/schema.py`, `scout/report.py` | Validated JSON round-trip, evidence consistency, withheld thin pay bands, all three outlook branches and conservative fallback. A fabricated narrative metric ID triggers deterministic recovery. |
| Provider and model failures | `scout/provider.py`, graph failure routes | HTTP 401/403/410/429/500, timeouts, malformed pages, long Retry-After, partial provider success, missing batch results, all batches failing and model repair exhaustion exercised offline. |
| UI and exports | `app.py`, `scout/ui.py`, `tests/browser_check.py` | Production landing opened in Chrome. Labelled synthetic browser harness exercised clear and ambiguous flows, review, resume, results, missing pay, sparse results, provider outage, both downloads and starting over. Inspected 1366×900 and 390×844 layouts. |
| Reproducible setup | `requirements.lock`, `.github/workflows/ci.yml` | A second empty virtual environment installed from the lock. Dependency checks, compilation, lint, formatting and offline tests passed locally. Hosted Linux CI awaits a push. |
| Deliverables | README, architecture write-up, demo script, live sample generator | Local Git repository prepared. The clear sample is complete. Houston retrieval is pending. The user records their spoken walkthrough and authorizes external delivery. |

## Submission checklist

- [x] Review the graph, code, one-page write-up and local setup instructions.
- [x] Run the offline tests, lint and browser checks.
- [ ] Configure the two services and run `python -m scout.samples --case all`. Inspect the clear run and the actual clarification exchange.
- [ ] Review both JSON/Markdown pairs, their pay coverage, traceable counts, attribution and applicable publication permission.
- [ ] Record a two-to-three-minute walkthrough in your own voice using `docs/demo_script.md`.
- [ ] Authorize publication, commit approved samples, publish the repository and verify that a fresh clone works. Keep the confidential assessment, credentials, local checkpoints and personal preparation outside the public tree.
- [ ] Share the public repository link, the link to `docs/architecture.md` and the walkthrough link within three days of receiving the assessment. A deployment link is optional.

Long-term cross-run preference memory and public hosting are deferred. The local UI and SQLite model are designed for a single server process.
