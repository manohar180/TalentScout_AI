# Live sample runs

The [Bengaluru brief](clear_request/brief.md) proceeded without clarification. The [Houston brief](ambiguous_request/brief.md) followed a [clarification exchange](ambiguous_request/request.md). Each used one live Adzuna page. Both reports withhold a salary band because the advertised amounts lacked sufficient comparable evidence.

To generate fresh examples in a new directory, run the command below with configured Gemini and Adzuna credentials.

```bash
python -m scout.samples --case all --output .local/new-samples
```

The default quota mode shows the proposed query before each page. Type YES only for the specific request you approve. Press Enter on a later page to finish from the evidence already collected.

Each successful case contains the original request, actual clarification exchange, JSON brief and Markdown brief. The generator writes into a fresh case directory and preserves completed cases. If the second case fails, rerun just that case. Review attribution and your account’s publication terms before sharing. [Adzuna terms](https://developer.adzuna.com/docs/terms_of_service)

The test fixtures in `tests/` exercise the pipeline offline. Only live API-backed outputs belong in these sample directories.
