"""
DOI Update Script

This script updates existing DOIs with new URLs or metadata using Crossref's
resource-only deposit or full metadata update methods.

WARNING: for articles it deletes data at Crossref (see DATA_LOSS_WARNING below).
The safe way is in the README of this folder, section "Correcting an existing DOI".

Key Features:
- Resource-only deposits for secondary URLs and metadata
- Full metadata updates for primary URL changes
- CSV batch processing
- Sandbox and production support
- Dry-run capability

Usage:
    python update_dois.py updates.csv [options]
    
    # For domain migration using your clean CSV metadata:
    python update_dois.py updates.csv --use-csv-metadata
    
    # To preserve existing Crossref metadata (original behavior):
    python update_dois.py updates.csv

CSV Format for Updates:
======================

Required Headers:
- doi: The existing DOI to update (e.g., "10.48106/example.2025.001")
- link: New primary URL (requires full update)

Optional Headers:
- update_type: "resource-only" or "full" (auto-detected if not specified)
- secondary_urls: JSON array of additional URLs
- update_reason: Reason for the update (for logging)

Examples:
=========

# Update primary URL (requires full metadata update)
doi,link,update_reason
10.48106/example.2025.001,https://newdomain.com/article1,Domain migration

# Add secondary URLs (resource-only deposit)
doi,secondary_urls,update_type
10.48106/example.2025.001,"[{\"url\": \"https://mirror.com/article1\", \"type\": \"mirror\"}]",resource-only

Limitations:
============
- Primary URL changes require full metadata redeposit
- Resource-only deposits can only add secondary URLs, not change primary URL
- All updates require existing DOI metadata to be available
"""

from pathlib import Path
import csv
import json
import tempfile
import time
from typing import Dict, Any, List, Optional, Union, Generator, Tuple
from datetime import datetime
import os
import sys
import argparse
import requests
from dotenv import load_dotenv

# Import our existing modules
from src.crossref_doi_api.api_test import list_existing_dois
from src.crossref_doi_api.batch_doi_registration import deposit_xml_content

JSONValue = Union[str, int, float, bool, None, Dict[str, Any], List[Any]]
JSONObject = Dict[str, JSONValue]

DATA_LOSS_WARNING = """
⚠️  WARNING: this script DELETES data from the Crossref records of articles.
   A submission replaces the whole record, and this script does not send everything:
   - always lost: all authors except the first, the licence, the references
   - also lost without --use-csv-metadata: volume, issue, pages
   Journal issues are not affected.
   Safe way: README of src/crossref_doi_api, section "Correcting an existing DOI".
"""


def confirm_data_loss() -> bool:
    """Show the warning and ask whether to continue. Anything but y or yes means no."""
    print(DATA_LOSS_WARNING)
    try:
        return input("Continue anyway? [y/N]: ").strip().lower() in ('y', 'yes')
    except EOFError:
        return False


class DOIUpdater:
    """Handle DOI updates using Crossref resource-only or full deposits."""

    def __init__(
        self,
        username: str,
        password: str,
        sandbox_username: Optional[str] = None,
        sandbox_password: Optional[str] = None,
        depositor_name: str = "Philosophie.ch",
        depositor_email: str = "philipp.blum@philosophie.ch",
    ):
        """
        Initialize DOI updater.

        Parameters
        ----------
        username : str
            Crossref production username
        password : str
            Crossref production password
        sandbox_username : str, optional
            Crossref sandbox username (if different)
        sandbox_password : str, optional
            Crossref sandbox password (if different)
        depositor_name : str
            Organization name for XML metadata
        depositor_email : str
            Contact email for XML metadata
        """
        self.username = username
        self.password = password
        self.sandbox_username = sandbox_username or username
        self.sandbox_password = sandbox_password or password
        self.depositor_name = depositor_name
        self.depositor_email = depositor_email
        self._timestamp: Optional[str] = None
        self._timestamp_full: Optional[str] = None

    def _get_timestamp(self) -> str:
        """
        Get or create a shared timestamp for XML submissions.
        Based on working examples like 2019052904172700992 (19 digits).
        Format: YYYYMMDDHHMMSSmmmmm where mmmmm is 5-digit millisecond-based value
        Total: 19 digits
        """
        if self._timestamp is None:
            now = datetime.now()
            # Format: YYYYMMDDHHMMSSmmmmm (19 digits)
            # Convert microseconds to 5-digit subsecond value
            base = now.strftime('%Y%m%d%H%M%S')
            # Take first 5 digits of microsecond value (drops last digit)
            subsecond = f"{now.microsecond // 10:05d}"
            self._timestamp = base + subsecond

            # For batch ID, use same timestamp
            self._timestamp_full = self._timestamp
        return self._timestamp

    def _get_timestamp_full(self) -> str:
        """
        Get or create a shared timestamp for batch IDs.
        Format: YYYYMMDDHHMMSSmmmmm (19 digits) - same as XML timestamp
        """
        if self._timestamp_full is None:
            now = datetime.now()
            # Use same format for both
            base = now.strftime('%Y%m%d%H%M%S')
            subsecond = f"{now.microsecond // 10:05d}"
            self._timestamp = base + subsecond
            self._timestamp_full = self._timestamp
        return self._timestamp_full

    def get_existing_doi_metadata(self, doi: str) -> Optional[Dict[str, Any]]:
        """
        Fetch existing DOI metadata from Crossref API.

        Parameters
        ----------
        doi : str
            DOI to fetch metadata for

        Returns
        -------
        Optional[Dict[str, Any]]
            DOI metadata if found, None otherwise
        """
        try:
            response = requests.get(
                f"https://api.crossref.org/works/{doi}", headers={"Accept": "application/json"}, timeout=10
            )

            if response.status_code == 200:
                data = response.json()
                message = data.get("message", {})
                return message if isinstance(message, dict) else None
            else:
                print(f"   ⚠️  Could not fetch metadata for {doi}: HTTP {response.status_code}")
                return None

        except requests.RequestException as e:
            print(f"   ❌ Error fetching metadata for {doi}: {e}")
            return None

    def generate_resource_only_xml(self, doi: str, secondary_urls: List[Dict[str, str]], batch_id: str) -> str:
        """
        Generate resource-only deposit XML for secondary URLs.

        Parameters
        ----------
        doi : str
            DOI to update
        secondary_urls : List[Dict[str, str]]
            List of secondary URLs with type information
        batch_id : str
            Unique batch identifier

        Returns
        -------
        str
            Generated resource-only XML
        """
        timestamp = self._get_timestamp()

        xml_lines = [
            '<?xml version="1.0" encoding="UTF-8"?>',
            '<doi_batch version="5.4.0" xmlns="http://www.crossref.org/doi_resources_schema/5.4.0"',
            '           xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"',
            '           xsi:schemaLocation="http://www.crossref.org/doi_resources_schema/5.4.0',
            '           http://www.crossref.org/schema/deposit/doi_resources5.4.0.xsd">',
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
            '    <doi_citations>',
            f'      <doi>{doi}</doi>',
            '      <resource>',
        ]

        # Add secondary URLs
        for url_info in secondary_urls:
            url = url_info.get('url', '')
            url_type = url_info.get('type', 'secondary')
            xml_lines.extend(
                [
                    f'        <resource mime_type="text/html">',
                    f'          <resource_url>{self._escape_xml(url)}</resource_url>',
                    f'        </resource>',
                ]
            )

        xml_lines.extend(['      </resource>', '    </doi_citations>', '  </body>', '</doi_batch>'])

        return '\n'.join(xml_lines)

    def generate_full_update_xml(self, doi: str, new_url: str, existing_metadata: Dict[str, Any], batch_id: str) -> str:
        """
        Generate full metadata update XML with new primary URL.

        Parameters
        ----------
        doi : str
            DOI to update
        new_url : str
            New primary resource URL
        existing_metadata : Dict[str, Any]
            Existing DOI metadata from Crossref API
        batch_id : str
            Unique batch identifier

        Returns
        -------
        str
            Generated full update XML
        """
        timestamp = self._get_timestamp()

        # Extract existing metadata - use actual values only, no fake defaults
        title = existing_metadata.get('title', [''])[0] if existing_metadata.get('title') else ''
        authors = existing_metadata.get('author', [])
        pub_date = existing_metadata.get('published-print', existing_metadata.get('published-online', {}))
        year = ''
        if pub_date and pub_date.get('date-parts') and len(pub_date['date-parts']) > 0:
            year = str(pub_date['date-parts'][0][0])

        # Extract journal metadata
        container_title = existing_metadata.get('container-title', [''])
        journal_title = container_title[0] if container_title else ''
        issn_info = existing_metadata.get('ISSN', [])
        journal_issn = issn_info[0] if issn_info else ''

        # Build basic XML structure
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
            '      <journal_metadata language="en">',
            f'        <full_title>{self._escape_xml(journal_title) if journal_title else "Journal"}</full_title>',
            (
                f'        <issn media_type="electronic">{journal_issn}</issn>'
                if journal_issn
                else '        <issn media_type="electronic"></issn>'
            ),
            '      </journal_metadata>',
            '',
            '      <journal_article publication_type="full_text">',
            '        <titles>',
            f'          <title>{self._escape_xml(title)}</title>',
            '        </titles>',
            '        <contributors>',
        ]

        # Add authors if available - only use actual data
        if authors:
            primary_author = authors[0]
            given_name = primary_author.get('given', '')
            family_name = primary_author.get('family', '')
            if given_name or family_name:  # Only add if we have real names
                xml_lines.extend(
                    [
                        '          <person_name sequence="first" contributor_role="author">',
                        f'            <given_name>{self._escape_xml(given_name)}</given_name>',
                        f'            <surname>{self._escape_xml(family_name)}</surname>',
                        '          </person_name>',
                    ]
                )

        xml_lines.extend(['        </contributors>'])

        # Only add publication date if we have actual year data
        if year:
            xml_lines.extend(
                [
                    '        <publication_date media_type="online">',
                    f'          <year>{year}</year>',
                    '        </publication_date>',
                ]
            )

        xml_lines.extend(
            [
                '        <doi_data>',
                f'          <doi>{doi}</doi>',
                f'          <resource>{self._escape_xml(new_url)}</resource>',
                '        </doi_data>',
                '      </journal_article>',
                '    </journal>',
                '  </body>',
                '</doi_batch>',
            ]
        )

        return '\n'.join(xml_lines)

    def validate_batch_rows(self, rows: List[Dict[str, str]]) -> List[str]:
        """
        Validate all rows in a batch and return a list of validation errors.
        Returns empty list if all rows are valid.

        Differentiates between article and journal_issue content types:
        - Articles: Require title, authors, year, link
        - Journal issues: Require year, link (no title/authors required)
        """
        errors = []

        for i, row in enumerate(rows, 1):
            doi = row.get('doi', '').strip()
            content_type = row.get('content_type', '').strip()

            # Validate DOI
            if not doi:
                errors.append(f"Row {i}: Missing DOI")

            # Validate year (required for all types)
            year = row.get('_year', '').strip()
            if not year:
                errors.append(f"Row {i} (DOI: {doi or 'unknown'}): Missing year (_year)")

            # Validate URL (required for all types)
            link = row.get('link', '').strip()
            if not link:
                errors.append(f"Row {i} (DOI: {doi or 'unknown'}): Missing resource URL (link)")

            # Content-type specific validation
            if content_type == 'journal_issue':
                # Journal issues don't require title or authors
                pass
            else:
                # Articles require title and authors
                title = row.get('title', '').strip()
                author_given = row.get('author_given_name', '').strip()
                author_surname = row.get('author_surname', '').strip()

                if not title:
                    errors.append(f"Row {i} (DOI: {doi or 'unknown'}): Missing title")

                if not author_given and not author_surname:
                    errors.append(
                        f"Row {i} (DOI: {doi or 'unknown'}): Missing author information. "
                        f"Articles must have author_given_name and/or author_surname. "
                        f"Check that 'assigned_authors' field is set in the CSV and authors exist in the authors CSV."
                    )

        return errors

    def generate_batch_update_xml(self, rows: List[Dict[str, str]], batch_id: str) -> str:
        """
        Generate batch XML for multiple DOI updates in a single submission.

        Groups articles by journal and creates a single doi_batch containing all updates.
        Note: Journal issue DOIs (content_type="journal_issue") are processed separately
        and cannot be batched with articles.

        Parameters
        ----------
        rows : List[Dict[str, str]]
            List of CSV row data for all articles/issues to update
        batch_id : str
            Unique batch identifier

        Returns
        -------
        str
            Complete batch XML with all articles
        """
        from collections import defaultdict

        timestamp = self._get_timestamp()

        # Separate journal issues from articles
        article_rows = []
        issue_rows = []

        for row in rows:
            content_type = row.get('content_type', '').strip()
            if content_type == 'journal_issue':
                issue_rows.append(row)
            else:
                article_rows.append(row)

        # Check for mixed batches - not supported
        if article_rows and issue_rows:
            raise ValueError(
                f"Mixed batch detected: {len(article_rows)} articles and {len(issue_rows)} journal issues. "
                f"Please submit articles and journal issues in separate CSV files. "
                f"Articles cannot be mixed with journal issues in a single batch submission."
            )

        # All journal issues - generate issue batch XML
        if issue_rows and not article_rows:
            return self._generate_batch_journal_issues_xml(issue_rows, batch_id, timestamp)

        # All articles - continue with article batch generation below

        # Group articles by journal + volume + issue combination
        # Key: (journal_title, volume, issue, year, issn, issn_media_type, pub_date_media_type, language)
        journal_issues: Dict[Tuple[str, str, str, str, str, str, str, str], List[Dict[str, str]]] = defaultdict(list)

        for row in article_rows:
            journal_title = row.get('journal_title', 'Philosophie.ch Publications').strip()
            volume = row.get('volume', '').strip()
            issue = row.get('issue', '').strip()
            year = row.get('_year', '').strip()
            journal_issn = row.get('journal_issn', '').strip()
            issn_media_type = row.get('issn_media_type', 'electronic').strip()
            publication_date_media_type = row.get('publication_date_media_type', 'online').strip()
            language = row.get('language', 'en').strip()

            # Group by journal + issue metadata
            key = (
                journal_title,
                volume,
                issue,
                year,
                journal_issn,
                issn_media_type,
                publication_date_media_type,
                language,
            )
            journal_issues[key].append(row)

        # Build XML header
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
        ]

        # Add each journal issue with its articles
        for (
            journal_title,
            volume,
            issue,
            year,
            journal_issn,
            issn_media_type,
            publication_date_media_type,
            language,
        ), issue_rows in journal_issues.items():

            xml_lines.extend(
                [
                    '    <journal>',
                    f'      <journal_metadata language="{language}">',
                    f'        <full_title>{self._escape_xml(journal_title)}</full_title>',
                ]
            )

            if journal_issn:
                xml_lines.append(f'        <issn media_type="{issn_media_type}">{journal_issn}</issn>')

            xml_lines.extend(
                [
                    '      </journal_metadata>',
                    '',
                    '      <journal_issue>',
                    f'        <publication_date media_type="{publication_date_media_type}">',
                    f'          <year>{year}</year>' if year else '          <year></year>',
                    '        </publication_date>',
                ]
            )

            # Add volume and issue if available
            if volume:
                xml_lines.extend(
                    [
                        '        <journal_volume>',
                        f'          <volume>{volume}</volume>',
                        '        </journal_volume>',
                    ]
                )

            if issue:
                xml_lines.append(f'        <issue>{issue}</issue>')

            xml_lines.append('      </journal_issue>')
            xml_lines.append('')

            # Add all articles for this journal issue
            for row in issue_rows:
                article_xml = self.generate_journal_article_xml(row)
                xml_lines.extend(article_xml)
                xml_lines.append('')

            xml_lines.append('    </journal>')

        xml_lines.extend(['  </body>', '</doi_batch>'])

        return '\n'.join(xml_lines)

    def generate_journal_article_xml(self, row_data: Dict[str, str]) -> List[str]:
        """
        Generate XML lines for a single journal article (without the doi_batch wrapper).

        This is used for batch processing where multiple articles are in one XML.

        Parameters
        ----------
        row_data : Dict[str, str]
            CSV row data with metadata

        Returns
        -------
        List[str]
            XML lines for the journal_article element
        """
        doi = row_data.get('doi', '').strip()
        title = row_data.get('title', '').strip()
        new_url = row_data.get('link', '').strip()
        external_link = row_data.get('external_link', '').strip()
        year = row_data.get('_year', '').strip()

        # Author information
        author_given = row_data.get('author_given_name', '').strip()
        author_surname = row_data.get('author_surname', '').strip()

        # Volume, issue, pages
        volume = row_data.get('volume', '').strip()
        issue = row_data.get('issue', '').strip()
        first_page = row_data.get('first_page', '').strip()
        last_page = row_data.get('last_page', '').strip()
        publication_date_media_type = row_data.get('publication_date_media_type', 'online').strip()

        xml_lines = [
            '      <journal_article publication_type="full_text">',
            '        <titles>',
            f'          <title>{self._escape_xml(title)}</title>',
            # Omitting <subtitle> - Crossref will null out old publisher subtitles
            '        </titles>',
            '        <contributors>',
        ]

        # Add authors (validation already done before this method is called)
        if author_given or author_surname:
            xml_lines.extend(
                [
                    '          <person_name sequence="first" contributor_role="author">',
                    f'            <given_name>{self._escape_xml(author_given)}</given_name>',
                    f'            <surname>{self._escape_xml(author_surname)}</surname>',
                    '          </person_name>',
                ]
            )

        xml_lines.extend(
            [
                '        </contributors>',
                f'        <publication_date media_type="{publication_date_media_type}">',
                f'          <year>{year}</year>' if year else '          <year></year>',
                '        </publication_date>',
            ]
        )

        # Add pages if available
        if first_page or last_page:
            xml_lines.append('        <pages>')
            if first_page:
                xml_lines.append(f'          <first_page>{first_page}</first_page>')
            if last_page:
                xml_lines.append(f'          <last_page>{last_page}</last_page>')
            xml_lines.append('        </pages>')

        # DOI data with primary URL
        xml_lines.extend(
            [
                '        <doi_data>',
                f'          <doi>{doi}</doi>',
                f'          <resource>{self._escape_xml(new_url)}</resource>',
            ]
        )

        # Add secondary URL if provided
        if external_link:
            xml_lines.extend(
                [
                    '          <collection property="crawler-based">',
                    '            <item crawler="iParadigms">',
                    f'              <resource>{self._escape_xml(external_link)}</resource>',
                    '            </item>',
                    '          </collection>',
                ]
            )

        xml_lines.extend(['        </doi_data>', '      </journal_article>'])

        return xml_lines

    def generate_csv_metadata_update_xml(self, row_data: Dict[str, str], batch_id: str) -> str:
        """
        Generate full metadata update XML using CSV data as source.

        This method is designed for domain migration and metadata correction
        where you want to use your clean CSV data rather than fetching
        potentially low-quality existing metadata from Crossref API.

        Parameters
        ----------
        row_data : Dict[str, str]
            CSV row data with clean metadata
        batch_id : str
            Unique batch identifier

        Returns
        -------
        str
            Generated full update XML using CSV metadata
        """
        timestamp = self._get_timestamp()
        doi = row_data.get('doi', '').strip()

        # Extract metadata from CSV - using clean data as source of truth
        title = row_data.get('title', '').strip()
        new_url = row_data.get('link', '').strip()
        external_link = row_data.get('external_link', '').strip()  # For secondary URLs
        year = row_data.get('_year', '').strip()

        # Author information
        author_given = row_data.get('author_given_name', '').strip()
        author_surname = row_data.get('author_surname', '').strip()

        # Journal information
        journal_title = row_data.get('journal_title', 'Philosophie.ch Publications').strip()
        journal_issn = row_data.get('journal_issn', '').strip()
        issn_media_type = row_data.get('issn_media_type', 'electronic').strip()
        publication_date_media_type = row_data.get('publication_date_media_type', 'online').strip()
        volume = row_data.get('volume', '').strip()
        issue = row_data.get('issue', '').strip()
        first_page = row_data.get('first_page', '').strip()
        last_page = row_data.get('last_page', '').strip()
        language = row_data.get('language', 'en').strip()

        # Build XML structure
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
            f'      <journal_metadata language="{language}">',
            f'        <full_title>{self._escape_xml(journal_title)}</full_title>',
        ]

        # Add ISSN if available
        if journal_issn:
            xml_lines.append(f'        <issn media_type="{issn_media_type}">{journal_issn}</issn>')

        xml_lines.extend(
            [
                '      </journal_metadata>',
                '',
                '      <journal_issue>',
                f'        <publication_date media_type="{publication_date_media_type}">',
                f'          <year>{year}</year>' if year else '          <year></year>',
                '        </publication_date>',
            ]
        )

        # Add volume and issue if available
        if volume:
            xml_lines.extend(
                [
                    '        <journal_volume>',
                    f'          <volume>{volume}</volume>',
                    '        </journal_volume>',
                ]
            )

        if issue:
            xml_lines.append(f'        <issue>{issue}</issue>')

        xml_lines.extend(
            [
                '      </journal_issue>',
                '',
                '      <journal_article publication_type="full_text">',
                '        <titles>',
                f'          <title>{self._escape_xml(title)}</title>',
                # Omitting <subtitle> - Crossref will null out old publisher subtitles
                '        </titles>',
                '        <contributors>',
            ]
        )

        # Add authors if available
        if author_given or author_surname:
            xml_lines.extend(
                [
                    '          <person_name sequence="first" contributor_role="author">',
                    f'            <given_name>{self._escape_xml(author_given)}</given_name>',
                    f'            <surname>{self._escape_xml(author_surname)}</surname>',
                    '          </person_name>',
                ]
            )

        xml_lines.extend(
            [
                '        </contributors>',
                f'        <publication_date media_type="{publication_date_media_type}">',
                f'          <year>{year}</year>' if year else '          <year></year>',
                '        </publication_date>',
            ]
        )

        # Add pages if available
        if first_page or last_page:
            xml_lines.append('        <pages>')
            if first_page:
                xml_lines.append(f'          <first_page>{first_page}</first_page>')
            if last_page:
                xml_lines.append(f'          <last_page>{last_page}</last_page>')
            xml_lines.append('        </pages>')

        # DOI data with primary URL
        xml_lines.extend(
            [
                '        <doi_data>',
                f'          <doi>{doi}</doi>',
                f'          <resource>{self._escape_xml(new_url)}</resource>',
            ]
        )

        # Add secondary URL (e.g., original JSTOR link) if provided
        if external_link:
            xml_lines.extend(
                [
                    '          <collection property="crawler-based">',
                    '            <item crawler="iParadigms">',
                    f'              <resource>{self._escape_xml(external_link)}</resource>',
                    '            </item>',
                    '          </collection>',
                ]
            )

        xml_lines.extend(
            ['        </doi_data>', '      </journal_article>', '    </journal>', '  </body>', '</doi_batch>']
        )

        return '\n'.join(xml_lines)

    def _generate_batch_journal_issues_xml(
        self, issue_rows: List[Dict[str, str]], batch_id: str, timestamp: str
    ) -> str:
        """
        Generate batch XML for multiple journal issue DOIs.

        Each journal issue gets its own <journal> block to comply with Crossref schema.
        The schema allows only ONE <journal_issue> per <journal> element.

        Parameters
        ----------
        issue_rows : List[Dict[str, str]]
            List of journal issue rows
        batch_id : str
            Unique batch identifier
        timestamp : str
            Timestamp for the batch

        Returns
        -------
        str
            Complete batch XML with all journal issues
        """
        # Build XML header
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
        ]

        # Each issue gets its own <journal> block (Crossref schema requirement)
        # Schema allows only ONE <journal_issue> per <journal> element
        for row in issue_rows:
            journal_title = row.get('journal_title', 'Philosophie.ch Publications').strip()
            journal_issn = row.get('journal_issn', '').strip()
            issn_media_type = row.get('issn_media_type', 'electronic').strip()
            language = row.get('language', 'en').strip()
            year = row.get('_year', '').strip()
            publication_date_media_type = row.get('publication_date_media_type', 'online').strip()
            volume = row.get('volume', '').strip()
            issue = row.get('issue', '').strip()
            issue_title = row.get('issue_title', '').strip()
            doi = row.get('doi', '').strip()
            new_url = row.get('link', '').strip()

            # Start journal block
            xml_lines.extend(
                [
                    '    <journal>',
                    f'      <journal_metadata language="{language}">',
                    f'        <full_title>{self._escape_xml(journal_title)}</full_title>',
                ]
            )

            if journal_issn:
                xml_lines.append(f'        <issn media_type="{issn_media_type}">{journal_issn}</issn>')

            xml_lines.extend(['      </journal_metadata>', '', '      <journal_issue>'])

            # Add special issue title if present
            if issue_title:
                xml_lines.extend(
                    [
                        '        <titles>',
                        f'          <title>{self._escape_xml(issue_title)}</title>',
                        '        </titles>',
                    ]
                )

            xml_lines.extend(
                [
                    f'        <publication_date media_type="{publication_date_media_type}">',
                    f'          <year>{year}</year>' if year else '          <year></year>',
                    '        </publication_date>',
                ]
            )

            # Add volume and issue if available
            if volume:
                xml_lines.extend(
                    [
                        '        <journal_volume>',
                        f'          <volume>{volume}</volume>',
                        '        </journal_volume>',
                    ]
                )

            if issue:
                xml_lines.append(f'        <issue>{issue}</issue>')

            # DOI data for the issue
            xml_lines.extend(
                [
                    '        <doi_data>',
                    f'          <doi>{doi}</doi>',
                    f'          <resource>{self._escape_xml(new_url)}</resource>',
                    '        </doi_data>',
                    '      </journal_issue>',
                    '    </journal>',
                    '',
                ]
            )

        xml_lines.extend(['  </body>', '</doi_batch>'])

        return '\n'.join(xml_lines)

    def generate_journal_issue_xml(self, row_data: Dict[str, str], batch_id: str) -> str:
        """
        Generate XML for journal issue DOI (not an article).

        Parameters
        ----------
        row_data : Dict[str, str]
            CSV row data with journal issue metadata
        batch_id : str
            Unique batch identifier

        Returns
        -------
        str
            Generated XML for journal issue
        """
        timestamp = self._get_timestamp()
        doi = row_data.get('doi', '').strip()
        new_url = row_data.get('link', '').strip()
        year = row_data.get('_year', '').strip()

        # Journal information
        journal_title = row_data.get('journal_title', 'Philosophie.ch Publications').strip()
        journal_issn = row_data.get('journal_issn', '').strip()
        issn_media_type = row_data.get('issn_media_type', 'electronic').strip()
        publication_date_media_type = row_data.get('publication_date_media_type', 'online').strip()
        volume = row_data.get('volume', '').strip()
        issue = row_data.get('issue', '').strip()
        language = row_data.get('language', 'en').strip()

        # Optional special issue title
        issue_title = row_data.get('issue_title', '').strip()

        # Build XML structure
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
            f'      <journal_metadata language="{language}">',
            f'        <full_title>{self._escape_xml(journal_title)}</full_title>',
        ]

        # Add ISSN if available
        if journal_issn:
            xml_lines.append(f'        <issn media_type="{issn_media_type}">{journal_issn}</issn>')

        xml_lines.extend(
            [
                '      </journal_metadata>',
                '',
                '      <journal_issue>',
            ]
        )

        # Add special issue title if present
        if issue_title:
            xml_lines.extend(
                [
                    '        <titles>',
                    f'          <title>{self._escape_xml(issue_title)}</title>',
                    '        </titles>',
                ]
            )

        xml_lines.extend(
            [
                f'        <publication_date media_type="{publication_date_media_type}">',
                f'          <year>{year}</year>' if year else '          <year></year>',
                '        </publication_date>',
            ]
        )

        # Add volume and issue if available
        if volume:
            xml_lines.extend(
                [
                    '        <journal_volume>',
                    f'          <volume>{volume}</volume>',
                    '        </journal_volume>',
                ]
            )

        if issue:
            xml_lines.append(f'        <issue>{issue}</issue>')

        # DOI data for the issue itself
        xml_lines.extend(
            [
                '        <doi_data>',
                f'          <doi>{doi}</doi>',
                f'          <resource>{self._escape_xml(new_url)}</resource>',
                '        </doi_data>',
                '      </journal_issue>',
                '    </journal>',
                '  </body>',
                '</doi_batch>',
            ]
        )

        return '\n'.join(xml_lines)

    def _escape_xml(self, text: str) -> str:
        """Escape XML special characters."""
        return (
            str(text)
            .replace('&', '&amp;')
            .replace('<', '&lt;')
            .replace('>', '&gt;')
            .replace('"', '&quot;')
            .replace("'", '&apos;')
        )

    def deposit_update(
        self, username: str, password: str, xml_content: str, doi: str, update_type: str, use_sandbox: bool = True
    ) -> bool:
        """
        Submit update XML to Crossref.

        Parameters
        ----------
        username : str
            Crossref username
        password : str
            Crossref password
        xml_content : str
            XML content to submit
        doi : str
            DOI being updated
        update_type : str
            Type of update ("resource-only" or "full")
        use_sandbox : bool
            Use sandbox environment

        Returns
        -------
        bool
            True if update successful
        """
        if use_sandbox:
            url = "https://test.crossref.org/servlet/deposit"
            print("📝 Using SANDBOX environment")
        else:
            url = "https://doi.crossref.org/servlet/deposit"
            print("⚠️  Using PRODUCTION environment")

        try:
            xml_bytes = xml_content.encode('utf-8')
            files = {"fname": (f"{doi.replace('/', '_')}_update.xml", xml_bytes, "application/xml")}

            # Use different operation type for resource-only deposits
            operation = "doDOICitUpload" if update_type == "resource-only" else "doMDUpload"

            data = {
                "operation": operation,
                "login_id": username,
                "login_passwd": password,
            }

            print(f"   Submitting {update_type} update for DOI: {doi}")
            print(f"   Operation: {operation}")

            response = requests.post(url, data=data, files=files, timeout=30)

            print(f"   Response status: {response.status_code}")

            if response.status_code == 200:
                print("✅ Update submitted successfully!")
                print("Server response:")
                print(response.text[:500])
                return True
            else:
                print(f"   ❌ Update failed: HTTP {response.status_code}")
                print(f"   Response: {response.text[:500]}")
                return False

        except requests.RequestException as e:
            print(f"❌ Error submitting update: {e}")
            return False

    def process_updates(
        self,
        csv_file: Union[str, Path],
        use_sandbox: bool = True,
        dry_run: bool = False,
        delay_between_updates: float = 2.0,
        use_csv_metadata: bool = False,
        use_batch: bool = True,
    ) -> Dict[str, Any]:
        """
        Process DOI updates from CSV file.

        Parameters
        ----------
        csv_file : Union[str, Path]
            Path to CSV file with update instructions
        use_sandbox : bool, default True
            Whether to use sandbox environment
        dry_run : bool, default False
            Generate XML files without submitting to Crossref
        delay_between_updates : float, default 2.0
            Delay between updates in seconds (only used if use_batch=False)
        use_csv_metadata : bool, default False
            Use CSV data as metadata source instead of fetching from Crossref API.
            Useful for domain migration and metadata correction.
        use_batch : bool, default True
            Submit all DOIs in a single batch XML (recommended).
            If False, submits each DOI individually (legacy behavior).

        Returns
        -------
        Dict[str, Any]
            Results of update processing
        """
        csv_path = Path(csv_file)
        if not csv_path.exists():
            return {'success': False, 'error': f"CSV file not found: {csv_file}", 'results': []}

        if dry_run:
            print("🔍 Starting DOI UPDATE DRY RUN...")
        else:
            print("🔄 Starting DOI updates...")
            print(f"   Environment: {'SANDBOX' if use_sandbox else 'PRODUCTION'}")
            if use_batch:
                print(f"   Mode: BATCH (all DOIs in one submission)")

        # Use appropriate credentials
        submit_username = self.sandbox_username if use_sandbox else self.username
        submit_password = self.sandbox_password if use_sandbox else self.password

        # Generate batch_id with microseconds for uniqueness
        timestamp_full = self._get_timestamp_full()
        batch_id = f"philosophie-update-{timestamp_full[:8]}-{timestamp_full[8:]}"

        results = []
        successful = 0
        failed = 0

        try:
            with open(csv_path, 'r', encoding='utf-8') as f:
                reader = csv.DictReader(f)

                required_fields = {'doi'}
                if not required_fields.issubset(set(reader.fieldnames or [])):
                    return {'success': False, 'error': "Missing required CSV header: 'doi'", 'results': []}

                # NEW: Batch mode - collect all rows and submit in one XML
                if use_batch and use_csv_metadata:
                    print("\n📦 Collecting DOIs for batch submission...")
                    batch_rows = []
                    for i, row in enumerate(reader, 1):
                        doi = row.get('doi', '').strip()
                        if not doi:
                            print(f"   [{i}] Skipping row: missing DOI")
                            continue
                        batch_rows.append(row)

                    total = len(batch_rows)
                    print(f"   Collected {total} DOIs")

                    if total == 0:
                        return {'success': False, 'error': 'No valid DOIs to process', 'results': []}

                    # Validate all rows before attempting to generate XML
                    print(f"\n🔍 Validating batch entries...")
                    validation_errors = self.validate_batch_rows(batch_rows)

                    if validation_errors:
                        print(f"\n❌ Validation failed! Found {len(validation_errors)} error(s):\n")
                        for error in validation_errors:
                            print(f"   • {error}")

                        return {
                            'success': False,
                            'error': f'Batch validation failed with {len(validation_errors)} error(s)',
                            'validation_errors': validation_errors,
                            'total_updates': 0,
                            'successful_updates': 0,
                            'failed_updates': total,
                            'results': [],
                        }

                    print(f"✅ All {total} entries validated successfully")

                    # Generate batch XML
                    print(f"\n📝 Generating batch XML...")
                    xml_content = self.generate_batch_update_xml(batch_rows, batch_id)

                    if dry_run:
                        xml_filename = f"batch_update_{batch_id}.xml"
                        with open(xml_filename, 'w', encoding='utf-8') as xml_file:
                            xml_file.write(xml_content)
                        print(f"✅ Batch XML saved: {xml_filename}")
                        return {
                            'success': True,
                            'total_updates': total,
                            'successful_updates': total,
                            'failed_updates': 0,
                            'results': [
                                {'doi': row['doi'], 'success': True, 'xml_file': xml_filename} for row in batch_rows
                            ],
                            'batch_id': batch_id,
                        }
                    else:
                        # Submit batch
                        print(f"\n🚀 Submitting batch of {total} DOIs...")
                        print(f"   Batch ID: {batch_id}")
                        if use_sandbox:
                            url = "https://test.crossref.org/servlet/deposit"
                        else:
                            url = "https://doi.crossref.org/servlet/deposit"

                        try:
                            xml_bytes = xml_content.encode('utf-8')
                            files = {"fname": (f"batch_{batch_id}.xml", xml_bytes, "application/xml")}
                            data = {
                                "operation": "doMDUpload",
                                "login_id": submit_username,
                                "login_passwd": submit_password,
                            }

                            response = requests.post(url, data=data, files=files, timeout=60)

                            if response.status_code == 200:
                                print("✅ Batch submitted successfully!")
                                print(f"Server response:\n{response.text[:500]}")
                                return {
                                    'success': True,
                                    'total_updates': total,
                                    'successful_updates': total,
                                    'failed_updates': 0,
                                    'results': [{'doi': row['doi'], 'success': True} for row in batch_rows],
                                    'batch_id': batch_id,
                                }
                            else:
                                print(f"❌ Batch submission failed: HTTP {response.status_code}")
                                print(f"Response: {response.text[:500]}")
                                return {
                                    'success': False,
                                    'error': f'HTTP {response.status_code}',
                                    'total_updates': total,
                                    'successful_updates': 0,
                                    'failed_updates': total,
                                    'results': [{'doi': row['doi'], 'success': False} for row in batch_rows],
                                    'batch_id': batch_id,
                                }
                        except Exception as e:
                            print(f"❌ Error submitting batch: {e}")
                            return {
                                'success': False,
                                'error': str(e),
                                'total_updates': total,
                                'successful_updates': 0,
                                'failed_updates': total,
                                'results': [{'doi': row['doi'], 'success': False} for row in batch_rows],
                                'batch_id': batch_id,
                            }

                # LEGACY: Individual submission mode
                for i, row in enumerate(reader, 1):
                    doi = row.get('doi', '').strip()
                    new_url = row.get('link', '').strip()
                    secondary_urls_str = row.get('secondary_urls', '').strip()
                    update_type = row.get('update_type', '').strip()
                    update_reason = row.get('update_reason', 'URL update').strip()

                    if not doi:
                        print(f"   [{i}] Skipping row: missing DOI")
                        continue

                    print(f"\n   [{i}] Processing DOI: {doi}")
                    print(f"      Reason: {update_reason}")

                    # Determine update type
                    if not update_type:
                        if new_url:
                            update_type = "full"
                        elif secondary_urls_str:
                            update_type = "resource-only"
                        else:
                            print(f"      ❌ No update data provided")
                            failed += 1
                            results.append({'doi': doi, 'success': False, 'error': 'No update data provided'})
                            continue

                    print(f"      Update type: {update_type}")

                    try:
                        if update_type == "resource-only":
                            # Parse secondary URLs
                            secondary_urls = []
                            if secondary_urls_str:
                                try:
                                    secondary_urls = json.loads(secondary_urls_str)
                                except json.JSONDecodeError:
                                    print(f"      ❌ Invalid JSON in secondary_urls")
                                    failed += 1
                                    results.append(
                                        {'doi': doi, 'success': False, 'error': 'Invalid JSON in secondary_urls'}
                                    )
                                    continue

                            xml_content = self.generate_resource_only_xml(doi, secondary_urls, batch_id)

                        elif update_type == "full":
                            if not new_url:
                                print(f"      ❌ Full update requires 'link' column")
                                failed += 1
                                results.append(
                                    {'doi': doi, 'success': False, 'error': 'Full update requires link column'}
                                )
                                continue

                            if use_csv_metadata:
                                # Use CSV data as metadata source (for domain migration)
                                print(f"      📝 Using CSV metadata for domain migration...")
                                xml_content = self.generate_csv_metadata_update_xml(row, batch_id)
                            else:
                                # Fetch existing metadata from Crossref API (preserve existing metadata)
                                print(f"      📥 Fetching existing metadata...")
                                existing_metadata = self.get_existing_doi_metadata(doi)
                                if not existing_metadata:
                                    print(f"      ❌ Could not fetch existing metadata")
                                    failed += 1
                                    results.append(
                                        {'doi': doi, 'success': False, 'error': 'Could not fetch existing metadata'}
                                    )
                                    continue

                                xml_content = self.generate_full_update_xml(doi, new_url, existing_metadata, batch_id)

                        else:
                            print(f"      ❌ Unknown update type: {update_type}")
                            failed += 1
                            results.append(
                                {'doi': doi, 'success': False, 'error': f'Unknown update type: {update_type}'}
                            )
                            continue

                        if dry_run:
                            # Save XML file
                            safe_doi = doi.replace('/', '_').replace('.', '_')
                            xml_filename = f"{safe_doi}_update_{update_type}.xml"

                            with open(xml_filename, 'w', encoding='utf-8') as xml_file:
                                xml_file.write(xml_content)

                            print(f"      ✅ XML saved: {xml_filename}")
                            successful += 1
                            results.append(
                                {'doi': doi, 'success': True, 'xml_file': xml_filename, 'update_type': update_type}
                            )
                        else:
                            # Submit update
                            success = self.deposit_update(
                                submit_username, submit_password, xml_content, doi, update_type, use_sandbox
                            )

                            if success:
                                successful += 1
                                print(f"      ✅ Update successful!")
                            else:
                                failed += 1
                                print(f"      ❌ Update failed")

                            results.append(
                                {
                                    'doi': doi,
                                    'success': success,
                                    'update_type': update_type,
                                    'new_url': new_url if update_type == "full" else None,
                                }
                            )

                            # Rate limiting
                            if i < len(list(reader)):
                                time.sleep(delay_between_updates)

                    except Exception as e:
                        print(f"      ❌ Error processing update: {e}")
                        failed += 1
                        results.append({'doi': doi, 'success': False, 'error': str(e)})

        except Exception as e:
            return {'success': False, 'error': f"Error processing CSV: {e}", 'results': results}

        # Summary
        total_processed = len(results)
        print(f"\n📊 Update Processing Summary:")
        print(f"   Total DOIs: {total_processed}")
        print(f"   Successful: {successful}")
        print(f"   Failed: {failed}")
        if total_processed > 0:
            print(f"   Success rate: {(successful/total_processed*100):.1f}%")

        return {
            'success': failed == 0,
            'total_updates': total_processed,
            'successful_updates': successful,
            'failed_updates': failed,
            'results': results,
            'batch_id': batch_id,
        }


def main() -> int:
    """Main function for command-line usage."""
    load_dotenv()

    parser = argparse.ArgumentParser(
        description="Update existing DOIs using Crossref resource-only or full deposits",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument('csv_file', help='Input CSV file with DOI update instructions')
    parser.add_argument('--sandbox', action='store_true', help='Use sandbox environment (default: True for safety)')
    parser.add_argument(
        '--production', action='store_true', help='Use PRODUCTION environment (CAUTION: updates real DOIs!)'
    )
    parser.add_argument('--dry-run', action='store_true', help='Generate XML files without submitting to Crossref')
    parser.add_argument('--delay', type=float, default=2.0, help='Delay between updates in seconds (default: 2.0)')
    parser.add_argument('--depositor-name', default='Philosophie.ch', help='Organization name for XML metadata')
    parser.add_argument(
        '--depositor-email', default='philipp.blum@philosophie.ch', help='Contact email for XML metadata'
    )
    parser.add_argument(
        '--use-csv-metadata',
        action='store_true',
        help='Use CSV data as metadata source instead of fetching from Crossref API (useful for domain migration and metadata correction)',
    )

    args = parser.parse_args()

    if args.dry_run:
        print(DATA_LOSS_WARNING)
    elif not confirm_data_loss():
        print("Update cancelled.")
        return 0

    # Get credentials
    username = os.getenv("CROSSREF_USERNAME")
    password = os.getenv("CROSSREF_PASSWORD")
    sandbox_username = os.getenv("CROSSREF_SANDBOX_USERNAME")
    sandbox_password = os.getenv("CROSSREF_SANDBOX_PASSWORD")

    if not username or not password:
        print("❌ Error: Missing credentials!")
        print("Please ensure your .env file contains:")
        print("  CROSSREF_USERNAME=your_username")
        print("  CROSSREF_PASSWORD=your_password")
        return 1

    # Determine environment
    use_sandbox = not args.production

    if args.production and not args.dry_run:
        response = input("⚠️  WARNING: You are about to update DOIs in PRODUCTION! Continue? (type 'YES' to confirm): ")
        if response != 'YES':
            print("Update cancelled.")
            return 0

    # Create updater
    updater = DOIUpdater(
        username=username,
        password=password,
        sandbox_username=sandbox_username,
        sandbox_password=sandbox_password,
        depositor_name=args.depositor_name,
        depositor_email=args.depositor_email,
    )

    # Process updates
    results = updater.process_updates(
        csv_file=args.csv_file,
        use_sandbox=use_sandbox,
        dry_run=args.dry_run,
        delay_between_updates=args.delay,
        use_csv_metadata=args.use_csv_metadata,
    )

    # Final summary
    if results['success']:
        print(f"\n🎉 DOI updates completed successfully!")
        print(f"   Processed: {results['successful_updates']}/{results['total_updates']} DOIs")
    else:
        print(f"\n❌ DOI updates failed!")
        if 'error' in results:
            print(f"   Error: {results['error']}")
        return 1

    return 0


if __name__ == "__main__":
    exit(main())
