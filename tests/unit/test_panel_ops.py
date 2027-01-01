import argparse
import importlib
import json
from pathlib import Path

import pytest

from knowledge_hub.admin.cli import COMMAND_MODULES
from knowledge_hub.panel import ops
from knowledge_hub.panel.ops import OPS, PREVIEWABLE_OPS, OpError, argv, validate

pytestmark = pytest.mark.unit

CFG = "--config=/etc/kh.yaml"
SHA = "a" * 64
IFSHA = f"--if-sha256={SHA}"

MOVE_ID = "rec:0a1b2c3d-0000-4000-8000-0123456789ab"

# (op, args, dry_run, sha, expected argv)
EXAMPLES = [
    (
        "label.add",
        {"name": "ops", "description": "Operations"},
        False,
        None,
        ["label", "add", CFG, "--description=Operations", "--", "ops"],
    ),
    (
        "label.describe",
        {"name": "ops", "description": "New text"},
        True,
        SHA,
        ["label", "rename", CFG, "--dry-run", IFSHA, "--", "ops", "New text"],
    ),
    ("label.archive", {"name": "ops"}, False, None, ["label", "archive", CFG, "--", "ops"]),
    ("label.unarchive", {"name": "ops"}, False, SHA, ["label", "unarchive", CFG, IFSHA, "--", "ops"]),
    ("label.remove", {"name": "ops"}, True, None, ["label", "remove", CFG, "--dry-run", "--", "ops"]),
    (
        "person.add",
        {"login": "alice", "email": "Alice@Example.com"},
        False,
        None,
        ["person", "add", CFG, "--", "alice", "Alice@Example.com"],
    ),
    (
        "person.remove",
        {"login": "alice", "from_groups": True},
        False,
        None,
        ["person", "remove", CFG, "--from-groups", "--", "alice"],
    ),
    (
        "person.remove",
        {"login": "alice", "from_groups": False},
        False,
        None,
        ["person", "remove", CFG, "--", "alice"],
    ),
    (
        "group.add",
        {"name": "eng", "members": ["a", "b"], "approvers": ["a"]},
        False,
        None,
        ["group", "add", CFG, "--members=a,b", "--approvers=a", "--", "eng"],
    ),
    ("group.archive", {"name": "eng"}, False, None, ["group", "archive", CFG, "--", "eng"]),
    ("group.unarchive", {"name": "eng"}, False, None, ["group", "unarchive", CFG, "--", "eng"]),
    (
        "group.remove",
        {"name": "eng", "confirm": True},
        False,
        None,
        ["group", "remove", CFG, "--yes", "--", "eng"],
    ),
    (
        "group.remove",
        {"name": "eng", "confirm": False},
        True,
        None,
        ["group", "remove", CFG, "--dry-run", "--", "eng"],
    ),
    (
        "member.add",
        {"group": "eng", "login": "bob"},
        False,
        None,
        ["group", "member", "add", CFG, "--", "eng", "bob"],
    ),
    (
        "member.remove",
        {"group": "eng", "login": "bob", "with_approver": True},
        False,
        None,
        ["group", "member", "remove", CFG, "--with-approver", "--", "eng", "bob"],
    ),
    (
        "approver.add",
        {"group": "eng", "login": "bob"},
        False,
        None,
        ["group", "approver", "add", CFG, "--", "eng", "bob"],
    ),
    (
        "approver.remove",
        {"group": "eng", "login": "bob"},
        False,
        None,
        ["group", "approver", "remove", CFG, "--", "eng", "bob"],
    ),
    ("health.setup_plan", {}, False, None, ["setup", "plan", CFG]),
    ("health.index_check", {}, False, None, ["check"]),
    ("documents.reindex", {}, False, None, ["reindex"]),
    (
        "documents.reprocess",
        {"content_type": "application/pdf", "limit": 7},
        True,
        None,
        ["reprocess", "--config=/etc/kh.yaml", "--dry-run", "--content-type=application/pdf", "--limit=7"],
    ),
    ("key.revoke", {"id": "abcdefghij", "confirm": True}, False, None, ["key", "revoke", "--", "abcdefghij"]),
    (
        "item.move",
        {"id": MOVE_ID, "from_group": "mgmt", "to_group": "all"},
        False,
        None,
        ["move", CFG, "--from=mgmt", "--to=all", "--by=a@b.test", "--", MOVE_ID],
    ),
]

INPROC = [
    ("jobs.retry", {}),
    ("jobs.retry", {"ids": [1, 2]}),
    ("jobs.reclaim", {}),
    ("embeddings.requeue", {}),
    ("profiles.validate", {}),
]


BY_ = "--by=a@b.test"
FULL_COLUMN = {
    "dataset": "deals", "column": "stage", "type": "choice", "label": "Stage", "choices": ["a", "b"],
    "ref": "accounts", "source_name": "Stage__c", "filterable": True, "embed": True,
    "sensitive": True, "indexed": True,
}
DATASET_EXAMPLES = [
    (
        "dataset.create",
        {"dataset": "deals", "title": "Deals", "audiences": ["all", "mgmt"]},
        ["dataset", "create", CFG, "--title=Deals", "--audiences=all,mgmt", BY_, "--", "deals"],
    ),
    (
        "dataset.create",
        {"dataset": "deals", "title": "-x", "audiences": ["all"], "description": "d"},
        ["dataset", "create", CFG, "--title=-x", "--audiences=all", "--description=d", BY_, "--", "deals"],
    ),
    (
        "dataset.add_column",
        {"dataset": "deals", "column": "amount", "type": "number"},
        ["dataset", "add-column", CFG, "--type=number", BY_, "--", "deals", "amount"],
    ),
    (
        "dataset.add_column",
        FULL_COLUMN,
        [
            "dataset", "add-column", CFG, "--type=choice", "--label=Stage", "--choices=a,b",
            "--ref=accounts", "--source-name=Stage__c", "--filterable", "--embed", "--sensitive",
            "--indexed", BY_, "--", "deals", "stage",
        ],
    ),
    (
        "dataset.rename_column",
        {"dataset": "deals", "column": "a", "new_name": "b"},
        ["dataset", "rename-column", CFG, BY_, "--", "deals", "a", "b"],
    ),
    (
        "dataset.drop_column",
        {"dataset": "deals", "column": "a", "confirm": True},
        ["dataset", "drop-column", CFG, "--yes", BY_, "--", "deals", "a"],
    ),
    (
        "dataset.drop_column",
        {"dataset": "deals", "column": "a", "confirm": False},
        ["dataset", "drop-column", CFG, BY_, "--", "deals", "a"],
    ),
    (
        "dataset.set_flags",
        {"dataset": "deals", "column": "a", "filterable": True, "embed": False},
        ["dataset", "set-flags", CFG, "--filterable", "--no-embed", BY_, "--", "deals", "a"],
    ),
    (
        "dataset.set_flags",
        {
            "dataset": "deals", "column": "a", "filterable": False, "embed": True, "sensitive": False,
            "indexed": True, "label": "L", "source_name": "S",
        },
        [
            "dataset", "set-flags", CFG, "--no-filterable", "--embed", "--no-sensitive", "--indexed",
            "--label=L", "--source-name=S", BY_, "--", "deals", "a",
        ],
    ),
    (
        "dataset.set_choices",
        {"dataset": "deals", "column": "stage", "choices": ["x", "y"]},
        ["dataset", "set-choices", CFG, BY_, "--", "deals", "stage", "x,y"],
    ),
    ("dataset.set", {"dataset": "deals"}, ["dataset", "set", CFG, BY_, "--", "deals"]),
    (
        "dataset.set",
        {
            "dataset": "deals", "title": "T", "description": "D", "title_column": "name",
            "audiences": ["all"], "max_outdated_percent": 5, "history": True, "confirm": True,
        },
        [
            "dataset", "set", CFG, "--title=T", "--description=D", "--title-column=name",
            "--audiences=all", "--max-outdated-percent=5", "--history", "--yes", BY_, "--", "deals",
        ],
    ),
    (
        "dataset.set",
        {"dataset": "deals", "history": False, "title_column": ""},
        ["dataset", "set", CFG, "--title-column=", "--no-history", BY_, "--", "deals"],
    ),
]

DATASET_REFUSALS = [
    ("dataset.create", {"dataset": "Bad", "title": "T", "audiences": ["all"]}),
    ("dataset.create", {"dataset": "-x", "title": "T", "audiences": ["all"]}),
    ("dataset.create", {"dataset": "deals", "title": "T", "audiences": []}),
    ("dataset.create", {"dataset": "deals", "title": "T", "audiences": ["owners"]}),
    ("dataset.create", {"dataset": "deals", "title": "", "audiences": ["all"]}),
    ("dataset.create", {"dataset": "deals", "title": "a\nb", "audiences": ["all"]}),
    ("dataset.add_column", {"dataset": "deals", "column": "a", "type": "json"}),
    ("dataset.add_column", {"dataset": "deals", "column": "A", "type": "text"}),
    ("dataset.add_column", {"dataset": "deals", "column": "a", "type": "text", "filterable": "yes"}),
    ("dataset.add_column", {"dataset": "deals", "column": "a", "type": "choice", "choices": []}),
    ("dataset.add_column", {"dataset": "deals", "column": "a", "type": "choice", "choices": ["a,b"]}),
    ("dataset.add_column", {"dataset": "deals", "column": "a", "type": "choice",
                            "choices": [f"c{i}" for i in range(51)]}),
    ("dataset.add_column", {"dataset": "deals", "column": "a", "type": "ref", "ref": "Bad"}),
    ("dataset.add_column", {"dataset": "deals", "column": "a", "type": "text", "x": 1}),
    ("dataset.rename_column", {"dataset": "deals", "column": "a", "new_name": "--x"}),
    ("dataset.drop_column", {"dataset": "deals", "column": "a"}),
    ("dataset.drop_column", {"dataset": "deals", "column": "a", "confirm": "yes"}),
    ("dataset.set_flags", {"dataset": "deals", "column": "a", "embed": 1}),
    ("dataset.set_choices", {"dataset": "deals", "column": "a", "choices": "a,b"}),
    ("dataset.set", {"dataset": "deals", "declassify": True}),  # the panel cannot declassify
    ("dataset.set", {"dataset": "deals", "max_outdated_percent": 101}),
    ("dataset.set", {"dataset": "deals", "max_outdated_percent": True}),
    ("dataset.set", {"dataset": "deals", "max_outdated_percent": -1}),
    ("dataset.set", {"dataset": "deals", "title_column": "Bad"}),
    ("dataset.set", {"dataset": "deals", "audiences": []}),
    ("dataset.set", {"dataset": "deals", "history": "on"}),
]


@pytest.mark.parametrize(("op", "args", "expected"), DATASET_EXAMPLES)
def test_dataset_op_argv(op, args, expected):
    valid = validate(op, args, False, None)
    assert not valid.op.is_config_op and valid.op.needs_by
    assert argv(valid, "/etc/kh.yaml", "a@b.test") == [
        "--config=/etc/kh.yaml" if t == CFG else t for t in expected
    ]


@pytest.mark.parametrize(("op", "args"), DATASET_REFUSALS)
def test_dataset_op_refusals(op, args):
    with pytest.raises(OpError):
        validate(op, args, False, None)


def test_dataset_ops_refuse_dry_run_and_sha():
    with pytest.raises(OpError):
        validate("dataset.set", {"dataset": "deals"}, True, None)
    with pytest.raises(OpError):
        validate("dataset.set", {"dataset": "deals"}, False, SHA)


def test_dataset_ops_need_the_signed_in_email():
    with pytest.raises(OpError):
        argv(validate("dataset.set", {"dataset": "deals"}, False, None), "/etc/kh.yaml")


@pytest.mark.parametrize(("op", "args", "expected"), DATASET_EXAMPLES)
def test_dataset_argv_parses_with_the_dataset_parser(op, args, expected):
    from knowledge_hub.datasets.cli import build_parser

    out = argv(validate(op, args, False, None), "/etc/kh.yaml", "a@b.test")
    assert out[0] == "dataset"
    ns = build_parser().parse_args(out[1:])
    assert ns.by == "a@b.test"
    assert str(ns.config) == "/etc/kh.yaml"


def test_ops_table_has_34_operations():
    assert len(OPS) == 34 + len(P33B)


def test_repo_rebuild_is_unknown():
    for op in ("repo.rebuild", "repo.add", "repo.set", "repo.remove"):
        with pytest.raises(OpError, match="unknown operation"):
            validate(op, {}, False, None)


def test_every_op_has_an_example():
    covered = {e[0] for e in EXAMPLES} | {e[0] for e in INPROC} | {e[0] for e in DATASET_EXAMPLES}
    covered |= set(LIFECYCLE) | {e[0] for e in P33B_EXAMPLES}  # argv and refusals: sections below
    assert covered == set(OPS)


@pytest.mark.parametrize(("op", "args", "dry", "sha", "expected"), EXAMPLES)
def test_valid_example_argv(op, args, dry, sha, expected):
    valid = validate(op, args, dry, sha)
    assert valid.name == op
    assert valid.args == args
    assert argv(valid, "/etc/kh.yaml", "a@b.test") == expected


@pytest.mark.parametrize(("op", "args"), INPROC)
def test_inproc_ops_validate_and_have_no_argv(op, args):
    valid = validate(op, args, False, None)
    assert valid.kind == "inproc"
    with pytest.raises(OpError):
        argv(valid, "/etc/kh.yaml")


GOOD = {"name": "ops", "description": "d"}
REFUSALS = [
    # unknown op
    ("nope", {}, False, None),
    ("", {}, False, None),
    (None, {}, False, None),
    (5, {}, False, None),
    # args shape
    ("label.archive", None, False, None),
    ("label.archive", [], False, None),
    ("label.archive", "ops", False, None),
    ("label.archive", {}, False, None),
    ("label.archive", {"name": "ops", "x": 1}, False, None),
    ("label.add", {"name": "ops"}, False, None),
    ("label.add", {"name": "ops", "description": "d", "dry_run": True}, False, None),
    ("health.index_check", {"x": 1}, False, None),
    ("documents.reindex", {"x": 1}, False, None),
    ("jobs.reclaim", {"ids": [1]}, False, None),
    # wrong types
    ("label.archive", {"name": 5}, False, None),
    ("label.archive", {"name": None}, False, None),
    ("label.archive", {"name": ["ops"]}, False, None),
    ("person.remove", {"login": "a", "from_groups": "yes"}, False, None),
    ("person.remove", {"login": "a", "from_groups": 1}, False, None),
    ("group.remove", {"name": "eng", "confirm": None}, False, None),
    ("group.add", {"name": "eng", "members": "a,b", "approvers": []}, False, None),
    ("group.add", {"name": "eng", "members": [1], "approvers": []}, False, None),
    ("jobs.retry", {"ids": "1"}, False, None),
    ("jobs.retry", {"ids": [True]}, False, None),
    ("jobs.retry", {"ids": ["1"]}, False, None),
    ("label.add", {"name": "ops", "description": 5}, False, None),
    # values failing their rules
    ("label.archive", {"name": "-x"}, False, None),
    ("label.archive", {"name": "--config=/x"}, False, None),
    ("label.archive", {"name": "has space"}, False, None),
    ("label.archive", {"name": "UPPER"}, False, None),
    ("label.archive", {"name": "a\nb"}, False, None),
    ("label.archive", {"name": "a" * 64}, False, None),
    ("label.archive", {"name": ""}, False, None),
    ("person.add", {"login": "-alice", "email": "a@b"}, False, None),
    ("person.add", {"login": "alice", "email": "no-at"}, False, None),
    ("person.add", {"login": "alice", "email": "a@b@c"}, False, None),
    ("person.add", {"login": "alice", "email": "@b"}, False, None),
    ("person.add", {"login": "alice", "email": "a@"}, False, None),
    ("person.add", {"login": "alice", "email": "a b@c"}, False, None),
    ("person.add", {"login": "alice", "email": "a" * 250 + "@b.com"}, False, None),
    ("label.add", {"name": "ops", "description": "x" * 201}, False, None),
    ("label.add", {"name": "ops", "description": "a\nb"}, False, None),
    ("label.add", {"name": "ops", "description": "a\x00b"}, False, None),
    ("label.describe", {"name": "ops", "description": "tab\there"}, False, None),
    ("group.add", {"name": "owners", "members": [], "approvers": []}, False, None),
    ("group.add", {"name": "eng-approve", "members": [], "approvers": []}, False, None),
    ("group.add", {"name": "eng", "members": ["-a"], "approvers": []}, False, None),
    ("group.add", {"name": "eng", "members": ["a"] * 51, "approvers": []}, False, None),
    ("group.archive", {"name": "owners"}, False, None),
    ("member.add", {"group": "-g", "login": "bob"}, False, None),
    ("member.add", {"group": "eng", "login": "b ob"}, False, None),
    ("jobs.retry", {"ids": [0]}, False, None),
    ("jobs.retry", {"ids": [-1]}, False, None),
    ("jobs.retry", {"ids": list(range(1, 102))}, False, None),
    ("jobs.retry", {"ids": []}, False, None),
    # dry_run
    ("jobs.retry", {}, True, None),
    ("jobs.retry", {"ids": [1]}, True, None),
    ("jobs.reclaim", {}, True, None),
    ("embeddings.requeue", {}, True, None),
    ("health.setup_plan", {}, True, None),
    ("health.index_check", {}, True, None),
    ("documents.reindex", {}, True, None),
    ("label.archive", {"name": "ops"}, "true", None),
    ("label.archive", {"name": "ops"}, 1, None),
    ("label.archive", {"name": "ops"}, None, None),
    # config_sha256
    ("label.archive", {"name": "ops"}, False, "A" * 64),
    ("label.archive", {"name": "ops"}, False, "a" * 63),
    ("label.archive", {"name": "ops"}, False, "a" * 65),
    ("label.archive", {"name": "ops"}, False, "g" * 64),
    ("label.archive", {"name": "ops"}, False, 5),
    ("label.archive", {"name": "ops"}, False, ""),
    ("jobs.reclaim", {}, False, SHA),
    ("health.setup_plan", {}, False, SHA),
    ("health.index_check", {}, False, SHA),
    ("documents.reindex", {}, False, SHA),
]


def test_refusal_table_is_large_enough():
    assert len(REFUSALS) >= 40


@pytest.mark.parametrize(("op", "args", "dry", "sha"), REFUSALS)
def test_refusals(op, args, dry, sha):
    with pytest.raises(OpError) as exc:
        validate(op, args, dry, sha)
    assert exc.value.reason


def test_boundaries_are_accepted():
    validate("label.add", {"name": "ops", "description": "x" * 200}, False, None)
    validate("label.add", {"name": "ops", "description": ""}, False, None)
    validate("group.add", {"name": "eng", "members": ["a"] * 50, "approvers": []}, False, None)
    validate("jobs.retry", {"ids": list(range(1, 101))}, False, None)
    validate("person.add", {"login": "a", "email": "a@" + "b" * 250}, False, None)
    assert OpError("why").reason == "why"


# ---- round trip through the real admin parser ----


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="kh")
    sub = p.add_subparsers(dest="command", required=True)
    for name in COMMAND_MODULES:
        importlib.import_module(f"knowledge_hub.admin.{name}").register(sub)
    return p


def split(text):
    return [t for t in text.split(",") if t]


def parsed(op, ns):
    """The namespace as the validated args of ``op``."""
    if op in ("label.add", "label.describe"):
        return {"name": ns.name, "description": ns.description if op == "label.add" else ns.text}
    if op.startswith("label."):
        return {"name": ns.name}
    if op == "person.add":
        return {"login": ns.login, "email": ns.email}
    if op == "person.remove":
        return {"login": ns.login, "from_groups": ns.from_groups}
    if op == "group.add":
        return {"name": ns.name, "members": split(ns.members), "approvers": split(ns.approvers)}
    if op == "group.remove":
        return {"name": ns.name, "confirm": ns.yes}
    if op.startswith("group."):
        return {"name": ns.name}
    if op == "member.remove":
        return {"group": ns.group, "login": ns.login, "with_approver": ns.with_approver}
    if op in ("member.add", "approver.add", "approver.remove"):
        return {"group": ns.group, "login": ns.login}
    raise AssertionError(op)


NOT_CONFIG_PREFIXES = ("health.", "item.", "documents.", "key.")
HOSTILE = [
    ("person.add", {"login": "alice", "email": "--config=/x@y"}),
    ("person.add", {"login": "alice", "email": "-x@y"}),
    ("label.add", {"name": "ops", "description": "-x"}),
    ("label.add", {"name": "ops", "description": "--config=/x"}),
    ("label.add", {"name": "ops", "description": "--"}),
    ("label.describe", {"name": "ops", "description": "-x"}),
    ("label.describe", {"name": "ops", "description": "--dry-run"}),
]


@pytest.mark.parametrize(
    ("op", "args", "dry", "sha"),
    [(e[0], e[1], e[2], e[3]) for e in EXAMPLES if not e[0].startswith(NOT_CONFIG_PREFIXES)]
    + [(op, args, True, SHA) for op, args in HOSTILE]
    + [(op, args, False, None) for op, args in HOSTILE],
)
def test_argv_round_trips_through_the_real_parser(op, args, dry, sha):
    valid = validate(op, args, dry, sha)
    ns = parser().parse_args(argv(valid, "/etc/kh.yaml"))
    assert parsed(op, ns) == valid.args
    assert str(ns.config) == "/etc/kh.yaml"
    assert ns.dry_run is dry
    assert ns.if_sha256 == sha
    assert ns.no_apply is False


def test_every_config_op_is_round_tripped():
    cli_ops = {n for n, o in OPS.items() if o.is_config_op}
    assert cli_ops == {e[0] for e in EXAMPLES if not e[0].startswith(NOT_CONFIG_PREFIXES)}


def test_ops_module_exports():
    assert ops.OPS is OPS


# ---- item.move ----

MOVE_ARGS = {"id": MOVE_ID, "from_group": "mgmt", "to_group": "all"}


def test_item_move_round_trips_through_the_real_parser():
    valid = validate("item.move", MOVE_ARGS, False, None)
    ns = parser().parse_args(argv(valid, "/etc/kh.yaml", "a@b.test"))
    assert ns.id == MOVE_ID
    assert ns.from_group == "mgmt"
    assert ns.to_group == "all"
    assert ns.by == "a@b.test"
    assert str(ns.config) == "/etc/kh.yaml"


def test_item_move_is_not_a_config_op():
    assert OPS["item.move"].is_config_op is False
    assert OPS["item.move"].needs_by is True


def test_item_move_refuses_by_in_args():
    with pytest.raises(OpError, match="unexpected argument: by"):
        validate("item.move", {**MOVE_ARGS, "by": "x@y.test"}, False, None)


def test_item_move_refuses_dry_run_and_config_sha256():
    with pytest.raises(OpError, match="dry_run is not available"):
        validate("item.move", MOVE_ARGS, True, None)
    with pytest.raises(OpError, match="config_sha256 is not available"):
        validate("item.move", MOVE_ARGS, False, SHA)


def test_item_move_refuses_a_bad_id():
    with pytest.raises(OpError, match="item id is not valid"):
        validate("item.move", {**MOVE_ARGS, "id": "rec:x"}, False, None)


def test_item_move_needs_the_signed_in_email():
    valid = validate("item.move", MOVE_ARGS, False, None)
    with pytest.raises(OpError, match="signed-in email is missing"):
        argv(valid, "/c.yaml")
    assert argv(valid, "/c.yaml", "a@b.test") == [
        "move",
        "--config=/c.yaml",
        "--from=mgmt",
        "--to=all",
        "--by=a@b.test",
        "--",
        MOVE_ID,
    ]


# ---- documents.reprocess and key.revoke (plan 115, 3.14) ----

DOC_ID = "doc:11111111-2222-3333-4444-555555555555"


def test_reprocess_one_document_and_its_argv():
    valid = validate("documents.reprocess", {"doc": DOC_ID, "limit": 5, "retry_failed": True}, False, None)
    assert OPS["documents.reprocess"].is_config_op is False
    assert argv(valid, "/c.yaml") == [
        "reprocess", "--config=/c.yaml", f"--doc={DOC_ID}", "--retry-failed", "--limit=5",
    ]


def test_reprocess_preview_is_the_native_dry_run():
    valid = validate("documents.reprocess", {"all": True}, True, None)
    assert argv(valid, "/c.yaml") == ["reprocess", "--config=/c.yaml", "--dry-run", "--all"]


def test_reprocess_content_type_must_be_processed():
    valid = validate("documents.reprocess", {"content_type": "application/pdf"}, False, None)
    assert "--content-type=application/pdf" in argv(valid, "/c.yaml")
    with pytest.raises(OpError, match="content_type is not valid"):
        validate("documents.reprocess", {"content_type": "text/plain"}, False, None)


@pytest.mark.parametrize(
    "args",
    [
        {},
        {"all": False},
        {"doc": DOC_ID, "all": True},
        {"doc": DOC_ID, "content_type": "application/pdf"},
    ],
)
def test_reprocess_needs_exactly_one_selector(args):
    with pytest.raises(OpError, match="exactly one of doc, content_type or all"):
        validate("documents.reprocess", args, False, None)


@pytest.mark.parametrize(
    ("args", "match"),
    [
        ({"doc": "doc:xyz"}, "document id is not valid"),
        ({"doc": "rec:11111111-2222-3333-4444-555555555555"}, "document id is not valid"),
        ({"all": True, "limit": 0}, "limit must be"),
        ({"all": True, "limit": 10001}, "limit must be"),
        ({"all": True, "limit": True}, "limit must be"),
        ({"all": "yes"}, "value must be true or false"),
        ({"all": True, "dry": True}, "unexpected argument: dry"),
    ],
)
def test_reprocess_refuses_bad_values(args, match):
    with pytest.raises(OpError, match=match):
        validate("documents.reprocess", args, False, None)


def test_reprocess_cancel_queued_stands_alone_and_has_no_preview():
    valid = validate("documents.reprocess", {"cancel_queued": True}, False, None)
    assert argv(valid, "/c.yaml") == ["reprocess", "--config=/c.yaml", "--cancel-queued"]
    with pytest.raises(OpError, match="cancel_queued takes no other argument"):
        validate("documents.reprocess", {"cancel_queued": True, "all": True}, False, None)
    with pytest.raises(OpError, match="dry_run is not available with cancel_queued"):
        validate("documents.reprocess", {"cancel_queued": True}, True, None)


def test_reprocess_takes_no_config_sha256():
    with pytest.raises(OpError, match="config_sha256 is not available"):
        validate("documents.reprocess", {"all": True}, False, SHA)


def test_key_revoke_argv():
    valid = validate("key.revoke", {"id": "abcdefghij", "confirm": True}, False, None)
    assert argv(valid, "/c.yaml") == ["key", "revoke", "--", "abcdefghij"]


@pytest.mark.parametrize(
    "key_id", ["ABCDEFGHIJ", "abcdefghi", "abcdefghijk", "abcdefghi1", "-abcdefghi", "doc:x"]
)
def test_key_revoke_refuses_a_bad_id(key_id):
    with pytest.raises(OpError, match="key id is not valid"):
        validate("key.revoke", {"id": key_id, "confirm": True}, False, None)


def test_key_revoke_is_previewless_and_needs_the_confirm():
    with pytest.raises(OpError, match="dry_run is not available"):
        validate("key.revoke", {"id": "abcdefghij", "confirm": True}, True, None)
    with pytest.raises(OpError, match="confirm must be true"):
        validate("key.revoke", {"id": "abcdefghij", "confirm": False}, False, None)
    with pytest.raises(OpError, match="missing argument: confirm"):
        validate("key.revoke", {"id": "abcdefghij"}, False, None)


def test_previewable_ops_are_the_config_ops_and_native_dry_runs():
    assert PREVIEWABLE_OPS == sorted(n for n, o in OPS.items() if o.is_config_op or o.native_dry_run)
    assert "documents.reprocess" in PREVIEWABLE_OPS and "member.add" in PREVIEWABLE_OPS
    for name in ("dataset.create", "jobs.retry", "key.revoke", "item.move"):
        assert name not in PREVIEWABLE_OPS


def test_the_web_mock_lists_the_same_previewable_ops():
    path = Path(__file__).resolve().parents[2] / "web/src/shared/mocks/admin/previewableOps.json"
    assert json.loads(path.read_text()) == PREVIEWABLE_OPS


DATASET_NAME_MESSAGE = (
    "dataset name is not valid: use lower case letters, digits and single underscores, "
    "start with a letter, do not end with an underscore, at most 40 characters"
)


@pytest.mark.parametrize("name", ["a-b", "a__b", "a_", "1a", "A", "", "a" * 41])
def test_dataset_name_refused_with_the_rule(name):
    with pytest.raises(OpError) as err:
        validate("dataset.create", {"dataset": name, "title": "T", "audiences": ["all"]}, False, None)
    assert str(err.value) == DATASET_NAME_MESSAGE


@pytest.mark.parametrize("name", ["a", "a_b", "a1", "a" * 40])
def test_dataset_name_accepted(name):
    validate("dataset.create", {"dataset": name, "title": "T", "audiences": ["all"]}, False, None)


@pytest.mark.parametrize("title", ["", "x" * 201, "a\nb"])
def test_dataset_title_refused_with_the_rule(title):
    with pytest.raises(OpError) as err:
        validate("dataset.create", {"dataset": "deals", "title": title, "audiences": ["all"]}, False, None)
    assert str(err.value) == "title must be 1 to 200 characters without control characters"


def test_dataset_description_limit():
    base = {"dataset": "deals", "title": "T", "audiences": ["all"]}
    validate("dataset.create", {**base, "description": "x" * 200}, False, None)
    with pytest.raises(OpError, match="description is longer than 200 characters"):
        validate("dataset.create", {**base, "description": "x" * 201}, False, None)


# ---- plan 157, 3.5: the document operations and dataset delete ----

DOC_A = "doc:" + "a" * 8 + "-aaaa-4aaa-8aaa-" + "a" * 12
DOC_B = "doc:" + "b" * 8 + "-bbbb-4bbb-8bbb-" + "b" * 12
DIGEST = "c" * 64
LIFECYCLE = ("documents.withdraw", "documents.purge", "dataset.delete")


def _lifecycle_args(op):
    return {"dataset": "deals"} if op == "dataset.delete" else {"docs": [DOC_A, DOC_B]}


def test_withdraw_preview_argv():
    v = validate("documents.withdraw", {"docs": [DOC_A, DOC_B]}, True, None)
    assert argv(v, "/etc/kh.yaml", "a@b.test") == [
        "document", "withdraw", "--config=/etc/kh.yaml", "--dry-run", "--by=a@b.test", "--", DOC_A, DOC_B,
    ]


def test_purge_apply_argv_has_confirm():
    v = validate("documents.purge", {"docs": [DOC_A]}, False, None, DIGEST)
    assert argv(v, "/etc/kh.yaml", "a@b.test") == [
        "document", "purge", "--config=/etc/kh.yaml", f"--confirm={DIGEST}", "--by=a@b.test", "--", DOC_A,
    ]


@pytest.mark.parametrize("saved", [False, True])
def test_dataset_delete_argv(saved):
    args = {"dataset": "deals", **({"delete_saved_queries": True} if saved else {})}
    v = validate("dataset.delete", args, False, None, DIGEST)
    assert argv(v, "/etc/kh.yaml", "a@b.test") == [
        "dataset", "delete", "--config=/etc/kh.yaml", f"--confirm={DIGEST}",
        *(["--delete-saved-queries"] if saved else []), "--max-rows=100000", "--by=a@b.test", "--", "deals",
    ]


def test_dataset_delete_preview_keeps_the_row_limit():
    v = validate("dataset.delete", {"dataset": "deals"}, True, None)
    out = argv(v, "/c", "a@b.test")
    assert "--dry-run" in out and "--max-rows=100000" in out
    assert not any(t.startswith("--confirm") for t in out)


@pytest.mark.parametrize("op", LIFECYCLE)
def test_lifecycle_ops_are_previewable_and_need_the_email(op):
    assert op in PREVIEWABLE_OPS
    v = validate(op, _lifecycle_args(op), True, None)
    with pytest.raises(OpError, match="signed-in email is missing"):
        argv(v, "/c", None)


@pytest.mark.parametrize("op", LIFECYCLE)
def test_apply_needs_the_digest(op):
    with pytest.raises(OpError, match="preview_digest is required: preview first"):
        validate(op, _lifecycle_args(op), False, None)
    with pytest.raises(OpError, match="preview_digest is required: preview first"):
        validate(op, _lifecycle_args(op), False, None, None)


@pytest.mark.parametrize("bad", ["", "C" * 64, "c" * 63, "c" * 65, 5, ["c" * 64]])
def test_digest_must_be_64_lower_case_hex(bad):
    with pytest.raises(OpError, match="preview_digest must be 64 lower case hex digits"):
        validate("documents.purge", {"docs": [DOC_A]}, False, None, bad)


@pytest.mark.parametrize("op", LIFECYCLE)
def test_a_preview_refuses_a_digest(op):
    with pytest.raises(OpError, match="preview_digest is not available with a dry run"):
        validate(op, _lifecycle_args(op), True, None, DIGEST)


def test_other_operations_refuse_a_digest():
    with pytest.raises(OpError, match="preview_digest is not available for this operation"):
        validate("label.archive", {"name": "old"}, False, None, DIGEST)
    with pytest.raises(OpError, match="preview_digest is not available for this operation"):
        validate("documents.reprocess", {"all": True}, True, None, DIGEST)
    assert validate("label.archive", {"name": "old"}, False, None, None).preview_digest is None


@pytest.mark.parametrize(
    "docs",
    [[], "doc:x", [DOC_A.upper()], ["doc:123"], [DOC_A, 5], ["rec:" + DOC_A[4:]], [DOC_A] * 41],
)
def test_docs_must_be_one_to_forty_document_ids(docs):
    with pytest.raises(OpError):
        validate("documents.withdraw", {"docs": docs}, True, None)


def test_forty_docs_pass_and_extra_arguments_do_not():
    ids = [f"doc:{i:08x}-0000-4000-8000-000000000000" for i in range(40)]
    assert validate("documents.purge", {"docs": ids}, True, None).args["docs"] == ids
    with pytest.raises(OpError, match="unexpected argument: delete_saved_queries"):
        validate("documents.purge", {"docs": ids, "delete_saved_queries": True}, True, None)
    with pytest.raises(OpError, match="value must be true or false"):
        validate("dataset.delete", {"dataset": "deals", "delete_saved_queries": "yes"}, True, None)
    with pytest.raises(OpError, match="missing argument: docs"):
        validate("documents.withdraw", {}, True, None)


# ---- p33b: profiles, stages, the queue and candidate grants ----

BUILD = "0a1b2c3d-0000-4000-8000-0123456789ab"
ROW = "1a1b2c3d-0000-4000-8000-0123456789ab"
PROFILE = json.dumps({"extends": "native-standard"}, separators=(",", ":"))
P33B = (
    "profile.save", "processing.rederive", "processing.reassess", "processing.reindex",
    "processing.backfill_preview", "processing.backfill_apply", "processing.backfill_revert",
    "enhancement.request", "enhancement.admission", "enhancement.pause", "enhancement.drain",
    "enhancement.resume", "enhancement.cancel", "enhancement.retry", "enhancement.acknowledge_upstream",
    "candidates.grant", "candidates.revoke", "profiles.validate",
)
# (op, args, dry_run, digest, expected argv)
P33B_EXAMPLES = [
    ("profile.save", {"name": "quality", "text": PROFILE}, True, None,
     ["profile", "set", CFG, "--dry-run", "--by=a@b.test", "--", "quality", PROFILE]),
    ("profile.save", {"name": "quality", "text": PROFILE}, False, SHA,
     ["profile", "set", CFG, f"--confirm={SHA}", "--by=a@b.test", "--", "quality", PROFILE]),
    ("processing.rederive", {"all": True}, True, None, ["processing", "rederive", CFG, "--dry-run", "--all"]),
    ("processing.rederive", {"all": True}, False, SHA,
     ["processing", "rederive", CFG, f"--confirm={SHA}", "--all"]),
    ("processing.reassess", {"doc": DOC_A}, False, None,
     ["processing", "reassess", CFG, f"--document={DOC_A}"]),
    ("processing.reindex", {"group": "all", "limit": 5}, True, None,
     ["processing", "reindex", CFG, "--dry-run", "--group=all", "--limit=5"]),
    ("processing.backfill_preview", {}, False, None, ["processing", "backfill", CFG, "--dry-run"]),
    ("processing.backfill_apply", {"confirm": True, "limit": 50}, False, None,
     ["processing", "backfill", CFG, "--apply", "--limit=50"]),
    ("processing.backfill_revert", {"confirm": True}, False, None,
     ["processing", "backfill", CFG, "--revert"]),
    ("enhancement.request", {"doc": DOC_A}, False, None,
     ["enhancement", "request", CFG, "--by=a@b.test", f"--document={DOC_A}"]),
    ("enhancement.admission", {"state": "off"}, False, None,
     ["enhancement", "admission", CFG, "--by=a@b.test", "--", "off"]),
    ("enhancement.pause", {}, False, None, ["enhancement", "pause", CFG, "--by=a@b.test"]),
    ("enhancement.drain", {}, False, None, ["enhancement", "drain", CFG, "--by=a@b.test"]),
    ("enhancement.resume", {}, False, None, ["enhancement", "resume", CFG, "--by=a@b.test"]),
    ("enhancement.cancel", {"enhancement_id": ROW}, False, None,
     ["enhancement", "cancel", CFG, "--by=a@b.test", "--", ROW]),
    ("enhancement.retry", {"enhancement_id": ROW}, False, None,
     ["enhancement", "retry", CFG, "--by=a@b.test", "--", ROW]),
    ("enhancement.acknowledge_upstream", {"note": "looked"}, False, None,
     ["enhancement", "acknowledge-upstream", CFG, "--by=a@b.test", "--note=looked"]),
    ("candidates.grant", {"build": BUILD, "email": "e@x.test", "hours": 24}, False, None,
     ["candidates", "grant", CFG, "--by=a@b.test", f"--build={BUILD}", "--email=e@x.test", "--hours=24"]),
    ("candidates.revoke", {"build": BUILD, "email": "e@x.test"}, False, None,
     ["candidates", "revoke", CFG, "--by=a@b.test", f"--build={BUILD}", "--email=e@x.test"]),
]


@pytest.mark.parametrize(("op", "args", "dry", "digest", "expected"), P33B_EXAMPLES)
def test_p33b_argv_and_the_real_parser(op, args, dry, digest, expected):
    valid = validate(op, args, dry, None, digest)
    out = argv(valid, "/etc/kh.yaml", "a@b.test")
    assert out == ["--config=/etc/kh.yaml" if t == CFG else t for t in expected]
    ns = parser().parse_args(out)
    assert str(ns.config) == "/etc/kh.yaml"
    if valid.op.needs_by:
        assert ns.by == "a@b.test"
    assert getattr(ns, "dry_run", False) is (dry or op == "processing.backfill_preview")
    if digest:
        assert ns.confirm == digest


def test_p33b_operations_are_the_ones_named_and_none_promotes_or_rolls_back():
    assert set(P33B) <= set(OPS)
    for name in OPS:
        assert "promote" not in name and "rollback" not in name
    assert {op for op in PREVIEWABLE_OPS if op.startswith(("profile.", "processing."))} == {
        "profile.save", "processing.rederive", "processing.reassess", "processing.reindex",
    }


def test_profile_limits_are_those_of_the_command():
    from knowledge_hub.processing import profile_text

    assert ops.MAX_PROFILE_TEXT == profile_text.MAX_TEXT
    assert ops.PROFILE_KEYS == profile_text.TOP_KEYS


BAD_P33B = [
    ("profile.save", {"name": "quality", "text": PROFILE, "extra": 1}),
    ("profile.save", {"name": "native-standard", "text": PROFILE}),
    ("profile.save", {"name": "Quality", "text": PROFILE}),
    ("profile.save", {"name": "quality"}),
    ("profile.save", {"name": "quality", "text": "not json"}),
    ("profile.save", {"name": "quality", "text": "[1]"}),
    ("profile.save", {"name": "quality", "text": "{}"}),
    ("profile.save", {"name": "quality", "text": '{"policies": {}}'}),
    ("profile.save", {"name": "quality", "text": '{"admins": ["x@y.z"]}'}),
    ("profile.save", {"name": "quality", "text": '{"extends": "native-standard"}\n'}),
    ("profile.save", {"name": "quality", "text": "{" + " " * 16384 + "}"}),
    ("processing.rederive", {}),
    ("processing.rederive", {"all": True, "doc": DOC_A}),
    ("processing.rederive", {"all": False}),
    ("processing.rederive", {"doc": "doc:x"}),
    ("processing.rederive", {"group": "all", "words": "more"}),
    ("processing.rederive", {"all": True, "limit": 0}),
    ("processing.reassess", {"group": "--all"}),
    ("processing.backfill_preview", {"limit": 5}),
    ("processing.backfill_apply", {}),
    ("processing.backfill_apply", {"confirm": False}),
    ("processing.backfill_apply", {"confirm": True, "limit": "5"}),
    ("processing.backfill_revert", {"confirm": True, "limit": 5}),
    ("enhancement.request", {"doc": DOC_A, "profile": "x"}),
    ("enhancement.request", {"doc": "rec:" + DOC_A[4:]}),
    ("enhancement.admission", {"state": "maybe"}),
    ("enhancement.admission", {"state": "--on"}),
    ("enhancement.pause", {"note": "x"}),
    ("enhancement.cancel", {"enhancement_id": "--help"}),
    ("enhancement.retry", {}),
    ("enhancement.acknowledge_upstream", {"note": "a\nb"}),
    ("enhancement.acknowledge_upstream", {"note": "x" * 201}),
    ("candidates.grant", {"build": BUILD, "email": "e@x.test", "hours": 169}),
    ("candidates.grant", {"build": BUILD, "email": "e@x.test", "hours": 0}),
    ("candidates.grant", {"build": BUILD, "email": "e@x.test", "hours": True}),
    ("candidates.grant", {"build": "--x", "email": "e@x.test", "hours": 1}),
    ("candidates.grant", {"build": BUILD, "email": "e@x.test"}),
    ("candidates.revoke", {"build": BUILD, "email": "not an email"}),
]


@pytest.mark.parametrize(("op", "args"), BAD_P33B)
def test_p33b_argument_rules_refuse_extra_and_wrong_words(op, args):
    with pytest.raises(OpError):
        validate(op, args, False, None, SHA if op == "profile.save" else None)


def test_p33b_digest_rules():
    save = {"name": "quality", "text": PROFILE}
    with pytest.raises(OpError, match="preview_digest is required"):
        validate("profile.save", save, False, None)
    with pytest.raises(OpError):
        validate("profile.save", save, False, None, "xyz")
    with pytest.raises(OpError):
        validate("profile.save", save, False, SHA)  # a config hash is not its way
    # --all needs the digest, one document or one group does not
    with pytest.raises(OpError, match="preview_digest is required"):
        validate("processing.reindex", {"all": True}, False, None)
    validate("processing.reindex", {"doc": DOC_A}, False, None)
    with pytest.raises(OpError, match="not available"):
        validate("processing.reindex", {"doc": DOC_A}, False, None, SHA)
    with pytest.raises(OpError, match="not available"):
        validate("enhancement.pause", {}, True, None)
    with pytest.raises(OpError, match="not available"):
        validate("candidates.grant", {"build": BUILD, "email": "e@x.test", "hours": 1}, False, None, SHA)


def test_profile_save_is_a_hub_restarting_write_and_hostile_text_stays_one_token():
    hostile = json.dumps({"extends": "--config=/x"}, separators=(",", ":"))
    valid = validate("profile.save", {"name": "quality", "text": hostile}, False, None, SHA)
    assert valid.op.restarts_hub
    out = argv(valid, "/etc/kh.yaml", "a@b.test")
    assert out[out.index("--") + 1 :] == ["quality", hostile]
