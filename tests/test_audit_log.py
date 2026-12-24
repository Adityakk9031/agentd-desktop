"""Unit tests for the AuditLog."""

import sqlite3
from contextlib import closing

from agentd.safety.audit_log import AuditLog


def rows(log: AuditLog):
    with closing(sqlite3.connect(log.db_path)) as conn:
        return conn.execute("SELECT node, event, value, outcome, payload_json FROM audit_events ORDER BY rowid").fetchall()


def test_what_was_done_can_be_read_back(audit_log: AuditLog):
    audit_log.log(node="agent:Scout", event="tool web_search", value="web_search", outcome="ok", payload={"role": "researcher"})
    audit_log.log(node="instant", event="e" * 900)
    first, second = rows(audit_log)
    assert first == ("agent:Scout", "tool web_search", "web_search", "ok", '{"role": "researcher"}')
    assert second == ("instant", "e" * 500, None, None, None)
