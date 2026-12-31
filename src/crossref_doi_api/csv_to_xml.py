"""
CSV to Crossref XML Generator

This script converts a CSV file containing publication data into individual 
Crossref XML files for DOI registration.

CSV Format Requirements:
=======================

Required Headers:
- doi: The DOI to register (e.g., "10.48106/test.2025.001")
- title: Article/publication title
- link: URL where the publication can be accessed
- _year: Year of publication (YYYY format)
- author_given_name: First name of primary author
- author_surname: Last name of primary author

Optional Headers:
- subtitle: Article subtitle
- journal_title: Journal name
- journal_issn: Journal ISSN
- volume: Journal volume number
- issue: Journal issue number
- first_page: Starting page number
- last_page: Ending page number
- publication_month: Month of publication (1-12)
- publication_day: Day of publication (1-31)
- language: Publication language (ISO 639-1 code)
- abstract: Article abstract/summary
- keywords: Comma-separated keywords
- additional_authors: JSON array of additional authors with given_name and surname
- license_url: URL of the licence (e.g. "https://creativecommons.org/licenses/by/4.0")
- citations: JSON array of the works cited, each with key and text

A submission replaces the whole Crossref record: leaving out license_url or citations deletes them there.

Example CSV:
===========
doi,title,link,_year,author_given_name,author_surname,journal_title,volume,issue,first_page,last_page
10.48106/test.2025.001,Example Article,https://philosophie.ch/articles/001,2025,John,Doe,Philosophy Review,1,1,1,10
"""

from pathlib import Path
import csv
import json
import tempfile
from typing import Dict, Any, List, Optional, Union, Generator, Tuple
from datetime import datetime
from dotenv import load_dotenv

JSONValue = Union[str, int, float, bool, None, Dict[str, Any], List[Any]]
JSONObject = Dict[str, JSONValue]


class CSVToXMLConverter:
    """Convert CSV publication data to Crossref XML files."""

    def __init__(self, depositor_name: str = "Philosophie.ch", depositor_email: str = "philipp.blum@philosophie.ch"):
        """
        Initialize the converter.

        Parameters
        ----------
        depositor_name : str
            Name of the organization depositing DOIs
        depositor_email : str
            Email address of the depositor
        """
        self.depositor_name = depositor_name
        self.depositor_email = depositor_email
        self.required_fields = {'doi', 'title', 'link', '_year', 'author_given_name', 'author_surname'}
        self.optional_fields = {
            'subtitle',
            'journal_title',
            'journal_issn',
            'volume',
            'issue',
            'first_page',
            'last_page',
            'publication_month',
            'publication_day',
            'language',
            'abstract',
            'keywords',
            'additional_authors',
            'license_url',
            'citations',
        }

    def validate_csv_row(self, row: Dict[str, str], row_num: int) -> List[str]:
        """
        Validate a CSV row for required fields.

        Parameters
        ----------
        row : Dict[str, str]
            CSV row data
        row_num : int
            Row number for error reporting

        Returns
        -------
        List[str]
            List of validation errors (empty if valid)
        """
        errors = []

        # Check required fields
        for field in self.required_fields:
            if field not in row or not row[field].strip():
                errors.append(f"Row {row_num}: Missing required field '{field}'")

        # Validate data types and formats
        if '_year' in row and row['_year']:
            try:
                year = int(row['_year'])
                if year < 1000 or year > 9999:
                    errors.append(f"Row {row_num}: Invalid year format '{row['_year']}'")
            except ValueError:
                errors.append(f"Row {row_num}: Year must be a number")

        # Validate DOI format
        if 'doi' in row and row['doi']:
            doi = row['doi'].strip()
            if not doi.startswith('10.'):
                errors.append(f"Row {row_num}: DOI must start with '10.' (got: '{doi}')")

        # Validate URL format
        if 'link' in row and row['link']:
            url = row['link'].strip()
            if not (url.startswith('http://') or url.startswith('https://')):
                errors.append(f"Row {row_num}: Invalid URL format '{url}'")

        return errors

    def parse_additional_authors(self, authors_json: str) -> List[Dict[str, str]]:
        """
        Parse additional authors from JSON string.

        Parameters
        ----------
        authors_json : str
            JSON string containing author data

        Returns
        -------
        List[Dict[str, str]]
            List of author dictionaries with given_name and surname
        """
        if not authors_json.strip():
            return []

        try:
            authors = json.loads(authors_json)
            if not isinstance(authors, list):
                return []

            parsed_authors = []
            for author in authors:
                if isinstance(author, dict) and 'given_name' in author and 'surname' in author:
                    parsed_authors.append(
                        {'given_name': str(author['given_name']).strip(), 'surname': str(author['surname']).strip()}
                    )
            return parsed_authors
        except (json.JSONDecodeError, KeyError, TypeError):
            return []

    def _timestamp(self) -> str:
        """
        Return the time as 19 digits, like update_dois.py.

        Crossref ignores a submission whose timestamp is not a larger number than the previous one of that DOI,
        so a shorter timestamp always loses against a longer one, however old.
        """
        now = datetime.now()
        return now.strftime('%Y%m%d%H%M%S') + f"{now.microsecond // 10:05d}"

    def _license_lines(self, data: Dict[str, str]) -> List[str]:
        """Generate the licence element (empty list if there is none). It goes between pages and doi_data."""
        if 'license_url' not in data:
            return []
        return [
            '        <ai:program xmlns:ai="http://www.crossref.org/AccessIndicators.xsd" name="AccessIndicators">',
            f'          <ai:license_ref>{self._escape_xml(data["license_url"])}</ai:license_ref>',
            '        </ai:program>',
        ]

    def _citation_lines(self, data: Dict[str, str]) -> List[str]:
        """
        Generate the list of works cited (empty list if there is none). It goes after doi_data.

        Raises an error if the JSON is wrong, because submitting without the list would delete it at Crossref.
        """
        if 'citations' not in data:
            return []
        lines = ['        <citation_list>']
        for citation in json.loads(data['citations']):
            lines.extend(
                [
                    f'          <citation key="{self._escape_xml(citation["key"])}">',
                    f'            <unstructured_citation>{self._escape_xml(citation["text"])}</unstructured_citation>',
                    '          </citation>',
                ]
            )
        lines.append('        </citation_list>')
        return lines

    def generate_xml(self, row_data: Dict[str, str], batch_id: str) -> str:
        """
        Generate Crossref XML for a single publication.

        Parameters
        ----------
        row_data : Dict[str, str]
            Publication data from CSV row
        batch_id : str
            Unique batch identifier

        Returns
        -------
        str
            Generated XML content
        """
        data = {k: v.strip() for k, v in row_data.items() if v.strip()}

        missing = [f for f in ('journal_title', 'journal_issn', 'language') if f not in data]
        if missing:
            doi = data.get('doi', '?')
            raise ValueError(f"DOI {doi}: missing required fields: {', '.join(missing)}")

        timestamp = self._timestamp()

        # Parse additional authors
        additional_authors = []
        if 'additional_authors' in data:
            additional_authors = self.parse_additional_authors(data['additional_authors'])

        # Build XML
        xml_lines = [
            '<?xml version="1.0" encoding="UTF-8"?>',
            '<doi_batch version="5.4.0" xmlns="http://www.crossref.org/schema/5.4.0"',
            '           xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"',
            '           xsi:schemaLocation="http://www.crossref.org/schema/5.4.0',
            '           http://www.crossref.org/schema/crossref5.4.0.xsd">',
            '',
            '  <head>',
            f'    <doi_batch_id>{batch_id}</doi_batch_id>',
            f'    <timestamp>{timestamp}</timestamp>',
            '    <depositor>',
            f'      <depositor_name>{self.depositor_name}</depositor_name>',
            f'      <email_address>{self.depositor_email}</email_address>',
            '    </depositor>',
            f'    <registrant>{self.depositor_name}</registrant>',
            '  </head>',
            '',
            '  <body>',
            '    <journal>',
            f'      <journal_metadata language="{data["language"]}">',
            f'        <full_title>{self._escape_xml(data["journal_title"])}</full_title>',
            f'        <issn media_type="electronic">{data["journal_issn"]}</issn>',
            '      </journal_metadata>',
            '',
        ]

        # Add journal issue if volume/issue specified
        if 'volume' in data or 'issue' in data:
            xml_lines.extend(
                [
                    '      <journal_issue>',
                    '        <publication_date media_type="online">',
                    f'          <year>{data["_year"]}</year>',
                ]
            )

            if 'publication_month' in data:
                xml_lines.append(f'          <month>{data["publication_month"]}</month>')
            if 'publication_day' in data:
                xml_lines.append(f'          <day>{data["publication_day"]}</day>')

            xml_lines.append('        </publication_date>')

            if 'volume' in data:
                xml_lines.extend(
                    [
                        '        <journal_volume>',
                        f'          <volume>{data["volume"]}</volume>',
                        '        </journal_volume>',
                    ]
                )

            if 'issue' in data:
                xml_lines.append(f'        <issue>{data["issue"]}</issue>')

            xml_lines.append('      </journal_issue>')
            xml_lines.append('')

        # Add article data
        xml_lines.extend(
            [
                '      <journal_article publication_type="full_text">',
                '        <titles>',
                f'          <title>{self._escape_xml(data["title"])}</title>',
            ]
        )

        if 'subtitle' in data:
            xml_lines.append(f'          <subtitle>{self._escape_xml(data["subtitle"])}</subtitle>')

        xml_lines.append('        </titles>')

        # Add contributors
        xml_lines.append('        <contributors>')
        xml_lines.extend(
            [
                '          <person_name sequence="first" contributor_role="author">',
                f'            <given_name>{self._escape_xml(data["author_given_name"])}</given_name>',
                f'            <surname>{self._escape_xml(data["author_surname"])}</surname>',
                '          </person_name>',
            ]
        )

        # Add additional authors
        for author in additional_authors:
            xml_lines.extend(
                [
                    '          <person_name sequence="additional" contributor_role="author">',
                    f'            <given_name>{self._escape_xml(author["given_name"])}</given_name>',
                    f'            <surname>{self._escape_xml(author["surname"])}</surname>',
                    '          </person_name>',
                ]
            )

        xml_lines.append('        </contributors>')

        # Add publication date
        xml_lines.extend(['        <publication_date media_type="online">', f'          <year>{data["_year"]}</year>'])

        if 'publication_month' in data:
            xml_lines.append(f'          <month>{data["publication_month"]}</month>')
        if 'publication_day' in data:
            xml_lines.append(f'          <day>{data["publication_day"]}</day>')

        xml_lines.append('        </publication_date>')

        # Add pages if specified
        if 'first_page' in data or 'last_page' in data:
            xml_lines.append('        <pages>')
            if 'first_page' in data:
                xml_lines.append(f'          <first_page>{data["first_page"]}</first_page>')
            if 'last_page' in data:
                xml_lines.append(f'          <last_page>{data["last_page"]}</last_page>')
            xml_lines.append('        </pages>')

        xml_lines.extend(self._license_lines(data))

        # Add DOI data
        xml_lines.extend(
            [
                '        <doi_data>',
                f'          <doi>{data["doi"]}</doi>',
                f'          <resource>{data["link"]}</resource>',
                '        </doi_data>',
                *self._citation_lines(data),
                '      </journal_article>',
                '',
                '    </journal>',
                '  </body>',
                '</doi_batch>',
            ]
        )

        return '\n'.join(xml_lines)

    def generate_xml_from_csv(self, csv_file: Union[str, Path]) -> Generator[Tuple[str, Dict[str, str]], None, None]:
        """
        Generate XML strings from CSV file without creating physical files.

        Parameters
        ----------
        csv_file : str or Path
            Input CSV file path

        Yields
        ------
        Tuple[str, Dict[str, str]]
            Tuple of (xml_content, row_metadata) where:
            - xml_content: Generated XML string ready for submission
            - row_metadata: Dictionary with 'doi', 'title', 'row_number' for tracking
        """
        csv_path = Path(csv_file)
        if not csv_path.exists():
            raise FileNotFoundError(f"CSV file not found: {csv_file}")

        batch_prefix = f"philosophie-batch-{datetime.now().strftime('%Y%m%d-%H%M%S')}"

        with open(csv_path, 'r', encoding='utf-8') as f:
            reader = csv.DictReader(f)

            # Validate headers
            missing_headers = self.required_fields - set(reader.fieldnames or [])
            if missing_headers:
                raise ValueError(f"Missing required CSV headers: {', '.join(missing_headers)}")

            # Process each row
            for row_num, row in enumerate(reader, start=2):  # Start at 2 (header is row 1)
                # Validate row
                row_errors = self.validate_csv_row(row, row_num)
                if row_errors:
                    raise ValueError(f"Row {row_num} validation failed: {'; '.join(row_errors)}")

                # Each submission needs a unique batch ID for Crossref tracking
                batch_id = f"{batch_prefix}-{row_num:04d}"

                # Generate XML content
                xml_content = self.generate_xml(row, batch_id)

                # Create metadata for tracking
                metadata = {
                    'doi': str(row['doi']).strip(),
                    'title': str(row.get('title', '')).strip(),
                    'row_number': str(row_num),
                    'batch_id': str(batch_id),
                    'batch_prefix': str(batch_prefix),
                }

                yield xml_content, metadata

    def _generate_article_fragment(self, data: Dict[str, str], additional_authors: List[Dict[str, str]]) -> List[str]:
        """Generate XML lines for a single journal_article element."""
        lines = [
            '      <journal_article publication_type="full_text">',
            '        <titles>',
            f'          <title>{self._escape_xml(data["title"])}</title>',
        ]

        if 'subtitle' in data:
            lines.append(f'          <subtitle>{self._escape_xml(data["subtitle"])}</subtitle>')

        lines.append('        </titles>')

        lines.append('        <contributors>')
        lines.extend(
            [
                '          <person_name sequence="first" contributor_role="author">',
                f'            <given_name>{self._escape_xml(data["author_given_name"])}</given_name>',
                f'            <surname>{self._escape_xml(data["author_surname"])}</surname>',
                '          </person_name>',
            ]
        )
        for author in additional_authors:
            lines.extend(
                [
                    '          <person_name sequence="additional" contributor_role="author">',
                    f'            <given_name>{self._escape_xml(author["given_name"])}</given_name>',
                    f'            <surname>{self._escape_xml(author["surname"])}</surname>',
                    '          </person_name>',
                ]
            )
        lines.append('        </contributors>')

        lines.extend(['        <publication_date media_type="online">', f'          <year>{data["_year"]}</year>'])
        if 'publication_month' in data:
            lines.append(f'          <month>{data["publication_month"]}</month>')
        if 'publication_day' in data:
            lines.append(f'          <day>{data["publication_day"]}</day>')
        lines.append('        </publication_date>')

        if 'first_page' in data or 'last_page' in data:
            lines.append('        <pages>')
            if 'first_page' in data:
                lines.append(f'          <first_page>{data["first_page"]}</first_page>')
            if 'last_page' in data:
                lines.append(f'          <last_page>{data["last_page"]}</last_page>')
            lines.append('        </pages>')

        lines.extend(self._license_lines(data))

        lines.extend(
            [
                '        <doi_data>',
                f'          <doi>{data["doi"]}</doi>',
                f'          <resource>{data["link"]}</resource>',
                '        </doi_data>',
                *self._citation_lines(data),
                '      </journal_article>',
            ]
        )

        return lines

    def generate_bulk_xml_from_csv(self, csv_file: Union[str, Path]) -> Tuple[str, Dict[str, Any]]:
        """
        Generate a single XML file containing all articles from the CSV.

        All articles must share the same journal_title, journal_issn, and language.

        Returns
        -------
        Tuple[str, Dict[str, Any]]
            (xml_content, metadata) where metadata includes batch_id and DOI list
        """
        csv_path = Path(csv_file)
        if not csv_path.exists():
            raise FileNotFoundError(f"CSV file not found: {csv_file}")

        batch_id = f"philosophie-batch-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        timestamp = self._timestamp()

        with open(csv_path, 'r', encoding='utf-8') as f:
            reader = csv.DictReader(f)

            missing_headers = self.required_fields - set(reader.fieldnames or [])
            if missing_headers:
                raise ValueError(f"Missing required CSV headers: {', '.join(missing_headers)}")

            rows = list(reader)

        if not rows:
            raise ValueError("CSV file contains no data rows")

        # Validate all rows first
        for row_num, row in enumerate(rows, start=2):
            row_errors = self.validate_csv_row(row, row_num)
            if row_errors:
                raise ValueError(f"Row {row_num} validation failed: {'; '.join(row_errors)}")

        # Extract journal metadata from first row
        first_data = {k: v.strip() for k, v in rows[0].items() if v.strip()}
        missing = [f for f in ('journal_title', 'journal_issn') if f not in first_data]
        if missing:
            raise ValueError(f"First row missing required fields: {', '.join(missing)}")

        journal_title = first_data['journal_title']
        journal_issn = first_data['journal_issn']
        # journal_metadata language = language of the journal title itself, default "en"
        journal_language = first_data.get('journal_language', 'en')

        # Build the single XML
        xml_lines = [
            '<?xml version="1.0" encoding="UTF-8"?>',
            '<doi_batch version="5.4.0" xmlns="http://www.crossref.org/schema/5.4.0"',
            '           xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"',
            '           xsi:schemaLocation="http://www.crossref.org/schema/5.4.0',
            '           http://www.crossref.org/schema/crossref5.4.0.xsd">',
            '',
            '  <head>',
            f'    <doi_batch_id>{batch_id}</doi_batch_id>',
            f'    <timestamp>{timestamp}</timestamp>',
            '    <depositor>',
            f'      <depositor_name>{self.depositor_name}</depositor_name>',
            f'      <email_address>{self.depositor_email}</email_address>',
            '    </depositor>',
            f'    <registrant>{self.depositor_name}</registrant>',
            '  </head>',
            '',
            '  <body>',
            '    <journal>',
            f'      <journal_metadata language="{journal_language}">',
            f'        <full_title>{self._escape_xml(journal_title)}</full_title>',
            f'        <issn media_type="electronic">{journal_issn}</issn>',
            '      </journal_metadata>',
            '',
        ]

        dois = []
        for row in rows:
            data = {k: v.strip() for k, v in row.items() if v.strip()}
            missing = [f for f in ('journal_title', 'journal_issn', 'language') if f not in data]
            if missing:
                raise ValueError(f"DOI {data.get('doi', '?')}: missing required fields: {', '.join(missing)}")

            additional_authors = []
            if 'additional_authors' in data:
                additional_authors = self.parse_additional_authors(data['additional_authors'])

            xml_lines.extend(self._generate_article_fragment(data, additional_authors))
            xml_lines.append('')
            dois.append(data['doi'])

        xml_lines.extend(
            [
                '    </journal>',
                '  </body>',
                '</doi_batch>',
            ]
        )

        metadata = {
            'batch_id': batch_id,
            'total_dois': len(dois),
            'dois': dois,
        }

        return '\n'.join(xml_lines), metadata

    def _escape_xml(self, text: str) -> str:
        """Escape XML special characters."""
        return (
            text.replace('&', '&amp;')
            .replace('<', '&lt;')
            .replace('>', '&gt;')
            .replace('"', '&quot;')
            .replace("'", '&apos;')
        )

    def process_csv(self, csv_file: Union[str, Path], output_dir: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
        """
        Process CSV file and generate XML files.

        Parameters
        ----------
        csv_file : str or Path
            Path to input CSV file
        output_dir : str or Path, optional
            Directory to save XML files (defaults to temp directory)

        Returns
        -------
        Dict[str, Any]
            Processing results with statistics and file paths
        """
        csv_path = Path(csv_file)
        if not csv_path.exists():
            raise FileNotFoundError(f"CSV file not found: {csv_file}")

        # Create output directory
        if output_dir is None:
            output_dir = Path(tempfile.mkdtemp(prefix="crossref_xml_"))
        else:
            output_dir = Path(output_dir)
            output_dir.mkdir(parents=True, exist_ok=True)

        results: Dict[str, Any] = {
            'success': True,
            'total_rows': 0,
            'processed': 0,
            'errors': [],
            'xml_files': [],
            'output_directory': str(output_dir),
            'batch_id': f"philosophie-batch-{datetime.now().strftime('%Y%m%d-%H%M%S')}",
        }

        try:
            with open(csv_path, 'r', encoding='utf-8') as f:
                reader = csv.DictReader(f)

                # Validate headers
                missing_headers = self.required_fields - set(reader.fieldnames or [])
                if missing_headers:
                    results['success'] = False
                    errors_list = results['errors']
                    if isinstance(errors_list, list):
                        errors_list.append(f"Missing required CSV headers: {', '.join(missing_headers)}")
                    return results

                # Process rows
                for row_num, row in enumerate(reader, start=2):  # Start at 2 (header is row 1)
                    total_rows = results['total_rows']
                    if isinstance(total_rows, int):
                        results['total_rows'] = total_rows + 1

                    # Validate row
                    row_errors = self.validate_csv_row(row, row_num)
                    if row_errors:
                        errors_list = results['errors']
                        if isinstance(errors_list, list):
                            errors_list.extend(row_errors)
                        continue

                    try:
                        # Generate XML
                        batch_id = results['batch_id']
                        if isinstance(batch_id, str):
                            xml_content = self.generate_xml(row, batch_id)

                            # Save to file
                            doi_safe = row['doi'].replace('/', '_').replace('.', '_')
                            xml_filename = f"{doi_safe}.xml"
                            xml_path = output_dir / xml_filename

                            with open(xml_path, 'w', encoding='utf-8') as xml_file:
                                xml_file.write(xml_content)

                            xml_files = results['xml_files']
                            if isinstance(xml_files, list):
                                xml_files.append(str(xml_path))

                            processed = results['processed']
                            if isinstance(processed, int):
                                results['processed'] = processed + 1

                    except Exception as e:
                        errors_list = results['errors']
                        if isinstance(errors_list, list):
                            errors_list.append(f"Row {row_num}: Error generating XML: {e}")

        except Exception as e:
            results['success'] = False
            errors_list = results['errors']
            if isinstance(errors_list, list):
                errors_list.append(f"Error reading CSV file: {e}")

        errors_list = results['errors']
        if isinstance(errors_list, list) and errors_list:
            results['success'] = False

        return results


def main() -> int:
    """Main function for command-line usage."""
    load_dotenv()

    import argparse

    parser = argparse.ArgumentParser(
        description="Convert CSV publication data to Crossref XML files",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument('csv_file', help='Input CSV file path')
    parser.add_argument('-o', '--output', help='Output directory (default: temp directory)')
    parser.add_argument('--depositor-name', default='Philosophie.ch', help='Depositor organization name')
    parser.add_argument('--depositor-email', default='philipp.blum@philosophie.ch', help='Depositor email address')

    args = parser.parse_args()

    # Create converter
    converter = CSVToXMLConverter(depositor_name=args.depositor_name, depositor_email=args.depositor_email)

    print("🔄 Processing CSV file...")
    print(f"   Input: {args.csv_file}")

    # Process CSV
    results = converter.process_csv(args.csv_file, args.output)

    # Display results
    print(f"\n📊 Processing Results:")
    print(f"   Total rows: {results['total_rows']}")
    print(f"   Successfully processed: {results['processed']}")
    print(f"   Errors: {len(results['errors'])}")
    print(f"   Output directory: {results['output_directory']}")
    print(f"   Batch ID: {results['batch_id']}")

    if results['xml_files']:
        print(f"\n📁 Generated XML files:")
        for xml_file in results['xml_files'][:5]:  # Show first 5
            print(f"   - {Path(xml_file).name}")
        if len(results['xml_files']) > 5:
            print(f"   ... and {len(results['xml_files']) - 5} more files")

    if results['errors']:
        print(f"\n❌ Errors encountered:")
        for error in results['errors'][:10]:  # Show first 10 errors
            print(f"   - {error}")
        if len(results['errors']) > 10:
            print(f"   ... and {len(results['errors']) - 10} more errors")

    if results['success']:
        print(f"\n✅ Processing completed successfully!")
        print(f"XML files are ready for Crossref submission.")
    else:
        print(f"\n❌ Processing completed with errors.")
        return 1

    return 0


if __name__ == "__main__":
    exit(main())
