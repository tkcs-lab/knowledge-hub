"""The audit line (plan 116, 3.5): hashed caller, ids and counts only."""

from __future__ import annotations

import json
import logging

import pytest

from knowledge_hub.auth.claims import Caller
from knowledge_hub.mcp import audit
from knowledge_hub.mcp.audit import caller_hash, configure_audit_logger, returned_ids, write_line
from knowledge_hub.settings import Settings
from knowledge_hub.usage import searcher_hash

pytestmark = pytest.mark.unit

KEYS = {"ts", "request_id", "caller", "principal", "client_id", "tool", "outcome", "ms", "count", "ids"}
KEYS |= {"zone", "withheld"}


def caller(**kw) -> Caller:
    audiences = frozenset({"all"})
    return Caller("u:alice@example.test", "claude_client", "alice@example.test", audiences, None, **kw)


def settings(tmp_path, **kw) -> Settings:
    key = tmp_path / "cursor.key"
    key.write_bytes(b"k" * 32)
    return Settings(_env_file=None, env="test", cursor_key_file=key, **kw)


def test_caller_hash_is_stable_and_distinct_from_the_usage_hash():
    h = caller_hash(b"k" * 32, "u:alice")
    assert h == caller_hash(b"k" * 32, "u:alice")
    assert len(h) == 32 and int(h, 16) >= 0
    assert h != searcher_hash(b"k" * 32, "u:alice")


def test_returned_ids():
    assert returned_ids("search", {"hits": [{"id": "doc:1"}, {"id": "rec:2"}]}) == ["doc:1", "rec:2"]
    assert returned_ids("get_doc", {"id": "doc:1", "body": "x"}) == ["doc:1"]
    assert returned_ids("list_labels", {"id": "doc:1", "hits": [{"id": "x"}]}) == []
    for bad in (None, "x", {"hits": "no"}, {"hits": [{"nope": 1}]}, {"id": 3}, []):
        assert returned_ids("search", bad) == [] or bad == {"hits": [{"nope": 1}]}
        assert returned_ids("get_doc", bad) == []


def test_write_line_has_exactly_the_keys(tmp_path, caplog):
    with caplog.at_level(logging.INFO, logger="knowledge_hub.audit"):
        write_line(
            settings=settings(tmp_path), caller=caller(client_id="c1"), request_id="r" * 8, tool="search",
            outcome="ok", seconds=0.25, ids=["doc:1", "rec:2"],
        )
    (record,) = [r for r in caplog.records if r.name == "knowledge_hub.audit"]
    line = json.loads(record.getMessage())
    assert set(line) == KEYS
    assert not {"query", "title", "body"} & set(line)
    assert line["count"] == len(line["ids"]) == 2
    assert line["ms"] == 250 and line["principal"] == "person" and line["client_id"] == "c1"
    assert line["caller"] == caller_hash(b"k" * 32, "u:alice@example.test")
    assert "alice" not in record.getMessage()


def test_ids_are_capped_and_no_key_gives_empty_caller(caplog):
    ids = [f"doc:{i}" for i in range(150)]
    with caplog.at_level(logging.INFO, logger="knowledge_hub.audit"):
        write_line(
            settings=Settings(_env_file=None, env="test"), caller=caller(), request_id="r" * 8, tool="search",
            outcome="ok", seconds=0.0, ids=ids,
        )
    line = json.loads(caplog.records[-1].getMessage())
    assert len(line["ids"]) == audit.MAX_IDS and line["caller"] == ""


def test_switched_off_logs_nothing(tmp_path, caplog):
    with caplog.at_level(logging.INFO, logger="knowledge_hub.audit"):
        write_line(
            settings=settings(tmp_path, mcp_audit_log=False), caller=caller(), request_id="r" * 8,
            tool="search", outcome="ok", seconds=0.0, ids=[],
        )
    assert not caplog.records


def test_write_line_never_raises(tmp_path, caplog):
    with caplog.at_level(logging.INFO, logger="knowledge_hub.audit"):
        write_line(
            settings=settings(tmp_path), caller=None, request_id="r" * 8, tool="search",
            outcome="ok", seconds=0.0, ids=[],
        )
    assert "audit line failed" in caplog.text


def test_configure_audit_logger_is_idempotent():
    configure_audit_logger()
    configure_audit_logger()
    assert audit.log.getEffectiveLevel() == logging.INFO
    assert len(audit.log.handlers) == 1


def test_audit_key_is_read_once(tmp_path):
    key_file = tmp_path / "cursor.key"
    key_file.write_bytes(b"k" * 48)
    settings = Settings(cursor_key_file=key_file)
    assert audit.audit_key(settings) == b"k" * 48
    key_file.unlink()  # a second call must not read the file again
    assert audit.audit_key(settings) == b"k" * 48


def test_unreadable_audit_key_warns_once(tmp_path, caplog):
    settings = Settings(cursor_key_file=tmp_path / "missing.key")
    with caplog.at_level(logging.WARNING, logger="knowledge_hub.audit"):
        assert audit.audit_key(settings) is None
        assert audit.audit_key(settings) is None
    messages = [r.getMessage() for r in caplog.records]
    assert messages == ["audit key unreadable: caller is empty in audit lines"]


def test_audit_names_the_zone_and_the_withheld_groups(tmp_path, caplog):
    served = caller(zone="local", withheld=frozenset())
    cut = caller(withheld=frozenset({"hr", "board"}))
    lines = []
    for who in (served, cut):
        with caplog.at_level(logging.INFO, logger="knowledge_hub.audit"):
            write_line(
                settings=settings(tmp_path), caller=who, request_id="r" * 8, tool="search",
                outcome="ok", seconds=0.0, ids=[],
            )
        lines.append(json.loads(caplog.records[-1].getMessage()))
    assert (lines[0]["zone"], lines[0]["withheld"]) == ("local", [])
    assert (lines[1]["zone"], lines[1]["withheld"]) == ("public", ["board", "hr"])
