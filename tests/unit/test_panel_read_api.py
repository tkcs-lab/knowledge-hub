"""Panel read API: JSON shapes with the stats functions replaced (no database)."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from knowledge_hub.config import (
    ConfigError,
    GroupConfig,
    GroupDirectoryConfig,
    KhConfig,
    governance_digest,
)
from knowledge_hub.panel import api_read, masking, stats
from knowledge_hub.panel.app import build_panel_app
from knowledge_hub.panel.context import PanelContext
from knowledge_hub.panel.ops import PREVIEWABLE_OPS
from knowledge_hub.panel.settings import PanelSettings

pytestmark = pytest.mark.unit

YAML = "admins: [admin@example.test]\n"


def _config() -> KhConfig:
    return KhConfig(
        people={"alice": "alice@example.test"},
        labels={"ember": "Ember", "old": "Old"},
        archived_labels=["old"],
        groups={
            "all": GroupConfig(members=["alice"], approvers=["alice"]),
            "ops": GroupConfig(members=["alice"], approvers=["alice"]),
            "dir": GroupConfig(
                archived=True,
                directory={"keycloak": GroupDirectoryConfig(members=["eng"], approvers=["leads"])},
            ),
        },
    )


@pytest.fixture
def setup(tmp_path: Path, monkeypatch):
    cfg_file = tmp_path / "kh.yaml"
    cfg_file.write_text(YAML)
    state: dict = {"load": _config}

    def load() -> KhConfig:
        return state["load"]()

    ctx = PanelContext(
        settings=PanelSettings(env="dev", config_file=cfg_file, dev_admin="admin@example.test"),
        signer=None,
        upstream=None,
        load_config=load,
        pool=object(),
    )

    async def group_stats(pool):
        s = stats.empty_group_stats()
        s["records"] = 3
        return {"all": s}

    async def label_usage(pool):
        return {"ember": {"documents": 2, "records": 1}}

    async def pipeline(pool):
        return {"jobs": {"queued": 1}}

    async def applied_local_groups(pool):
        return frozenset(state.get("applied", ()))

    async def local_groups(pool, config):
        marked = frozenset(g for g, c in config.groups.items() if c.local_only)
        return marked | await applied_local_groups(pool)

    monkeypatch.setattr(masking, "applied_local_groups", applied_local_groups)
    monkeypatch.setattr(masking, "local_groups", local_groups)
    monkeypatch.setattr(stats, "group_stats", group_stats)
    monkeypatch.setattr(stats, "label_usage", label_usage)
    monkeypatch.setattr(stats, "pipeline", pipeline)

    async def dataset_catalog(pool):
        return [{"name": "deals", "columns": [{"name": "stage"}], "rows_estimate": None}]

    monkeypatch.setattr(stats, "dataset_catalog", dataset_catalog)
    client = TestClient(build_panel_app(ctx), base_url="http://panel.test")
    return client, state, cfg_file


def test_me(setup):
    client, _, cfg_file = setup
    body = client.get("/api/me").json()
    assert body == {
        "email": "admin@example.test",
        "config_sha256": hashlib.sha256(YAML.encode()).hexdigest(),
        "previewable_ops": PREVIEWABLE_OPS,
    }
    assert "documents.reprocess" in body["previewable_ops"]
    assert "dataset.create" not in body["previewable_ops"]


def test_labels(setup):
    client, _, _ = setup
    body = client.get("/api/labels").json()
    assert body["labels"] == [
        {"name": "ember", "description": "Ember", "archived": False, "documents": 2, "records": 1},
        {"name": "old", "description": "Old", "archived": True, "documents": 0, "records": 0},
    ]
    assert len(body["config_sha256"]) == 64


def test_groups_with_directory_and_zero_stats(setup):
    client, _, _ = setup
    body = client.get("/api/groups").json()
    by_name = {g["name"]: g for g in body["groups"]}
    assert by_name["all"]["stats"]["records"] == 3
    assert "repo" not in by_name["all"] and "slack_channel" not in by_name["all"]
    assert by_name["all"]["members"] == ["alice"]
    assert by_name["dir"]["archived"] is True
    assert (by_name["all"]["local_only"], by_name["all"]["local_only_applied"]) == (False, False)
    assert by_name["dir"]["directory"] == {"keycloak": {"members": ["eng"], "approvers": ["leads"]}}
    assert by_name["dir"]["stats"] == stats.empty_group_stats()
    assert by_name["dir"]["stats"]["documents"] == {}
    assert body["people"] == [{"login": "alice", "email": "alice@example.test"}]


def test_datasets(setup):
    client, _, _ = setup
    body = client.get("/api/datasets").json()
    assert body["datasets"] == [{"name": "deals", "columns": [{"name": "stage"}], "rows_estimate": None}]
    assert body["audience_options"] == ["all", "ops"]  # active groups, in file order; "dir" is archived
    assert body["rules"] == {
        "name_pattern": r"^[a-z](?:_?[a-z0-9])*$",
        "name_max": 40,
        "title_max": 200,
        "description_max": 200,
        "column_pattern": "^[a-z][a-z0-9_]{0,62}$",
        "column_max": 63,
    }


def test_datasets_answer_without_a_loadable_config(setup):
    client, state, _ = setup

    def bad() -> KhConfig:
        raise ConfigError("config: broken")

    state["load"] = bad
    res = client.get("/api/datasets")
    assert res.status_code == 200
    assert res.json()["audience_options"] == []
    assert res.json()["rules"]["name_max"] == 40


def test_pipeline(setup):
    client, _, _ = setup
    assert client.get("/api/pipeline").json() == {"jobs": {"queued": 1}}


@pytest.mark.parametrize("path", ["/api/labels", "/api/groups"])
def test_invalid_config_is_503(setup, path):
    client, state, _ = setup

    def bad() -> KhConfig:
        raise ConfigError("config: broken")

    state["load"] = bad
    resp = client.get(path)
    assert resp.status_code == 503
    assert resp.json() == {"error": "config_invalid", "detail": "config: broken"}


def _policy_row(name="feed"):
    return {"name": name, "audience": "all", "kind": "document", "sources": ["drive"],
            "approver_group": "all"}


def test_authority_api(setup, monkeypatch):
    client, _, _ = setup

    async def load(pool):
        return [{"name": "unverified", "rank": 0, "weight": 0.5, "description": "d"}]

    monkeypatch.setattr(api_read, "load_authority", load)
    assert client.get("/api/authority").json() == {"authority": await_value(load)}


def await_value(fn):
    import asyncio

    return asyncio.run(fn(None))


def test_policies_api_reports_drift(setup, monkeypatch):
    client, _, _ = setup
    applied = {"digest": governance_digest(_config())}

    async def load(pool):
        return [_policy_row()], applied["digest"], "2026-01-01T00:00:00+00:00"

    monkeypatch.setattr(api_read, "load_policies", load)
    body = client.get("/api/policies").json()
    assert body["in_sync"] is True
    assert body["policies"] == [_policy_row()]
    assert body["config_digest"] == governance_digest(_config())

    applied["digest"] = "0" * 64
    body = client.get("/api/policies").json()
    assert body["in_sync"] is False
    assert body["applied_digest"] == "0" * 64

    applied["digest"] = None
    assert client.get("/api/policies").json()["in_sync"] is False


def test_groups_show_the_flag_in_kh_yaml_and_in_the_database(setup):
    client, state, _ = setup
    base = state["load"]
    cfg = base()
    cfg.groups["ops"] = cfg.groups["ops"].model_copy(update={"local_only": True})
    state["load"] = lambda: cfg
    state["applied"] = ["all"]  # applied in the database for "all" only: the two differ for both groups
    by_name = {g["name"]: g for g in client.get("/api/groups").json()["groups"]}
    assert (by_name["ops"]["local_only"], by_name["ops"]["local_only_applied"]) == (True, False)
    assert (by_name["all"]["local_only"], by_name["all"]["local_only_applied"]) == (False, True)


def test_mask_helper():
    local = frozenset({"secret"})
    assert masking.mask("t", "secret", local) == "(local only)"
    assert masking.mask("t", ["all", "secret"], local) == "(local only)"
    assert masking.mask("t", "all", local) == "t"
    assert masking.mask("t", "secret", frozenset()) == "t"
    assert masking.mask(None, "secret", local) is None and masking.mask("", "secret", local) == ""


def test_datasets_are_masked_by_audience(setup, monkeypatch):
    client, state, _ = setup
    state["applied"] = ["ops"]

    async def catalog(pool):
        return [
            {"name": "a", "title": "T", "description": "D", "audiences": ["ops"],
             "columns": [{"name": "c", "label": "L"}], "rows_estimate": 1},
            {"name": "b", "title": "T", "description": "D", "audiences": ["all"],
             "columns": [{"name": "c", "label": "L"}], "rows_estimate": 1},
        ]

    monkeypatch.setattr(stats, "dataset_catalog", catalog)
    a, b = client.get("/api/datasets").json()["datasets"]
    assert (a["title"], a["description"], a["columns"][0]["label"]) == ("(local only)",) * 3
    assert (b["title"], b["description"], b["columns"][0]["label"]) == ("T", "D", "L")


def _two_datasets():
    async def catalog(pool):
        return [
            {"name": "a", "title": "T", "description": "D", "audiences": ["ops"],
             "columns": [{"name": "c", "label": "L"}], "rows_estimate": 1},
            {"name": "b", "title": "T", "description": "D", "audiences": ["all"],
             "columns": [{"name": "c", "label": "L"}], "rows_estimate": 1},
        ]

    return catalog


def test_datasets_mask_everything_without_a_loadable_config(setup, monkeypatch):
    # a mark that is only in kh.yaml cannot be read, so no dataset text is shown (fail closed)
    client, state, _ = setup

    def bad() -> KhConfig:
        raise ConfigError("config: broken")

    state["load"] = bad
    monkeypatch.setattr(stats, "dataset_catalog", _two_datasets())
    body = client.get("/api/datasets").json()
    for d in body["datasets"]:
        assert (d["title"], d["description"], d["columns"][0]["label"]) == ("(local only)",) * 3
        assert d["columns"][0]["name"] == "c" and d["rows_estimate"] == 1
    assert body["audience_options"] == []


def test_datasets_mask_a_group_marked_only_in_kh_yaml(setup, monkeypatch):
    client, state, _ = setup
    cfg = _config()
    cfg.groups["ops"] = cfg.groups["ops"].model_copy(update={"local_only": True})
    state["load"] = lambda: cfg
    monkeypatch.setattr(stats, "dataset_catalog", _two_datasets())
    body = client.get("/api/datasets").json()
    a, b = body["datasets"]
    assert (a["title"], a["description"], a["columns"][0]["label"]) == ("(local only)",) * 3
    assert (b["title"], b["description"], b["columns"][0]["label"]) == ("T", "D", "L")
    # a local-only group is not offered as an audience of a public dataset
    assert body["audience_options"] == ["all"]


def test_rendition_keeps_picture_fingerprints_outside_local_only_groups():
    """merge-main-2: ``described_images`` is dropped for a local-only group only."""
    from knowledge_hub.panel import api_read

    quality = {"metrics": {"enrichment": {"described": 1}, "described_images": ["d" * 64]}}
    row = ("r", "d", "T", "all", "passed", "application/pdf", None, None, quality, {}, {}, None)
    assert api_read._rendition(row, frozenset({"secret"}))["metrics"]["described_images"] == ["d" * 64]
    masked = api_read._rendition((*row[:3], "secret", *row[4:]), frozenset({"secret"}))
    assert masked["metrics"] == {"enrichment": {"described": 1}}


# ---- profiles, stages, queue and candidates (plan 163) ----


def test_checks_keep_codes_and_numbers_only():
    checks, open_count = api_read._checks(
        [
            {"check": "derived_coverage", "outcome": "pass", "reason": None, "locators": []},
            {"check": "text_agreement", "outcome": "fail", "reason": "Total 4,500 EUR", "locators": [{}, {}]},
            {"check": "cross_recognition", "outcome": "not_run"},
            "not a check",
        ]
    )
    assert open_count == 1
    assert checks[1] == {"check": "text_agreement", "outcome": "fail", "reason": None, "locators": 2}
    assert [c["check"] for c in checks] == ["derived_coverage", "text_agreement", "cross_recognition"]


def test_codes_and_page_outcomes_drop_free_text():
    assert api_read._codes(["table_uncertain", "A sentence of the document", 3]) == ["table_uncertain"]
    assert api_read._codes("not a list") == []
    pages = [{"outcome": "ok"}, {"outcome": "ok"}, {"state": "failed"}, {"outcome": "Some text"}, "x"]
    assert api_read._page_outcomes(pages) == {"ok": 2, "failed": 1, "unknown": 2}


def test_new_routes_answer_and_validate(setup, monkeypatch):
    from knowledge_hub.api import admin_models as a

    client, _, _ = setup
    doc = "11111111-1111-1111-1111-111111111111"

    async def load_profiles(pool):
        return {"profiles": [], "catalog": None, "catalog_updated_at": None}

    async def document_stages(pool, document, local):
        return {"document": f"doc:{document}", "title": "T", "group": "all", "active_rendition": None,
                "renditions": []}

    async def queue_state(pool, state, limit, before, local):
        assert (state, limit) == ("queued", 5)
        return {
            "control": {
                "admission": "on", "paused": False, "draining": False, "drained": False,
                "converter_child": "none", "upstream_unconfirmed": 0, "upstream_last": None,
                "upstream_acknowledged_at": None, "upstream_acknowledged_by": None, "note": "",
                "waiting": 0, "running": 0, "oldest_wait_seconds": 0, "not_queued": 0, "counts": {},
                "sentence": "s",
            },
            "items": [], "next": None,
        }

    async def list_candidates(pool, limit, before, local):
        return {"items": [], "next": None}

    for name, fn in (("load_profiles", load_profiles), ("document_stages", document_stages),
                     ("queue_state", queue_state), ("list_candidates", list_candidates)):
        monkeypatch.setattr(api_read, name, fn)
    assert a.ProfileList.model_validate(client.get("/api/profiles").json())
    assert a.DocumentStages.model_validate(client.get(f"/api/documents/{doc}/stages").json()).title == "T"
    assert a.QueueAnswer.model_validate(client.get("/api/enhancement/queue?state=queued&limit=5").json())
    assert a.CandidatePage.model_validate(client.get("/api/candidates").json()).items == []


def test_new_routes_refuse_bad_input(setup, monkeypatch):
    client, _, _ = setup

    async def no_stages(pool, document, local):
        return None

    monkeypatch.setattr(api_read, "document_stages", no_stages)
    assert client.get("/api/documents/not-an-id/stages").status_code == 404
    assert client.get("/api/documents/11111111-1111-1111-1111-111111111111/stages").status_code == 404
    assert client.get("/api/enhancement/queue?state=bogus").status_code == 400
    assert client.get("/api/enhancement/queue?limit=0").status_code == 400
    assert client.get("/api/candidates?before=garbage").status_code == 400


def test_new_routes_are_reads_only(setup):
    client, _, _ = setup
    for path in ("/api/profiles", "/api/enhancement/queue", "/api/candidates",
                 "/api/documents/11111111-1111-1111-1111-111111111111/stages"):
        assert client.post(path).status_code in (403, 405), path


def test_the_panel_has_no_converter_address():
    import dataclasses
    import inspect

    from knowledge_hub.panel.context import PanelContext
    from knowledge_hub.panel.settings import PanelSettings

    fields = set(PanelSettings.model_fields) | {f.name for f in dataclasses.fields(PanelContext)}
    banned = ("converter", "enhancement", "stage", "docling")
    assert not [f for f in fields if any(w in f.lower() for w in banned)]
    source = inspect.getsource(api_read)
    assert "StageClient" not in source and "converter_url" not in source
