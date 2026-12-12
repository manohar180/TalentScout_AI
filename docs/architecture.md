# How TalentScout turns a request into a brief

A hiring manager needs to know which claims a small sample of ads supports. I made the unit of evidence a single, relevant, deduplicated advertisement. Every salary observation, employer count and skill mention can be followed back to its posting ID.

**Graph and state.** One LangGraph StateGraph owns the interaction. Intake creates a Pydantic hiring request. A conditional edge sends an ambiguous request to clarification, or a clear request to planning. The graph stores JSON-compatible values in a TypedDict. SQLite checkpoints retain the original request, exchanges, plan, queries, page counts, normalized ads, extraction results and final report. Provider credentials stay in the adapter.

**Human decisions.** The clarification node interrupts with one to three previously generated questions. The UI sends the answer back with a Command using the same thread and pending interrupt ID. The graph interprets the resulting conversation again. Unresolved essentials after two exchanges end the run. Optional plan approval uses the same mechanism. Both nodes can replay safely because their first operation is the interrupt.

**Search and analysis.** Gemini chooses a call to a bound LangChain jobs tool. The host checks the arguments against the current scope and controls HTTP destinations, pages and retries. New ads go to tool-free extraction workers. Send supports up to two workers per page. ID-keyed results merge before the graph tests sufficiency. Checking relevance before broadening avoids treating unrelated provider matches as a useful sample. Search stops after at most two expansions.

**Quota control.** By default, a separate interrupt presents the actual model-selected query before each HTTP attempt. A SQLite ledger reserves each approved page once. Declining a subsequent request finishes the brief from existing evidence.

**Output.** Python ranks employers, counts each verified skill once per posting and computes quartiles over individual comparable advertised midpoints. Gemini selects findings by metric ID. The renderer inserts verified figures into a Pydantic MarketBrief shared by JSON, Markdown and Streamlit. A narrative failure preserves the analysis through a deterministic ordering.

**Failure modes.** Adzuna snippets omit requirements and pay periods. The system can undercount skills or withhold a band even when the full advert contains useful pay. Model-selected equivalents can drift, and missing evidence can leave relevance unknown. Coverage travels with every finding. A failed provider call after useful pages produces a partial brief. A complete outage produces a provider error. A thin sample receives a conservative outlook with an explicit limitation.

**With more time.** I would evaluate relevance and alias precision on independently labelled occupations, compare pay extraction to manually annotated adverts, and calibrate the outlook against actual hiring outcomes. A public service would also need authenticated thread ownership, retention and account-wide rate limiting.
