# Historical live samples

Both cases used one approved page of actual Adzuna results and Gemini analysis. Each folder preserves the original request, clarification history and both report formats.

- [Bengaluru request](clear_request/request.md) · [Markdown](clear_request/brief.md) · [JSON](clear_request/brief.json)
- [Houston clarification](ambiguous_request/request.md) · [Markdown](ambiguous_request/brief.md) · [JSON](ambiguous_request/brief.json)

These historical outputs predate the current rules. The Houston recommendations include education and a broad discipline. The older parser found no comparable pay in either sample. Original exports lack the evidence needed to reconstruct all exclusion reasons.

The original retrieval date for both is 12 December 2026 UTC. The app labels these saved previews and offers their original files. Offline recalculation uses retained postings and historical classifications, preserves the original date and exchanges, and marks its provenance in the report. It cannot recover provider fields that were never saved.

## Reproduction

With the original local SQLite checkpoints and run pointers, recalculate from saved classifications and snippets without network calls. Private checkpoints are excluded from Git.

```bash
python -m scout.samples --offline --case all --output .local/reprocessed
```

For new live samples with your own configured credentials, run the following command.

```bash
python -m scout.samples --case all --output .local/new-samples
```

Each live case requires at least one approved HTTP attempt plus model calls. The command asks before every Gemini invocation and every Adzuna attempt. Review the proposed action before typing YES. Declining a model invocation stops generation. Press Enter at a later confirmation to finish with existing results. Use a fresh output directory. Review the evidence before replacing any published report.
