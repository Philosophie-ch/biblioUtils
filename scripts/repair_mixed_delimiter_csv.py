"""
Repair a comma-separated CSV in which some rows were pasted tab-separated.

Assumes one record per physical line (no legitimate multi-line fields). Lines
without tabs are copied verbatim. A line containing tabs is split on tabs; any
chunk that itself holds comma-separated fields (the leading or trailing part of
a half-pasted row) is parsed as CSV, closing or opening the dangling quote that
the paste left behind. The repaired line is re-serialised as proper CSV.

Usage:
    python3 scripts/repair_mixed_delimiter_csv.py <input.csv> <output.csv> [--check]

--check prints the repaired rows (key fields) without writing anything.
"""

import csv
import io
import sys


def parse_csv_fragment(text: str, trailing: bool) -> list[str]:
    """
    Parse a CSV fragment, tolerating one unbalanced quote at either end.

    A trailing fragment (after the tabs) most likely lost its opening quote,
    a leading fragment (before the tabs) its closing quote; try that first.
    """
    candidates = ['"' + text, text + '"', text] if trailing else [text + '"', '"' + text, text]
    for candidate in candidates:
        try:
            rows = list(csv.reader(io.StringIO(candidate), strict=True))
        except csv.Error:
            continue
        if len(rows) == 1:
            return rows[0]
    raise ValueError(f"Cannot parse CSV fragment: {text[:120]!r}")


def repair_line(line: str) -> list[str]:
    chunks = line.split("\t")
    fields: list[str] = []
    last = len(chunks) - 1
    for i, chunk in enumerate(chunks):
        if (i == 0 or i == last) and "," in chunk:
            fields.extend(parse_csv_fragment(chunk, trailing=(i == last and i > 0)))
        else:
            fields.append(chunk)
    return fields


def fit_width(fields: list[str], width: int, line_no: int) -> list[str]:
    if len(fields) < width:
        return fields + [""] * (width - len(fields))
    extra = fields[width:]
    if any(f.strip() for f in extra):
        raise ValueError(f"Line {line_no}: {len(fields)} fields, non-empty values beyond column {width}: {extra}")
    return fields[:width]


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    check = "--check" in sys.argv
    if len(args) != 2:
        print(__doc__)
        sys.exit(1)
    src, dst = args

    with open(src, encoding="utf-8", newline="") as f:
        lines = f.read().split("\n")

    header = next(csv.reader([lines[0]]))
    width = len(header)
    out_lines: list[str] = []
    repaired = 0

    for no, line in enumerate(lines, start=1):
        line = line.rstrip("\r")
        if no == 1 or "\t" not in line:
            out_lines.append(line)
            continue
        fields = fit_width(repair_line(line), width, no)
        row = dict(zip(header, fields))
        print(f"Line {no}: repaired -> id={row.get('id')} urlname={row.get('urlname')} "
              f"link={row.get('link')} bibkey={row.get('bibkey')} doi={row.get('doi')} title={row.get('title')!r}")
        buf = io.StringIO()
        csv.writer(buf, lineterminator="").writerow(fields)
        out_lines.append(buf.getvalue())
        repaired += 1

    print(f"{repaired} line(s) repaired")
    if check:
        return
    with open(dst, "w", encoding="utf-8", newline="") as f:
        f.write("\n".join(out_lines))
    print(f"Written: {dst}")


if __name__ == "__main__":
    main()
