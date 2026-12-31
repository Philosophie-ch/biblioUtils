import csv
from pathlib import Path
import polars as pl
import re
from typing import Callable, Dict, List, Tuple

from src.sdk.ResultMonad import Err, try_except_wrapper
from src.sdk.utils import get_logger, remove_extra_whitespace

lgr = get_logger("Markdown Direct References Finder")


type TBiblioData = Tuple[
    tuple[str, ...],  # all bibkeys
    dict[str, str],  # bibkey -> author string
]


def load_biblio_data(bibliography_file: str) -> TBiblioData:

    path = Path(bibliography_file)
    if not path.exists():
        raise FileNotFoundError("The bibliography file does not exist.")

    extension = path.suffix

    match extension:
        case ".ods":
            df = pl.read_ods(bibliography_file, has_header=True, drop_empty_rows=True, columns=["bibkey", "author"])
            bibkeys_l = df['bibkey'].to_list()
            authors_l = df['author'].to_list()
            bibkeys = tuple(remove_extra_whitespace(f"{bibkey}") for bibkey in bibkeys_l)
            author_map = {
                remove_extra_whitespace(f"{bk}"): f"{au}" if au is not None else ""
                for bk, au in zip(bibkeys_l, authors_l)
            }

        case _:
            raise ValueError(f"Format '{extension}' not supported. Only ODS files are supported.")

    return bibkeys, author_map


def read_file(file_path: Path) -> str:
    with open(file_path, 'r', encoding='utf-8') as f:
        content = f.read()
    return content


# Matches [-]@{bibkey}. The character before must not belong to a word, so that email addresses are skipped.
CITATION_PATTERN = re.compile(r'(?<![\w.])(-?)@{?([a-zA-Z0-9_.:$/%&+?<>~#-]+)')


def get_citations(text_bits: tuple[str], citation_pattern: re.Pattern[str]) -> set[str]:
    citations: List[str] = []

    # Iterate through tokens to find citations in text content
    for t in text_bits:
        matches = citation_pattern.findall(t)
        for match in matches:
            citations.append(f"{match[1]}")

    return set(citations)


def is_non_key(k: str) -> bool:
    no_colon = not ":" in k
    is_section = k.lower().startswith("sec:") or "-sec:" in k
    is_definition = k.lower().startswith("def:")
    is_figure = k.lower().startswith("fig:")
    is_lemma = k.lower().startswith("lem:")
    is_theorem = k.lower().startswith("thm:") or "-thm:" in k.lower()
    is_equation = k.lower().startswith("eq:")
    is_statement = k.lower().startswith("sta:")
    is_table = k.lower().startswith("tbl:")
    is_rem = k.lower().startswith("rem:")
    is_proposition = k.lower().startswith("prop:")

    return any(
        (
            no_colon,
            is_section,
            is_definition,
            is_figure,
            is_lemma,
            is_theorem,
            is_equation,
            is_statement,
            is_table,
            is_rem,
            is_proposition,
        )
    )


def key_cleaner(k: str) -> str:
    key = k

    # Remove trailing whitespace
    key = remove_extra_whitespace(key)

    # Remove triple dashes and anything that comes after them, if any
    if "---" in key:
        key = key[: key.find("---")]

    # Remove double dashes and anything that comes after them, if any
    if "--" in key:
        key = key[: key.find("--")]

    # Remove trailing punctuation, if any
    while key and key[-1] in ".?!,;:/":
        key = key[:-1]

    # Remove leading colons or hyphens, if any
    key = key.lstrip(":-")

    return key


def get_keys(citations: set[str]) -> tuple[set[str], set[str]]:

    # Clean first: "@notfur:" is a cross-reference followed by a colon, not a bibkey
    cleaned = {key_cleaner(c) for c in citations} - {""}

    non_keys = {n for n in cleaned if is_non_key(n)}

    return non_keys, cleaned - non_keys


def biblio_keys(keys: set[str], all_bibkeys: tuple[str, ...]) -> tuple[set[str], set[str]]:

    bibkeys = {bk for bk in keys if bk in all_bibkeys}

    non_bibkeys = keys - bibkeys

    return bibkeys, non_bibkeys


type TSegregatedKeys = Tuple[
    set[str],  # Direct references
    set[str],  # Bibkeys not in bibfile
    set[str],  # Non-bibkeys
]


def get_segregated_keys(
    all_bibkeys: tuple[str, ...],
    md_content: str,
) -> TSegregatedKeys:

    # The front matter counts too: works in "nocite", "thanks" or "abstract" are printed in the references
    citations = get_citations((md_content,), CITATION_PATTERN)
    non_keys, apparent_keys = get_keys(citations)
    direct_refs, non_biblio_bibkeys = biblio_keys(apparent_keys, all_bibkeys)

    return direct_refs, non_biblio_bibkeys, non_keys


type TResultDict = Dict[
    str,
    TSegregatedKeys,
]


def extract_year(bibkey: str) -> str:
    after_colon = bibkey[bibkey.rfind(":") + 1 :] if ":" in bibkey else ""
    return after_colon[:4] if len(after_colon) >= 4 and after_colon[:4].isdigit() else ""


def extract_family_names(author_str: str) -> tuple[str, ...]:
    if not author_str:
        return ()
    return tuple(a.strip().split(", ")[0].strip() if ", " in a else a.strip() for a in author_str.split(" and "))


def bibkey_sort_key(bibkey: str, author_map: dict[str, str]) -> tuple[tuple[str, ...], str, str]:
    return (
        tuple(n.lower() for n in extract_family_names(author_map.get(bibkey, ""))),
        extract_year(bibkey),
        bibkey,
    )


def sort_bibkeys(bibkeys: set[str], author_map: dict[str, str]) -> tuple[str, ...]:
    return tuple(sorted(bibkeys, key=lambda bk: bibkey_sort_key(bk, author_map)))


def validate_output_path(output_file: str) -> Path:
    path = Path(output_file)
    # if not path.exists():
    # raise FileNotFoundError("The output file does not exist.")

    extension = path.suffix
    if extension != ".csv":
        raise ValueError(f"Format '{extension}' not supported. Only CSV files are supported.")
    return path


def write_output_csv(
    output_path: Path,
    result_dict: TResultDict,
    author_map: dict[str, str],
    sort: bool = False,
) -> None:

    joiner: Callable[[set[str]], str] = (
        (lambda s: ", ".join(sort_bibkeys(s, author_map))) if sort else (lambda s: ", ".join(s))
    )

    with open(output_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["bibkey", "direct_references", "bibkey_not_in_bibfile", "non_bibkey"])

        writer.writeheader()
        writer.writerows(
            {
                "bibkey": bibkey,
                "direct_references": joiner(direct_refs),
                "bibkey_not_in_bibfile": joiner(bibkey_not_in_bibfile),
                "non_bibkey": ", ".join(non_bibkey),
            }
            for bibkey, (direct_refs, bibkey_not_in_bibfile, non_bibkey) in result_dict.items()
        )

    return None


def gen_dltc_filename(path: Path) -> str:
    stem = path.stem
    stripped = remove_extra_whitespace(stem)

    # Replace the last occurrence of "-" with ":"
    last_hyphen = stripped.rfind("-")

    if last_hyphen != -1:
        return f"{stripped[:last_hyphen]}:{stripped[last_hyphen + 1:]}"
    else:
        return stripped


def short_name(stem: str) -> str:
    """Drop the initials of each author: "oconaill_d-pearson-2023" becomes "oconaill-pearson-2023"."""
    return re.sub(r"_[a-z]+", "", stem)


def select_articles(markdown_files: list[Path], articles: list[str]) -> list[Path]:
    """Keep only the given articles, in the given order. Names work with or without the initials of the authors."""
    selected: list[Path] = []
    for name in articles:
        matches = [f for f in markdown_files if f.stem == name] or [
            f for f in markdown_files if short_name(f.stem) == name
        ]
        if len(matches) != 1:
            raise ValueError(f"Expected one markdown file for \x27{name}\x27, found {[f.stem for f in matches]}.")
        selected.append(matches[0])
    return selected


@try_except_wrapper(lgr)
def main(
    bibliography_file: str,
    root_dirs: list[str],
    output_file: str,
    sort: bool = False,
    articles: list[str] | None = None,
) -> None:

    root_paths = [Path(d) for d in root_dirs]
    for root_path in root_paths:
        if not root_path.exists():
            raise FileNotFoundError(f"The root directory '{root_path}' does not exist.")

    output_path = validate_output_path(output_file)

    lgr.info(f"Loading bibkeys from '{bibliography_file}'...")
    all_bibkeys, author_map = load_biblio_data(bibliography_file)
    lgr.info(f"Loaded {len(all_bibkeys)} bibkeys.")

    lgr.info(f"Looking for markdown files in {root_dirs}...")
    all_markdown_files = [f for root_path in root_paths for f in sorted(root_path.rglob("*.md"))]
    lgr.info(f"Found {len(all_markdown_files)} markdown files.")
    # lgr.info(
    # f"Printing up to the first 10 markdown files: {tuple(zip(
    # tuple(f.name for f in all_markdown_files[:10]),
    # tuple(f.stem for f in all_markdown_files[:10]),
    # ))}"
    # )
    markdown_files = [f for f in all_markdown_files if gen_dltc_filename(f) in all_bibkeys]
    lgr.info(f"Found {len(markdown_files)} markdown articles.")
    # lgr.info(f"Printing the markdown files found: {tuple(f.stem for f in markdown_files)}")

    if len(markdown_files) == 0:
        raise ValueError("No markdown files found.")

    if len(set(markdown_files)) != len(markdown_files):
        raise ValueError("Duplicate markdown files found.")

    if articles:
        markdown_files = select_articles(markdown_files, articles)

    lgr.info(f"Processing {len(markdown_files)} markdown files...")
    result_dict: TResultDict = {f"{f.stem}": get_segregated_keys(all_bibkeys, read_file(f)) for f in markdown_files}

    lgr.info(f"Writing output to '{output_file}'..." + (" (sorted)" if sort else ""))
    write_output_csv(output_path, result_dict, author_map, sort)

    lgr.info("Success! All articles processed.")

    return None


def cli() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Find direct references in markdown files.")

    parser.add_argument(
        "-b",
        "--bibliography-file",
        type=str,
        help="The bibliography file in ODS format.",
        required=True,
    )

    parser.add_argument(
        "-r",
        "--root-dirs",
        nargs="+",
        help="One or more directories where the markdown files are located. Rows come out in this order.",
        required=True,
    )

    parser.add_argument(
        "-o",
        "--output-file",
        type=str,
        help="The output file in CSV format.",
        required=True,
    )

    parser.add_argument(
        "-s",
        "--sort",
        action="store_true",
        help="Sort bibkeys by author family name, then year, then bibkey.",
    )

    parser.add_argument(
        "-a",
        "--articles",
        nargs="+",
        help="Only process these articles, e.g. \x27simon-2023 stanton_kh-2024\x27. Default: all.",
    )

    args = parser.parse_args()

    result = main(args.bibliography_file, args.root_dirs, args.output_file, args.sort, args.articles)

    if isinstance(result, Err):
        lgr.error("An error occured. Please check the logs for more information.")

    return None


if __name__ == "__main__":
    cli()
