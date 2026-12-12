# Architecture

TalentScout helps a hiring team decide which requirements to emphasise and whether advertised pay supports a range. I chose a bounded LangGraph StateGraph because the two most consequential decisions should be visible in code. Is the request clear enough to search? Has the search found enough relevant advertisements?

The typed state keeps the original request, clarifications, constraints and plan alongside the active query, page history, postings and analyses. Each posting has a stable identifier. That lets the graph combine results from multiple searches and trace a finding to its supporting advertisements.

Gemini interprets language and chooses a search through a bound LangChain tool. Python checks the arguments against the approved options and controls the endpoint and pagination. After deduplication, LangGraph Send distributes batches to workers. Tool-free extraction treats ad text as untrusted input. Workers return individual classifications and quoted terms. A small registry recovers explicit skill mentions that the model missed.

Python counts each skill once per relevant posting and computes the mean and quartiles across all comparable salary midpoints. It checks relevance before deciding whether to retrieve another page or broaden the search. A large response can still contain very few matches. Two expansions are allowed within the hiring constraints. Pydantic validates the evidence counts and pay coverage before the same brief is rendered for the interface, JSON and Markdown.

## Human-in-the-loop

An ambiguous request triggers one to three questions through interrupt(). SQLite preserves the thread while the user considers the answer. Command resumes the outstanding interrupt on that thread. The graph then interprets the original request with the answers. Clear requests skip clarification. An optional plan review and a separate confirmation for each protected provider attempt give users control over scope and cost. The runner rejects stale replies. A separate SQLite Store remembers an optional currency across research threads for the same browser. This keeps preference changes independent of saved evidence.

## Failure modes

A truncated snippet may omit a key duty, salary period or required skill. Uncertain matches stay outside the relevant count. Predicted pay is excluded and a suggested band needs five comparable observations. Confidence reflects support and coverage. Even a large sample of advertisements cannot establish candidate supply.

Failed model batches leave successful evidence available. A later provider failure can produce a partial report with a warning. A completely failed search produces an error. The request ledger reserves each protected attempt before dispatch, which prevents replay but can overcount after a crash.

## What's next

I would measure relevance and extraction against independently labelled occupations and compare recommendations across successive weeks. Before hosting for multiple teams, I would add authenticated identities, durable shared request limits and retention controls for saved posting evidence.
