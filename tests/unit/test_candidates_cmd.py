"""``kh candidates``: the command line, the pure parts of the service and the SQL of an evaluation."""

from __future__ import annotations

import argparse
import re
import uuid

import pytest

from knowledge_hub.admin import candidates_cmd
from knowledge_hub.admin.cli import COMMAND_MODULES
from knowledge_hub.candidates import service
from knowledge_hub.config import GroupConfig, KhConfig
from knowledge_hub.directory.model import Membership
from knowledge_hub.search.sql import SearchFilters, build_search_query
from knowledge_hub.settings import Settings

pytestmark = pytest.mark.unit

FILTERS = SearchFilters(query="zebra", query_vector=None, embedding_model="m", authorities=["authoritative"])
BUILD = str(uuid.uuid4())


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="kh")
    candidates_cmd.register(p.add_subparsers(dest="command", required=True))
    return p


def config() -> KhConfig:
    return KhConfig(
        people={"pat": "pat@example.test"},
        groups={
            "all": GroupConfig(members=["pat"], approvers=["pat"]),
            "loc": GroupConfig(members=["pat"], approvers=["pat"], local_only=True)},
        admins=["root@example.test"],
    )


# --------------------------------------------------------------------------- SQL


def test_every_staged_row_of_a_candidate_search_is_filtered_on_the_named_builds():
    """The row policy checks the visibility once per staged row, so no read of kh.staged_chunks may run
    without ``build_id = ANY(builds)``."""
    sql, params = build_search_query(FILTERS, [BUILD])
    reads = [m.start() for m in re.finditer(r"kh\.staged_chunks", sql)]
    assert len(reads) == 2
    for start in reads:
        statement = sql[start:].split("UNION ALL")[0].split("\n)")[0]
        assert "build_id = ANY(%(builds)s::uuid[])" in statement
    assert params["builds"] == [BUILD]


def test_the_normal_search_names_only_the_active_chunks():
    sql, params = build_search_query(FILTERS)
    assert "staged_chunks" not in sql and "builds" not in params


# --------------------------------------------------------------------------- command line


def test_the_module_is_registered():
    assert "candidates_cmd" in COMMAND_MODULES
    from knowledge_hub import cli

    assert '"enhancement", "candidates"' in open(cli.__file__).read()  # the admin_commands of kh


def test_the_actions_parse_and_grant_needs_an_administrator_and_hours():
    b = str(uuid.uuid4())
    got = parser().parse_args(["candidates", "grant", "--build", b, "--email", "a@b.c", "--hours", "3",
                               "--by", "root@example.test", "--json"])
    assert (got.build, got.hours, got.json) == (uuid.UUID(b), 3, True)
    with pytest.raises(SystemExit):
        parser().parse_args(["candidates", "grant", "--build", b, "--email", "a@b.c", "--by", "x@y.z"])
    with pytest.raises(SystemExit):
        parser().parse_args(["candidates", "grant", "--build", "nope", "--email", "a@b.c", "--hours", "1",
                             "--by", "x@y.z"])
    s = parser().parse_args(["candidates", "search", "--as", "pat@example.test", "--build", b, "--build", b,
                             "--by", "root@example.test", "zebra"])
    assert (s.as_, s.query, len(s.build)) == ("pat@example.test", "zebra", 2)
    c = parser().parse_args(["candidates", "compare", b, "--as", "pat@example.test", "--by", "r@e.t"])
    assert c.rendition == uuid.UUID(b)


def test_only_an_administrator_may_grant_search_or_compare(tmp_path):
    args = argparse.Namespace(by="pat@example.test")
    with pytest.raises(candidates_cmd.CandidatesError):
        candidates_cmd._admin(config(), args)
    assert candidates_cmd._admin(config(), argparse.Namespace(by="ROOT@example.test")) == "root@example.test"


def test_a_grant_longer_than_168_hours_is_refused_before_any_connection(tmp_path, monkeypatch, capsys):
    path = tmp_path / "kh.yaml"
    path.write_text("people: {root: root@example.test}\ngroups: {}\nadmins: [root@example.test]\n")
    monkeypatch.setattr(candidates_cmd, "load_settings", lambda: Settings())
    args = parser().parse_args(["candidates", "grant", "--build", BUILD, "--email", "a@b.c", "--hours", "169",
                                "--by", "root@example.test", "--config", str(path)])
    assert args.func(args) == 2
    assert "168" in capsys.readouterr().out


# --------------------------------------------------------------------------- the service


def test_groups_and_zone_come_from_the_person_and_the_process_never_from_an_argument():
    base, present = Settings(), Membership.from_config(config())
    public = service.person_caller(
        config(), base.model_copy(update={"trust_zone": "public"}), " PAT@example.test ", present)
    local = service.person_caller(
        config(), base.model_copy(update={"trust_zone": "local"}), "pat@example.test", present)
    assert (public.sub, public.principal_type, public.zone) == (
        "u:pat@example.test", "claude_client", "public")
    assert public.audiences == frozenset({"all"}) and local.audiences == frozenset({"all", "loc"})


@pytest.mark.parametrize(
    "address", ["admin:root@example.test", "key:wf-all", "stranger@example.test", "", "pat"]
)
def test_no_hub_key_administrator_or_stranger_is_a_person(address):
    with pytest.raises(service.EvaluationRefused):
        service.person_caller(config(), Settings(), address, Membership.from_config(config()))


def test_differences_by_section_name_numbers_and_never_copy_text():
    active = {"Fees": ["fee 10.5 and 7"], "Gone": ["only 3"], "Same": ["x"]}
    cand = {"Fees": ["fee 10.9 and 7"], "New": ["added 42"], "Same": ["x"]}
    got = {d["section"]: d for d in service.diff_sections(active, cand)}
    assert got["Fees"]["status"] == "changed"
    assert (got["Fees"]["numbers_only_active"], got["Fees"]["numbers_only_candidate"]) == (["10.5"], ["10.9"])
    assert (got["Gone"]["status"], got["New"]["status"], got["Same"]["status"]) == (
        "only_active", "only_candidate", "same")
    assert "fee" not in str(got)
