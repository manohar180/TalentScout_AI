# Design notes

## Routing and search

The [compiled graph](../README.md#graph) carries intent, question history, approved titles, window, query, counters, logs, deduplication keys, postings, analyses and report data. Each form resumes one saved interrupt. Clarification stops after two unresolved exchanges. Plan review can remove offered titles and change the target. Fetch confirmation grants one HTTP attempt.

The target is 100 relevant ads and the minimum is 30, capped by a smaller target. Start at 30 days and expand up to 60 days within the requested age limit. When fewer than one in five unique ads qualify and the sample is below minimum, try an unused query before paging further. This preserves the page budget for better matches. Otherwise page until the target, exhaustion, no new ads or a limit. At most two expansions, 12 logical pages and 300 retrieved rows are allowed. Each proposed query must match an allowed option.

Regions and localities use free-text location matching. Review the actual region because names can be ambiguous. Protected requests never retry. Automatic mode allows three total attempts for transient failures, respecting short Retry-After values. HTTP 400 ends that search. A failed later page leaves usable evidence intact. Complete failure and an empty search have separate outcomes. The ledger reserves a token before dispatch, so a crash may overcount.

## Analysis recovery

Each model response is checked one posting at a time. On a malformed or truncated batch, keep valid records and retry only the missing IDs. A fully rejected batch can split once into two smaller requests. A timeout or service outage gets one retry. A configured fallback handles recovery requests. Authentication and rate limits stop further calls in that execution. Two workers may already have requests in flight. The 64-invocation limit covers the whole research thread, including intake, search selection and reporting. Older checkpoints begin counting at upgrade.

A partial result or service failure stops pagination. Temporary failures may allow a Low-confidence report using exact titles, confirmed locality and in-window dates when no additional constraints need interpretation. Rule-only IDs stay separate. Manual retries resume the saved analysis route on the same thread, without a search. Diagnostic fields include category, model, HTTP status, group size, attempt and safe validation fields. Raw responses and exception text are excluded.

## Evidence

A shared provider ID, posting URL or identical informative employer, title, place and description identifies a duplicate. Send workers analyse batches of 9 ads by default (configurable from 1 to 12) under a text budget. Missing or conflicting IDs get one repair pass. Classification considers duties, constraints and geography. A positive with the requested title can pass directly. A title containing all requested role words in a different arrangement can use one verified duty excerpt of four words or more. Other equivalents need two distinct excerpts of at least three words. Missing support remains uncertain. Snippets can omit duties, and a matching quote cannot by itself prove semantic equivalence.

An alias registry supplements the model with explicit source mentions. Punctuation, negation and context checks reduce false matches. General Data Analytics and Data Analysis share a label, while named specialities stay distinct. Each canonical skill contributes once per usable relevant description. Qualifications are reported separately. Up to three priorities need three ads, two named employers and 10% of descriptions, with five descriptions and 60% coverage of both descriptions and resolved classifications. This reduces isolated and single-employer effects. Weaker evidence is directional. A repeated title with the same words can supply market spelling. Otherwise keep the requested title.

## Pay

[Adzuna search](https://developer.adzuna.com/docs/search) and its [schema](https://developer.adzuna.com/swagger/spec/test2.json) describe local-currency bounds. The endpoint supplies currency, never a default pay period. Confirmed provider amounts or explicit salary text can establish disclosure. Predicted amounts are excluded, including rows flagged predicted even if the text mentions pay. Missing prediction status alone cannot establish disclosure. Historical snapshots may lack the original bounds.

Use the requested currency when comparable amounts exist in it. Otherwise show the original advertised currency and explain the mismatch. The resolved country supplies the default market currency. Compare the largest group sharing currency, pay period and working hours. Prefer local currency on a tie, then sort alphabetically. Original ranges without a known period remain visible outside the statistics. LPA is shown only for annual INR pay. Unknown hours form their own group. Multiply monthly base pay by 12. No currency exchange or hourly extrapolation. Compute each midpoint once and interpolate at (n−1) × p over the sorted global observations. Each bound has its own scale, so $80k–$100,000 contributes $90,000. One or two midpoints show only the observed bounds. From three observations the mean is the sum divided by count, the median is P50, and P25 and P75 delimit the middle half. Five allow a suggested band. Batches never receive equal weight independently of size. These floors limit overinterpretation of individual ads. Low confidence still applies to small samples. Every excluded disclosure receives one primary reason.

## Confidence and outlook

Confidence describes how cautiously to generalise. Low applies below 15 supporting ads or 60% quality. High needs 50 and 85%, otherwise Medium. Quality starts with resolved classifications over unique ads. Skills also depend on description coverage, freshness on known dates, and outlook on dates and employer coverage. Warnings, search expansion and majority employer concentration among at least 15 attributed ads cap quality below High. Pay requires 15 observations and 15% comparable coverage for Medium, 50 and 40% for High, alongside the respective quality floors. These planning rules reward breadth and coverage. They are not statistical intervals.

Below 30 relevant ads or with Low quality, Competitive is a provisional Low-confidence assumption. Otherwise 15 or more employers with at least half of ads under seven days suggests Hard to fill. Five or fewer with at most 20% recent suggests Favourable. Other cases are Competitive. Many active employers suggest competition, while concentrated, older postings offer weaker signs of it. Applicant supply, conversion, actual vacancies and time-to-hire remain unobserved.

## State and persistence

LangGraph checkpoints in `.local/research.sqlite` capture one evolving run. An opaque URL locator and browser token identify the thread together. Losing that cookie can make a saved run inaccessible. A separate LangGraph SqliteStore in `.local/preferences.sqlite` stores only an opted-in ISO currency under a hashed browser namespace. A compatible search can reuse it after process restart if browser identity and local storage survive. An explicit request wins. Users can delete the preference. Without the cookie the session identity is temporary.

Shared Streamlit secrets activate a per-session start counter. Only a fresh submission consumes a start. A new session can reset it, so the independent attempt ledger in `.local/usage.sqlite` is the server safeguard. SQLite suits one persistent installation. Multiple replicas would need a shared transactional backend and authenticated ownership.
