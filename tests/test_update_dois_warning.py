"""The update scripts delete data from the records of articles: they must ask before they send anything."""

import sys
from typing import Any

import pytest
import requests

from src.crossref_doi_api import update_dois, update_dois_enriched


def _answer(monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    monkeypatch.setattr('builtins.input', lambda _prompt='': text)


@pytest.mark.parametrize(
    ('text', 'expected'), [('y', True), (' YES ', True), ('', False), ('n', False), ('anything', False)]
)
def test_only_yes_continues(monkeypatch: pytest.MonkeyPatch, text: str, expected: bool) -> None:
    _answer(monkeypatch, text)
    assert update_dois.confirm_data_loss() is expected


def test_no_input_means_no(monkeypatch: pytest.MonkeyPatch) -> None:
    def closed(_prompt: str = '') -> str:
        raise EOFError

    monkeypatch.setattr('builtins.input', closed)
    assert update_dois.confirm_data_loss() is False


def _forbid_submission(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError('must not get this far')

    monkeypatch.setattr(update_dois.DOIUpdater, '__init__', fail)
    monkeypatch.setattr(requests, 'post', fail)


def test_update_dois_stops_at_no(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _forbid_submission(monkeypatch)
    _answer(monkeypatch, 'n')
    monkeypatch.setattr(sys, 'argv', ['update_dois.py', 'x.csv', '--production'])
    assert update_dois.main() == 0
    assert 'DELETES data' in capsys.readouterr().out


def test_update_dois_enriched_stops_at_no(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _forbid_submission(monkeypatch)
    _answer(monkeypatch, 'n')
    monkeypatch.setattr(sys, 'argv', ['update_dois_enriched.py', 'x.csv'])
    with pytest.raises(SystemExit) as stop:
        update_dois_enriched.main()
    assert stop.value.code == 0
    assert 'DELETES data' in capsys.readouterr().out
