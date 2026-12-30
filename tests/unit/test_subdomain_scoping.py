"""Offline regression tests for EDUPAGE_SUBDOMAINS scoping.

These run with NO network. The wrapper guarantees that a subdomain the operator
did not opt in to (EDUPAGE_SUBDOMAINS is set and does not contain it) is never
treated as a login candidate: no "call `login`" prompt, no implicit
re-login. Only when EDUPAGE_SUBDOMAINS is empty (auto-discovery mode) is any
subdomain treated as a legitimate target.

Run with:  python -m pytest tests/unit -q
"""

from types import SimpleNamespace

import pytest

import edupage_mcp as m

SUB = "testschool"


@pytest.fixture(autouse=True)
def _clean_module_state(monkeypatch):
    """Isolate module-global session/cache state between tests."""
    saved = (dict(m._clients), dict(m._roles), dict(m._autologin_failures),
             dict(m._two_factor), dict(m._student_cache))
    m._clients.clear()
    m._roles.clear()
    m._autologin_failures.clear()
    m._two_factor.clear()
    m._student_cache.clear()
    m._active_subdomain = None
    yield
    m._clients, m._roles = saved[0], saved[1]
    m._autologin_failures = saved[2]
    m._two_factor = saved[3]
    m._student_cache = saved[4]
    m._active_subdomain = None


def _set_scope(monkeypatch, value):
    monkeypatch.setattr(m, "EDUPAGE_SUBDOMAINS", value)


class _FakeEdupage:
    """Minimal stand-in that records login attempts instead of hitting EduPage."""

    is_logged_in = True
    subdomain = None

    def __init__(self):
        self.calls = []
        self.last_login = None
        self.school_accounts = []
        self.user_id = "Student123"

    def login(self, user, pwd, subdomain):
        self.calls.append((user, pwd, subdomain))
        self.last_login = subdomain
        return None

    def login_auto(self, user, pwd):
        self.calls.append((user, pwd, "auto"))
        self.last_login = "auto"
        return None

    def get_school_accounts(self):
        return list(self.school_accounts)

    def get_user_id(self):
        return self.user_id


def test_unconfigured_subdomain_is_never_a_login_prompt(monkeypatch):
    _set_scope(monkeypatch, "schoola, schoolb")
    msg = m._login_block_message("notinlist")
    assert msg is not None
    assert "not configured in EDUPAGE_SUBDOMAINS" in msg
    assert "Call `login`" not in msg


def test_configured_subdomain_still_prompts_login(monkeypatch):
    _set_scope(monkeypatch, "schoola,schoolb")
    msg = m._login_block_message("schoola")
    assert msg is not None
    assert "Call `login`" in msg


def test_empty_scope_keeps_login_prompt(monkeypatch):
    _set_scope(monkeypatch, "")
    msg = m._login_block_message("schoola")
    assert msg is not None
    assert "Call `login`" in msg


def test_relogin_refuses_unconfigured_subdomain(monkeypatch):
    _set_scope(monkeypatch, "schoola")
    monkeypatch.setattr(m, "EDUPAGE_USERNAME", "user")
    monkeypatch.setattr(m, "EDUPAGE_PASSWORD", "pass")
    fake = _FakeEdupage()
    monkeypatch.setattr(m, "Edupage", lambda: fake)

    assert m._relogin_subdomain("outofscope") is False
    assert fake.calls == []
    assert "outofscope" not in m._clients


def test_relogin_attempts_configured_subdomain(monkeypatch):
    _set_scope(monkeypatch, "schoola")
    monkeypatch.setattr(m, "EDUPAGE_USERNAME", "user")
    monkeypatch.setattr(m, "EDUPAGE_PASSWORD", "pass")
    fake = _FakeEdupage()
    monkeypatch.setattr(m, "Edupage", lambda: fake)

    assert m._relogin_subdomain("schoola") is True
    assert fake.calls == [("user", "pass", "schoola")]
    assert m._clients["schoola"] is fake


def test_relogin_records_scope_failure_for_unconfigured(monkeypatch):
    _set_scope(monkeypatch, "schoola")
    monkeypatch.setattr(m, "EDUPAGE_USERNAME", "user")
    monkeypatch.setattr(m, "EDUPAGE_PASSWORD", "pass")
    fake = _FakeEdupage()
    monkeypatch.setattr(m, "Edupage", lambda: fake)

    assert m._relogin_subdomain("outofscope") is False
    assert "not in EDUPAGE_SUBDOMAINS scope" in m._autologin_failures["outofscope"]
    assert "outofscope" not in m._clients
    assert fake.last_login is None


def test_discovery_helpers_agree_with_scope(monkeypatch):
    _set_scope(monkeypatch, "a, b ,  c")
    assert m._configured_subdomains() == ["a", "b", "c"]
    assert m._subdomain_is_configured("a") is True
    assert m._subdomain_is_configured("zzz") is False
    _set_scope(monkeypatch, "")
    assert m._configured_subdomains() == []
    assert m._subdomain_is_configured("zzz") is True


# -- Regression: with EDUPAGE_SUBDOMAINS set it is a strict allowlist. An
# out-of-scope school must be unusable and invisible even when a stale
# client/session happens to exist in `_clients` (e.g. left from an earlier
# config, a manual login before the scope changed, or a server restart that
# kept old sessions).


def test_live_out_of_scope_client_is_still_blocked(monkeypatch):
    """A live session for an unconfigured school must still be refused."""
    _set_scope(monkeypatch, "schoola")
    fake = _FakeEdupage()
    m._clients["schoolb"] = fake
    msg = m._login_block_message("schoolb")
    assert msg is not None
    assert "not configured in EDUPAGE_SUBDOMAINS" in msg
    assert "Call `login`" not in msg
    with pytest.raises(RuntimeError):
        m._require_client("schoolb")


def test_get_subdomains_never_lists_or_reports_out_of_scope(monkeypatch):
    """get_subdomains hides stale out-of-scope sessions and live-discovered
    schools beyond the allowlist from every output section."""
    _set_scope(monkeypatch, "schoola")
    fake = _FakeEdupage()
    # Upstream 0.15.0: get_school_accounts() reports both schools; the allowlist
    # must still hide the out-of-scope one from every output section.
    fake.school_accounts = [
        SimpleNamespace(subdomain="schoola", is_current=True, children=[], rid="a"),
        SimpleNamespace(subdomain="schoolb", is_current=False, children=[], rid="b"),
    ]
    m._clients["schoola"] = fake
    m._clients["schoolb"] = fake  # stale out-of-scope session
    m._roles["schoola"] = "parent"
    monkeypatch.setattr(m, "_require_client", lambda *a, **k: fake)

    out = m.get_subdomains()
    assert out["subdomains"] == ["schoola"]
    school_subs = [s["subdomain"] for s in out["schools"]]
    assert school_subs == ["schoola"]


def test_get_subdomains_uses_get_school_accounts_and_keeps_scoping(monkeypatch):
    """get_subdomains discovers parent schools via get_school_accounts() and
    filters them through the EDUPAGE_SUBDOMAINS allowlist without patching
    _require_client."""
    _set_scope(monkeypatch, "schoola")
    fake = _FakeEdupage()
    fake.user_id = "Rodic123"
    fake.school_accounts = [
        SimpleNamespace(subdomain="schoola", is_current=True, children=[], rid="a"),
        SimpleNamespace(subdomain="schoolb", is_current=False, children=[], rid="b"),
    ]
    m._clients["schoola"] = fake
    m._roles["schoola"] = "parent"
    m._active_subdomain = "schoola"

    out = m.get_subdomains()
    assert not out.get("isError"), out
    assert out["subdomains"] == ["schoola"]
    assert out["schools"][0]["user_id"] == "Rodic123"


def test_get_subdomains_falls_back_when_get_school_accounts_fails(monkeypatch):
    """A failing get_school_accounts() degrades to the configured/session
    subdomains rather than erroring the whole tool."""
    _set_scope(monkeypatch, "schoola, schoolb")
    fake = _FakeEdupage()

    def boom():
        raise RuntimeError("profile page unavailable")

    fake.get_school_accounts = boom
    m._clients["schoola"] = fake
    m._roles["schoola"] = "parent"
    m._active_subdomain = "schoola"

    out = m.get_subdomains()
    assert out["subdomains"] == ["schoola", "schoolb"]


def test_get_subdomains_hides_out_of_scope_failures(monkeypatch):
    """failed_logins never surfaces entries for unconfigured schools."""
    _set_scope(monkeypatch, "schoola")
    m._autologin_failures["schoolb"] = "boom"
    m._autologin_failures["schoola"] = "2FA required"
    out = m.get_subdomains()
    assert "schoolb" not in out["failed_logins"]
    assert out["failed_logins"] == {"schoola": "2FA required"}


def test_login_refuses_out_of_scope_subdomain(monkeypatch):
    _set_scope(monkeypatch, "schoola")
    monkeypatch.setattr(m, "EDUPAGE_USERNAME", "user")
    monkeypatch.setattr(m, "EDUPAGE_PASSWORD", "pass")
    fake = _FakeEdupage()
    monkeypatch.setattr(m, "Edupage", lambda: fake)

    out = m.login(username="user", password="pass", subdomain="schoolb")
    assert out.get("isError") is True
    assert "not configured in EDUPAGE_SUBDOMAINS" in out["content"][0]["text"]
    assert fake.calls == []
    assert "schoolb" not in m._clients


def test_login_all_refuses_out_of_scope_per_entry(monkeypatch):
    _set_scope(monkeypatch, "schoola")
    fake = _FakeEdupage()
    monkeypatch.setattr(m, "Edupage", lambda: fake)

    out = m.login_all(subdomains="schoolb,schoola", usernames="user", passwords="pass")
    results = {r["subdomain"]: r for r in out["results"]}
    assert results["schoolb"]["ok"] is False
    assert "not configured in EDUPAGE_SUBDOMAINS" in results["schoolb"]["error"]
    assert results["schoola"]["ok"] is True
    assert fake.calls == [("user", "pass", "schoola")]
    assert "schoolb" not in m._clients


def test_login_auto_refuses_out_of_scope_discovered_school(monkeypatch):
    _set_scope(monkeypatch, "schoola")
    fake = _FakeEdupage()
    fake.subdomain = "schoolb"
    monkeypatch.setattr(m, "Edupage", lambda: fake)

    out = m.login(method="auto", username="user", password="pass")
    assert out.get("isError") is True
    assert "not configured in EDUPAGE_SUBDOMAINS" in out["content"][0]["text"]
    assert "schoolb" not in m._clients


# -- edupage-api 0.15.0 removed Edupage.switch_to_parent(): restoring a parent
# session now re-logs in via _relogin_subdomain (env credentials + subdomain).


def test_switch_to_parent_restores_via_relogin(monkeypatch):
    _set_scope(monkeypatch, "schoola")
    monkeypatch.setattr(m, "EDUPAGE_USERNAME", "user")
    monkeypatch.setattr(m, "EDUPAGE_PASSWORD", "pass")
    old = _FakeEdupage()
    old.user_id = "Student123"
    fresh = _FakeEdupage()
    fresh.user_id = "Rodic123"
    tf = object()

    def fake_login(u, p, sub):
        fresh.calls.append((u, p, sub))
        return tf

    fresh.login = fake_login
    monkeypatch.setattr(m, "Edupage", lambda: fresh)
    m._clients["schoola"] = old
    m._roles["schoola"] = "parent"
    m._active_subdomain = "schoola"

    out = m.switch_to_parent()
    assert not out.get("isError"), out
    assert out == {"switched_to_parent": True, "user_id": "Rodic123"}
    assert m._clients["schoola"] is fresh
    assert m._two_factor["schoola"] is tf
    assert m._roles["schoola"] == "parent"
    assert fresh.calls == [("user", "pass", "schoola")]


def test_switch_to_parent_without_env_creds_gives_clear_error(monkeypatch):
    _set_scope(monkeypatch, "schoola")
    monkeypatch.setattr(m, "EDUPAGE_USERNAME", "")
    monkeypatch.setattr(m, "EDUPAGE_PASSWORD", "")
    client = _FakeEdupage()
    m._clients["schoola"] = client
    m._active_subdomain = "schoola"

    out = m.switch_to_parent()
    assert out.get("isError") is True
    msg = out["content"][0]["text"]
    assert "EDUPAGE_USERNAME" in msg and "EDUPAGE_PASSWORD" in msg
    assert "0.15.0" in msg and "switch_to_parent" in msg
    assert m._clients["schoola"] is client  # old session untouched


def test_switch_to_parent_before_any_login_gives_friendly_error(monkeypatch):
    """With no active subdomain and no clients, switch_to_parent() must surface
    the normal login-block message (or a clear subdomain error), not
    `KeyError: None` from _require_client(None)."""
    monkeypatch.setattr(m, "EDUPAGE_USERNAME", "")
    monkeypatch.setattr(m, "EDUPAGE_PASSWORD", "")

    _set_scope(monkeypatch, "schoola")
    out = m.switch_to_parent()
    assert out.get("isError") is True
    msg = out["content"][0]["text"]
    assert "Not logged in for subdomain 'schoola'" in msg
    assert "KeyError" not in msg

    _set_scope(monkeypatch, "")
    out = m.switch_to_parent()
    assert out.get("isError") is True
    msg = out["content"][0]["text"]
    assert "No active subdomain" in msg and "`login`" in msg
    assert "KeyError" not in msg