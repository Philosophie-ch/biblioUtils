---
description: "Extract bibkeys referenced in a markdown article (Pandoc-style citations)"
argument-hint: "<author name or path to markdown file or directory>"
allowed-tools:
  - Bash
  - Read
  - Write
---

# Extract Bibkeys from Markdown Article

The user wants to extract bibkeys (Pandoc-style citations like `@smith_j:2020`) from one or more markdown articles.

## Input

The user provided: `$ARGUMENTS`

This could be:
- An author name (e.g., "pell") to search for in the Dialectica markdown articles
- A direct path to a markdown file or directory
- A bibkey (e.g., "pell_s-2024")

## Step 1: Locate the markdown file(s)

If the user gave a **path**, use it directly.

If the user gave an **author name or bibkey**, search for matching files:

```bash
find /home/alebg/philosophie-ch/Dropbox/philosophie-ch/dltc-workhouse/ -iname "*<name>*" -type f 2>/dev/null
```

If multiple matches are found, show them and ask the user which one(s) to process.

## Step 2: Print the command

Do NOT execute the extraction yourself. Instead, **print the ready-to-run command** for the user with a sensible output path.

Always use `.venv/bin/python`, never bare `python3`. Use `data/` as the output directory with a descriptive filename based on the article identifier.

Print the command like this:

```
.venv/bin/python src/utils/md_direct_refs.py \
  -b data/biblio-v11-table.ods \
  -r <directory-containing-the-markdown-file> \
  -o data/bibkeys_<identifier>.csv \
  -s
```

Notes for constructing the command:
- `-r` must be the **directory** containing the `.md` file, not the file itself
- `-s` sorts bibkeys by author family name, then year
- Output filename should include the article identifier (e.g., `bibkeys_pell_s-2024.csv`)
- The bibliography file is `data/biblio-v11-table.ods`

Then offer: "Want me to run it for you?"

Only execute if the user says yes.

## Step 3: Show results (only if the user asked you to run it)

Read and display the output CSV. The columns are:
- `bibkey`: the article being analyzed
- `direct_references`: bibkeys cited in the article (comma-separated)
- `bibkey_not_in_bibfile`: cited bibkeys not found in the bibliography
- `non_bibkey`: references that aren't bibkeys (section/figure refs etc.)

Highlight any bibkeys not found in the bibliography, as these may need attention.
