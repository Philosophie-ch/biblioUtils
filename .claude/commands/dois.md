---
description: "Create or update DOIs via Crossref (register new DOIs, update URLs, check status)"
argument-hint: "<action: update|register|check> <details>"
allowed-tools:
  - Bash
  - Read
  - Write
  - Edit
  - AskUserQuestion
---

# DOI Management

The user wants to create, update, or check DOIs. Always use `.venv/bin/python`, never bare `python3`. Credentials are in `src/crossref_doi_api/.env`.

**IMPORTANT: Do NOT execute any DOI script yourself.** Your job is to:
1. Prepare the input files (e.g., CSV) the user needs
2. Print the ready-to-run commands in the correct order
3. Offer to run them only if the user asks

## Input

The user provided: `$ARGUMENTS`

Parse the user's intent into one of these actions:

### Action: Update an existing DOI (URL or metadata)

When the user wants to change where a DOI points (e.g., slug change on philosophie.ch), or to correct its record.

**Read "Correcting an existing DOI" in `src/crossref_doi_api/README.md` first.** Never use `update_dois.py` or `update_dois_enriched.py` for articles, not even to change only the URL: they delete data from the record. Never pipe an answer into a confirmation prompt.

1. **Create the CSV** with the complete record in `data/`, with a descriptive name, as that section explains. Compare it with the current public record, and tell the user everything that would change.

2. **Print the commands** the user should run, in order:

   ```
   # 1. Dry run (verify the XML)
   PYTHONPATH=. .venv/bin/python src/crossref_doi_api/batch_doi_registration.py data/<csv_file> --no-conflict-check --dry-run

   # 2. Sandbox test
   PYTHONPATH=. .venv/bin/python src/crossref_doi_api/batch_doi_registration.py data/<csv_file> --no-conflict-check

   # 3. Production (when ready)
   PYTHONPATH=. .venv/bin/python src/crossref_doi_api/batch_doi_registration.py data/<csv_file> --no-conflict-check --production
   ```

### Action: Register new DOIs

When the user wants to register new DOIs for articles.

1. **Prepare the CSV** in `data/` with at minimum: `bibkey`, `link`, `doi` columns. The enriched registration script can auto-fill metadata from the bibliography.

2. **Print the commands** the user should run, in order:

   ```
   # 1. Dry run (inspect generated XML)
   .venv/bin/python src/crossref_doi_api/batch_doi_registration_enriched.py data/<csv_file> --dry-run --bulk

   # 2. Sandbox test
   .venv/bin/python src/crossref_doi_api/batch_doi_registration_enriched.py data/<csv_file> --bulk

   # 3. Production (when ready)
   .venv/bin/python src/crossref_doi_api/batch_doi_registration_enriched.py data/<csv_file> --production --bulk
   ```

### Action: Check DOI status

When the user wants to verify a DOI is working. Print the command:

```
.venv/bin/python src/crossref_doi_api/check_doi.py <doi>
```

Example: `.venv/bin/python src/crossref_doi_api/check_doi.py 10.48106/dial.v78.i2.07`

This checks: DOI resolution, Crossref API indexing, content negotiation (CSL JSON, BibTeX, RIS), and member account visibility.

## Important notes

- The workflow is always: dry run, then sandbox, then production
- DOI changes can take a few minutes to propagate through Crossref
