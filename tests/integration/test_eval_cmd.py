"""kh eval-search: recall@5, recall@10 and MRR on two documents and three queries, per group and language."""

from __future__ import annotations

import json

import psycopg
import pytest

from knowledge_hub.admin import eval_cmd
from knowledge_hub.embed.base import FakeEmbedder
from tests.support.pg import FRESH_DB
from tests.support.seed import add_chunked_doc

pytestmark = pytest.mark.integration


@pytest.fixture
def db(seeded_db, fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        yield conn
        conn.commit()


@pytest.fixture
def docs(db):
    a = add_chunked_doc(db, "quokka habitat", title="A")
    b = add_chunked_doc(db, "wombat burrow", title="B")
    hidden = add_chunked_doc(db, "numbat termites", title="C", audience="mgmt")
    db.commit()
    return a, b, hidden


def queries_file(tmp_path, items):
    path = tmp_path / "queries.yaml"
    path.write_text(json.dumps(items))  # JSON is YAML
    return eval_cmd.load_queries(path)


async def test_recall_and_mrr_overall_and_by_language(docs, app_pool, db_settings, db, tmp_path):
    a, b, hidden = docs
    queries = queries_file(tmp_path, [
        {"query": "quokka habitat", "expect": [f"doc:{a}"], "lang": "en"},
        {"query": "wombat burrow", "expect": [b], "lang": "hu"},  # a bare uuid is accepted
        {"query": "quokka habitat", "expect": [f"doc:{a}", f"doc:{hidden}"], "lang": "hu"},
    ])
    before = db.execute("SELECT count(*) FROM kh.usage_events").fetchone()[0]
    lines = await eval_cmd.evaluate(app_pool, FakeEmbedder(), db_settings, queries, "all")
    per_query, summary = lines[:-1], lines[-1]
    assert [(r["recall@5"], r["recall@10"], r["mrr"]) for r in per_query] == [
        (1.0, 1.0, 1.0), (1.0, 1.0, 1.0), (0.5, 0.5, 1.0)]
    # the document of another group is not visible to "all"
    assert per_query[2]["ranks"] == {f"doc:{a}": 1, f"doc:{hidden}": None}
    assert summary["overall"] == {"n": 3, "recall@5": 0.8333, "recall@10": 0.8333, "mrr": 1.0}
    assert summary["by_lang"]["en"] == {"n": 1, "recall@5": 1.0, "recall@10": 1.0, "mrr": 1.0}
    assert summary["by_lang"]["hu"] == {"n": 2, "recall@5": 0.75, "recall@10": 0.75, "mrr": 1.0}
    db.rollback()
    assert db.execute("SELECT count(*) FROM kh.usage_events").fetchone()[0] == before  # usage logging is off
    assert "quokka" not in json.dumps(lines)


async def test_a_group_sees_its_own_documents(docs, app_pool, db_settings, tmp_path):
    *_, hidden = docs
    queries = queries_file(tmp_path, [{"query": "numbat termites", "expect": [hidden], "lang": "en"}])
    lines = await eval_cmd.evaluate(app_pool, FakeEmbedder(), db_settings, queries, "mgmt")
    assert lines[0]["recall@5"] == 1.0 and lines[0]["mrr"] == 1.0


def test_score_ranks():
    got = eval_cmd.score(["x", "y", "z"], ["z", "w"])
    assert got == {"recall@5": 0.5, "recall@10": 0.5, "mrr": pytest.approx(1 / 3)}
    assert eval_cmd.score([], ["w"]) == {"recall@5": 0.0, "recall@10": 0.0, "mrr": 0.0}


@pytest.mark.parametrize("text", ["", "a: 1", "- query: q\n  expect: []", "- query: q\n  expect: [nope]"])
def test_bad_queries_files_are_refused(tmp_path, text):
    path = tmp_path / "q.yaml"
    path.write_text(text)
    with pytest.raises(eval_cmd.QueriesError):
        eval_cmd.load_queries(path)
