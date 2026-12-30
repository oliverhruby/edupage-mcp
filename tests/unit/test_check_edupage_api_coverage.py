"""Unit tests for the upstream coverage check's removed-method detection.

edupage-api 0.15.0 removed `get_subdomains()` and `switch_to_parent()` while
the wrapper still called them; the old check only reported *uncovered* upstream
methods, so the removals hid behind silent except/fallback paths. This file
verifies the check now fails on methods called here that vanished upstream.

Run with: python -m pytest tests/unit/test_check_edupage_api_coverage.py -q
"""
from __future__ import annotations

import importlib.util
import pathlib
import sys

import pytest

_SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "check_edupage_api_coverage.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("check_edupage_api_coverage", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_edupage_api_coverage"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def check():
    if not _SCRIPT.exists():
        pytest.skip("check_edupage_api_coverage.py not present")
    return _load_module()


def _stub(check, monkeypatch, *, upstream, called, ignored=None, extra_covered=()):
    monkeypatch.setattr(check, "get_upstream_public_methods", lambda: set(upstream))
    monkeypatch.setattr(check, "get_called_client_methods", lambda: set(called))
    monkeypatch.setattr(check, "load_ignored_methods", lambda: (dict(ignored or {}), set(extra_covered)))


def test_clean_run_passes(check, monkeypatch, capsys):
    _stub(check, monkeypatch, upstream={"get_grades", "get_school_accounts"},
          called={"get_grades", "get_school_accounts"})
    assert check.main() == 0
    out = capsys.readouterr().out
    assert "Removed called methods: 0" in out
    assert "OK: all upstream methods are covered" in out


def test_removed_upstream_method_is_reported(check, monkeypatch, capsys):
    """The exact 0.15.0 failure mode: a still-called method no longer exists."""
    _stub(check, monkeypatch, upstream={"get_grades"},
          called={"get_grades", "switch_to_parent", "get_subdomains"})
    assert check.main() == 1
    out = capsys.readouterr().out
    assert "Removed called methods: 2" in out
    assert "ERROR: methods called on Edupage were removed upstream:" in out
    assert "- switch_to_parent" in out
    assert "- get_subdomains" in out


def test_removed_method_combines_with_other_errors(check, monkeypatch, capsys):
    _stub(check, monkeypatch, upstream={"get_grades", "new_method"},
          called={"get_grades", "switch_to_parent"}, ignored={"stale": "reason"})
    assert check.main() == 1
    out = capsys.readouterr().out
    assert "- switch_to_parent" in out
    assert "- new_method" in out
    assert "- stale" in out


def test_extra_covered_methods_are_excluded_from_removed_check(check, monkeypatch, capsys):
    """`extra_covered_methods` acknowledges calls the AST visitor cannot see
    (e.g. Edupage.from_session_id); it must not trigger a removed-method error."""
    _stub(check, monkeypatch, upstream={"get_grades"},
          called={"get_grades", "from_session_id"}, extra_covered={"from_session_id"})
    assert check.main() == 0
    out = capsys.readouterr().out
    assert "Removed called methods: 0" in out
