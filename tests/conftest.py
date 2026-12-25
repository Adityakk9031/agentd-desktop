"""Pytest fixtures for the offline unit test suite."""

import os

os.environ["AGENTD_KEYCHAIN"] = "0"  # before any agentd import: never read the real keychain

import pytest

from agentd.safety.audit_log import AuditLog


@pytest.fixture
def audit_log(tmp_path) -> AuditLog:
    """Real AuditLog backed by a throwaway SQLite database."""
    return AuditLog(db_path=str(tmp_path / "audit.db"))


@pytest.fixture(autouse=True)
def private_data(tmp_path, monkeypatch):
    """Tests never read or write the real notes, past conversations or skills in data/."""
    monkeypatch.setenv("AGENTD_MEMORY_FILE", str(tmp_path / "memory.md"))
    monkeypatch.setenv("AGENTD_CONVERSATIONS_FILE", str(tmp_path / "conversations.jsonl"))
    monkeypatch.setenv("AGENTD_SKILLS_DIR", str(tmp_path / "skills"))
    monkeypatch.setenv("AGENTD_CONTROL_FRAME", "0")  # the frame has its own test
    monkeypatch.setenv("AGENTD_EFFORT", "")  # not the developer's own .env choice
    monkeypatch.setenv("AGENTD_TAKEOVER", "0")  # moving the mouse during a test run must not pause it
    monkeypatch.setenv("AGENTD_LINKS_FILE", str(tmp_path / "linked_accounts.json"))
    monkeypatch.setenv("AGENTD_USAGE_FILE", str(tmp_path / "usage.json"))
    monkeypatch.setenv("AGENTD_VOICE_DIR", str(tmp_path / "voice"))
    monkeypatch.setenv("AGENTD_KEYCHAIN", "0")  # never the real keychain; tests/test_keys.py uses a fake one
