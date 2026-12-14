"""v2.4.3: the watchdog sends through `hermes send` and backs off on failure."""
import importlib
import json
import sys
import types
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def wd(wg, monkeypatch):
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    module = importlib.import_module("whatsapp_gatekeeper_watchdog")
    module = importlib.reload(module)
    monkeypatch.setattr(module, "SEND_FAILURES_PATH", wg.STATE_DIR.parent / "wd_send_failures_test.json")
    module.SEND_FAILURES_PATH.unlink(missing_ok=True)
    return module


def _fake_run(returncode, calls):
    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        return types.SimpleNamespace(returncode=returncode, stdout="", stderr="boom")
    return run


def test_send_uses_hermes_send_with_whatsapp_target(wd, monkeypatch):
    calls = []
    monkeypatch.setattr(wd.subprocess, "run", _fake_run(0, calls))
    assert wd.send_whatsapp_message("12345" + "@lid", "hello") is True
    argv, kwargs = calls[0]
    assert argv[1:4] == ["send", "--to", "whatsapp:12345" + "@lid"]
    assert "env" in kwargs


def test_failed_send_backs_off_and_alerts_once(wd, monkeypatch):
    calls, alerts = [], []
    monkeypatch.setattr(wd.subprocess, "run", _fake_run(1, calls))
    monkeypatch.setattr(wd, "notify_owner_telegram", alerts.append)
    chat = "backoff-test" + "@lid"
    ok = wd.send_whatsapp_message(chat, "hello")
    assert ok is False
    wd.record_send_result(chat, ok, "Tester")
    assert wd.send_backoff_active(chat) is True
    wd.record_send_result(chat, False, "Tester")
    assert len(alerts) == 1
    wd.record_send_result(chat, True, "Tester")
    assert wd.send_backoff_active(chat) is False
