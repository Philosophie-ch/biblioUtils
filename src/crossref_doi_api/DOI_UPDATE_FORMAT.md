# DOI Update CSV Format

This document describes the CSV format for updating existing DOIs using `update_dois.py`.

**Don't use this script for articles: it deletes data from their records.** See "Correcting an existing DOI" in the README of this folder.

## CSV Columns

| Column | Required | Description |
|--------|----------|-------------|
| `doi` | Yes | The existing DOI to update (e.g., "10.48106/dial.v8.i32.06") |
| `link` | For full updates | The new URL where the DOI should point |
| `secondary_urls` | For resource-only updates | JSON array of additional URLs |
| `update_type` | No | Either "resource-only" or "full". If empty: "full" when the row has a `link`, "resource-only" when it only has `secondary_urls` |

## Update Types

### Full Updates
- **When to use**: To change where a DOI points to, even on the same domain
- **What it does**: Replaces the whole record at Crossref
- **CSV format**: Give a `link`

### Resource-Only Updates
- **When to use**: To add secondary URLs
- **What it does**: Sends only the secondary URLs. It cannot change the address the DOI points to
- **CSV format**: Give `secondary_urls` and no `link`

## Example CSV Files

### Resource-Only Updates
```csv
doi,secondary_urls,update_type
10.48106/dial.v8.i32.06,"[{""url"": ""https://mirror.example.com/kroener-1954c"", ""type"": ""mirror""}]",resource-only
```

### Full Updates
```csv
doi,link,update_type
10.48106/dial.v8.i32.06,https://newdomain.com/kroener-1954c,full
```

## Important Notes

1. **Timing**: Updates may take time to propagate through Crossref's system
2. **Validation**: Always test with `--dry-run` first to validate your XML before submitting

## Usage Example

```bash
# Test with dry run first
python update_dois.py updates.csv --dry-run

# Sandbox (default)
python update_dois.py updates.csv

# Real DOIs
python update_dois.py updates.csv --production
```