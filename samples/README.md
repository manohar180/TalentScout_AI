# Live sample runs

Generate the clear and ambiguous examples from the repository root with configured Gemini and Adzuna credentials.

```bash
python -m scout.samples --case all
```

The default quota mode shows the proposed query before each page. Type YES only for the specific request you approve. Press Enter on a later page to finish from the evidence already collected.

Each successful case contains the original request, actual clarification exchange, JSON brief and Markdown brief. The generator writes into a fresh case directory and preserves completed cases. If the second case fails, rerun just that case. Review attribution and your account’s publication terms before sharing. [Adzuna terms](https://developer.adzuna.com/docs/terms_of_service)

The test fixtures in `tests/` exercise the pipeline offline. Only live API-backed outputs belong in these sample directories.
