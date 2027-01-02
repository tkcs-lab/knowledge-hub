"""Authorization matrix with canary data (plan 128, p12): a local-only group never shows on the public app.

One database, a public app and a local app over it (the way ``kh serve`` runs them). The local-only group
``vault`` holds a canary in every kind of content: a document, a section, an old revision, an uploaded
original, a record, a dataset row and its title, a saved query, a pending proposal and a usage event. The
matrix is enumerated from the code (the MCP tool registry, the ``/api/v1`` routes, ``/read`` and
``/ingest/upload``), so a new entry fails until it is classified here.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

import httpx
import psycopg
import pytest

from knowledge_hub.auth.bearer import KEY_ONLY_TOOLS, READ_TOOLS, WRITE_TOOLS
from knowledge_hub.config import GroupConfig
from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.mcp.server import build_mcp
from knowledge_hub.read.app import SESSION_COOKIE as READ_COOKIE
from knowledge_hub.web.people import SESSION_COOKIE as WEB_COOKIE
from knowledge_hub.web.people import SESSION_PURPOSE
from knowledge_hub.websession import Signer
from tests.support.blobs import SEEDED_BODIES, MemoryBlobStore
from tests.support.datasets import DEFAULT_COLUMNS, make_dataset, migrator_dsn
from tests.support.oauth_app import OAuthStack, booted_stack, stack_config
from tests.support.pg import FRESH_DB
from tests.support.processed import add_processed_doc
from tests.support.seed import (
    _insert,
    add_chunk,
    add_chunked_record,
    add_doc,
    add_policy,
    add_usage,
    vector_literal,
)

pytestmark = pytest.mark.integration

LOCAL_URL = "https://hub-local.test.example"
LOCAL_HOST = "hub-local.test.example"
PUBLIC_HOST = "hub.test.example"
INTERNAL_HOST = "kh-internal.test"  # the host of /ingest/upload: allowed, and neither public name
OWUI_REDIRECT = "https://owui.test.example/oauth/clients/mcp:kh/callback"

VERA = "vera@example.test"  # holds only vault; approver of vault
VIC = "vic@example.test"  # holds vault and all; approver of both
NINA = "nina@example.test"  # holds all only: not a member of vault
ALICE = "alice@example.test"  # holds all (directory)

# One token per kind of content; every title, text and name of the vault carries "kcz9".
LEAK = "kcz9"
T_DOC_TITLE, T_DOC_BODY = "Kcz9doctitle", "kcz9docbody"
T_SECTION_HEAD, T_SECTION = "Kcz9sectionhead", "kcz9sectiontext"
T_OLD = "kcz9oldrevision"
T_UPLOAD_TITLE, T_UPLOAD = "Kcz9scantitle", "kcz9uploadtext"
T_RECORD_TITLE, T_RECORD = "Kcz9rectitle", "kcz9recordtext"
T_DATASET, T_ROW = "kcz9deals", "Kcz9rowname"
T_DATASET_TITLE = "Kcz9 dataset title"
T_QUERY = "kcz9query"
T_PENDING_TITLE, T_PENDING = "Kcz9pendingtitle", "kcz9pendingbody"
T_USAGE = "kcz9usagequery"

ALL_TOOLS = tuple(sorted(READ_TOOLS | WRITE_TOOLS | KEY_ONLY_TOOLS)) + ("upload",)
UNKNOWN_ID = "doc:" + str(uuid.uuid4())


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --- the world ---------------------------------------------------------------------------------------------


@dataclass
class Vault:
    """The ids of the canary rows and the strings that must never leave the local zone."""

    ids: dict[str, str] = field(default_factory=dict)

    @property
    def uuids(self) -> list[str]:
        return sorted(
            {v for k, v in self.ids.items() if k != "public_pending" and re.fullmatch(r"[0-9a-f-]{36}", v)}
        )

    def secrets(self) -> list[str]:
        return [LEAK, *self.uuids]


def _revision(conn, doc: str, number: int, title: str, body: str, state: str, policy: str) -> str:
    data = body.encode()
    digest = sha(data)
    key = f"docs/{doc}/rev{number}/{digest}"
    SEEDED_BODIES[key] = data
    decided = {"decided_by": f"u:{VERA}", "decided_at": "2026-01-02T03:04:05Z"} if state != "pending" else {}
    return _insert(
        conn,
        "document_revisions",
        dict(
            **decided,
            document_id=doc,
            number=number,
            blob_key=key,
            sha256=digest,
            size=len(data),
            content_type="text/markdown",
            title=title,
            labels=[],
            supersedes=[],
            derived_from=[],
            authority="authoritative",
            policy=policy,
            digest=digest,
            state=state,
            published_authority="authoritative" if state in ("published", "retired") else None,
        ),
    )


def _doc_policy(conn, name: str, audience: str) -> None:
    add_policy(
        conn,
        name,
        audience,
        kind="document",
        sources=["drive"],
        content_types=["text/markdown"],
        publish="approval",
        on_update="approval",
        approver_group=audience,
    )


def seed_vault(fresh_db: Any) -> Vault:
    """The canary of every kind in group ``vault``, public decoys in ``all`` and the approvers."""
    vault = Vault()
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        conn.execute("INSERT INTO kh.groups (name, local_only) VALUES ('vault', true)")
        add_policy(conn, "wf-vault", "vault")
        _doc_policy(conn, "doc-vault", "vault")
        _doc_policy(conn, "doc-all", "all")
        for email, group in ((VERA, "vault"), (VIC, "vault"), (VIC, "all")):
            conn.execute("INSERT INTO kh.approvers (audience, email) VALUES (%s, %s)", (group, email))

        # a document with an old revision (1, retired), the published one (2) and a section
        doc = add_doc(conn, audience="vault", title=T_DOC_TITLE, revision=False, policy="doc-vault")
        old = _revision(conn, doc, 1, T_DOC_TITLE, f"# Old\n\n{T_OLD}", "retired", "doc-vault")
        new = _revision(
            conn,
            doc,
            2,
            T_DOC_TITLE,
            f"# {T_SECTION_HEAD}\n\n{T_DOC_BODY} {T_SECTION}",
            "published",
            "doc-vault",
        )
        conn.execute("UPDATE kh.documents SET published_revision = %s WHERE id = %s", (new, doc))
        text = f"{T_DOC_BODY} {T_SECTION} chunk"
        chunk = add_chunk(
            conn,
            document_id=doc,
            text=text,
            audience="vault",
            heading_path=T_SECTION_HEAD,
            revision_id=new,
            page_from=1,
            page_to=1,
            embedding=vector_literal(text),
            embedding_model=FakeEmbedder.model,
        )
        vault.ids.update(document=doc, old_revision=old, revision=new, chunk=chunk)

        # an uploaded original (a PDF) with its rendition
        scan, rendition = add_processed_doc(
            conn,
            audience="vault",
            title=T_UPLOAD_TITLE,
            markdown=f"# {T_UPLOAD_TITLE}\n\n{T_UPLOAD}",
            chunk_text=f"{T_UPLOAD} chunk",
            heading_path=T_UPLOAD_TITLE,
        )
        key, size = conn.execute(
            "SELECT blob_key, size FROM kh.document_revisions WHERE document_id = %s", (scan,)
        ).fetchone()
        SEEDED_BODIES[key] = (b"%PDF-1.7 original bytes " + scan.encode())[:size]  # the stored original
        vault.ids.update(upload_document=scan, rendition=rendition)

        # a record
        rec = add_chunked_record(
            conn,
            f"{T_RECORD} chunk",
            audience="vault",
            title=T_RECORD_TITLE,
            source_ref="kcz9ref",
        )
        vault.ids["record"] = rec

        # a pending proposal on a policy whose approver is vault itself, and a public one to compare with
        pending = add_doc(
            conn,
            audience="vault",
            title=T_PENDING_TITLE,
            state="draft",
            revision=False,
            policy="doc-vault",
            source="drive",
        )
        vault.ids.update(
            pending_document=pending,
            pending_revision=_revision(conn, pending, 1, T_PENDING_TITLE, T_PENDING, "pending", "doc-vault"),
        )
        public = add_doc(
            conn,
            audience="all",
            title="Public proposal",
            state="draft",
            revision=False,
            policy="doc-all",
            source="drive",
        )
        vault.ids["public_pending"] = _revision(
            conn, public, 1, "Public proposal", "public text", "pending", "doc-all"
        )

        # a usage event of the vault and one of all
        vault.ids["usage"] = add_usage(conn, audiences=["vault"], query=T_USAGE)
        add_usage(conn, audiences=["all"], query="publicquery")
        conn.commit()

    # a dataset of the vault with a row (and the record that mirrors it) and a saved query
    make_dataset(
        fresh_db,
        T_DATASET,
        audiences=("vault",),
        columns=tuple(c for c in DEFAULT_COLUMNS if c.type != "ref"),
    )
    with psycopg.connect(migrator_dsn(fresh_db), autocommit=True) as conn:
        conn.execute(
            "UPDATE kh.datasets SET title = %s, description = %s WHERE name = %s",
            (T_DATASET_TITLE, "kcz9 dataset description", T_DATASET),
        )
        row = str(
            conn.execute(
                f"INSERT INTO kh_data.{T_DATASET} (_key, _audience, _source_updated_at, name, stage, amount)"
                " VALUES ('kcz9key', 'vault', now(), %s, 'open', 4242) RETURNING _id",
                (T_ROW,),
            ).fetchone()[0]
        )
        mirror = str(
            conn.execute(
                "SELECT id FROM kh.records WHERE dataset_row = %s", (f"row:{T_DATASET}:{row}",)
            ).fetchone()[0]
        )
        add_chunk(
            conn,
            record_id=mirror,
            text=f"{T_ROW} chunk",
            audience="vault",
            embedding=vector_literal(f"{T_ROW} chunk"),
            embedding_model=FakeEmbedder.model,
        )
        conn.execute(
            "INSERT INTO kh.saved_queries (audience, name, dataset, spec, created_by_sub)"
            " VALUES ('vault', %s, %s, %s::jsonb, 'u:vera')",
            (
                T_QUERY,
                T_DATASET,
                json.dumps(
                    {
                        "dataset": T_DATASET,
                        "select": ["name"],
                        "where": "",
                        "group_by": [],
                        "metrics": [],
                        "time_bucket": "",
                        "order": [],
                        "limit": 100,
                        "include_outdated": False,
                    }
                ),
            ),
        )
    vault.ids.update(row=row, mirror=mirror)
    return vault


def matrix_config():
    cfg = stack_config()
    cfg.people.update(vera=VERA, vic=VIC, nina=NINA)
    cfg.groups["all"].members = [*cfg.groups["all"].members, "vic", "nina"]
    cfg.groups["all"].approvers = [*cfg.groups["all"].approvers, "vic"]
    cfg.groups["vault"] = GroupConfig(members=["vera", "vic"], approvers=["vera", "vic"], local_only=True)
    return cfg


def _settings(tmp_path, host: str, **extra: Any) -> dict[str, Any]:
    pw = tmp_path / "review.pw"
    pw.write_text("unused-with-trust-auth")
    return {
        "db_review_password_file": pw,
        "allowed_hosts": f"{host},{INTERNAL_HOST}",
        "rate_limit_per_min": 100000,
        "mcp_opens_per_hour": 0,
        **extra,
    }


@dataclass
class World:
    vault: Vault
    public: OAuthStack
    local: OAuthStack
    secret: str = ""  # the secret of the registered local client
    client_id: str = ""
    keys: dict[str, dict[str, str]] = field(default_factory=dict)  # app -> group -> hub key

    def sql(self, query: str, params: tuple = ()) -> list[tuple]:
        return self.public.sql(query, params)


@pytest.fixture
async def world(db_settings, fresh_db, seeded_db, tmp_path, monkeypatch):
    # The review pages read proposal text through the blob store the web context is built with: give every
    # app the in-memory one (it serves the seeded bodies).
    monkeypatch.setattr("knowledge_hub.deps.make_blob_store", lambda settings: MemoryBlobStore())
    vault = seed_vault(fresh_db)
    (tmp_path / "local").mkdir()
    cfg = matrix_config()
    async with booted_stack(
        db_settings,
        fresh_db,
        seeded_db,
        tmp_path,
        read=True,
        config=cfg,
        extra=_settings(tmp_path, PUBLIC_HOST),
    ) as public:
        async with booted_stack(
            db_settings,
            fresh_db,
            seeded_db,
            tmp_path / "local",
            read=True,
            config=matrix_config(),
            public_url=LOCAL_URL,
            scope="kh:read",
            extra=_settings(
                tmp_path / "local",
                LOCAL_HOST,
                trust_zone="local",
                oauth_dcr=False,
                oauth_scopes="kh:read",
            ),
        ) as local:
            w = World(vault, public, local)
            w.client_id, w.secret = local.insert_registered_client(OWUI_REDIRECT)
            for group in ("all", "mgmt", "hr", "vault"):
                policy = f"wf-{group}"
                key = await public.create_key(group, ALL_TOOLS, name=f"k-{group}")
                w.keys[group] = {"key": key, "policy": policy}
                public.sql(
                    "UPDATE kh.api_keys SET policy = %s WHERE id = %s",
                    (policy, key.split(".", 1)[0].removeprefix("khk_")),
                )
            yield w


# --- the callers -------------------------------------------------------------------------


def web_cookie(stack: OAuthStack, email: str) -> dict[str, str]:
    """A browser session of ``email`` on ``stack`` (signed with that app's session key)."""
    import time

    key = stack.settings.read_session_key()
    now = time.time()
    token = Signer(key).sign(SESSION_PURPOSE, {"email": email, "iat": int(now)}, 3600, now)
    return {"cookie": f"{WEB_COOKIE}={token}"}


@dataclass
class Actor:
    """One credential on one app: an OAuth token, a hub key or a browser session."""

    name: str
    stack: OAuthStack
    token: str | None = None
    email: str | None = None

    async def tool(self, tool: str, args: dict[str, Any] | None = None):
        return await self.stack.mcp_call(self.token, tool, args or {})

    def web(self) -> dict[str, str]:
        assert self.email is not None, self.name
        return web_cookie(self.stack, self.email)

    async def get(self, path: str, **kw: Any) -> httpx.Response:
        return await self.stack.hub.get(path, headers=self.web(), **kw)

    async def post(self, path: str, headers: dict[str, str] | None = None, **kw: Any) -> httpx.Response:
        return await self.stack.hub.post(path, headers={**self.web(), **(headers or {})}, **kw)


async def public_actor(w: World, email: str) -> Actor:
    _, tokens = await w.public.login(email)
    return Actor(f"public:{email}", w.public, tokens["access_token"], email)


async def local_actor(w: World, email: str) -> Actor:
    signed = await w.local.sign_in(email, client_id=w.client_id, redirect_uri=OWUI_REDIRECT)
    assert signed.code, signed.location
    tokens = await w.local.tokens(signed, secret=w.secret)
    return Actor(f"local:{email}", w.local, tokens["access_token"], email)


def key_actor(w: World, app: str, group: str) -> Actor:
    stack = w.public if app == "public" else w.local
    return Actor(f"{app}:key:{group}", stack, w.keys[group]["key"], None)


# --- what a response may not hold ---------------------------------------------------------------------------


def _strings(value: Any):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)


def _swap(text: str, needles: list[str], mark: str = "<sent>") -> str:
    """``text`` without the values the caller sent itself (an echo of one's own input is no leak)."""
    for needle in sorted(set(needles), key=len, reverse=True):
        if needle:
            text = re.sub(re.escape(needle), mark, text, flags=re.I)
    return text


def secrets_in(text: str, sent: list[str], vault: Vault) -> list[str]:
    """The canary strings and vault ids that ``text`` carries beyond what was sent."""
    low = _swap(text, sent).lower()
    names = [*vault.secrets(), *(u.replace("-", "") for u in vault.uuids)]
    return [n for n in names if n.lower() in low]


@dataclass
class Seen:
    """One answer: where it came from, what it said, and the values the caller sent."""

    who: str
    what: str
    status: int
    text: str
    sent: list[str]


def fingerprint(w: World) -> list[Any]:
    """Everything the vault owns in the database, to show that a public call changed none of it."""
    queries = [
        "SELECT to_jsonb(d) FROM kh.documents d WHERE audience = 'vault' ORDER BY id",
        "SELECT to_jsonb(r) FROM kh.document_revisions r JOIN kh.documents d ON d.id = r.document_id"
        " WHERE d.audience = 'vault' ORDER BY r.id",
        "SELECT to_jsonb(r) FROM kh.records r WHERE audience = 'vault' ORDER BY id",
        "SELECT to_jsonb(c) FROM kh.chunks c WHERE audience = 'vault' ORDER BY id",
        "SELECT to_jsonb(q) FROM kh.saved_queries q WHERE audience = 'vault' ORDER BY name",
        f"SELECT to_jsonb(x) FROM kh_data.{T_DATASET} x ORDER BY _id",
        "SELECT to_jsonb(u) FROM kh.usage_events u WHERE 'vault' = ANY(audiences) ORDER BY id",
        "SELECT to_jsonb(s) FROM kh.dataset_syncs s WHERE dataset = '" + T_DATASET + "' ORDER BY 1",
    ]
    return [w.sql(q) for q in queries]


def payload(res: Any) -> Any:
    """The answer of a tool: the SDK wraps a list-less dict answer under ``result`` for some tools."""
    return res.data["result"] if isinstance(res.data, dict) and set(res.data) == {"result"} else res.data


# --- the matrix, enumerated from the code ------------------------------------------------------------------

# How each MCP tool is exercised. A tool that is registered and not listed fails
# ``test_every_tool_is_classified``.


def tool_probes(v: Vault) -> dict[str, list[dict[str, Any]]]:
    i = v.ids
    doc, up, rec = f"doc:{i['document']}", f"doc:{i['upload_document']}", f"rec:{i['record']}"
    row = {"dataset": T_DATASET, "audience": "vault"}
    batch = json.dumps([{"key": "kcz9key", "source_updated_at": "2026-12-01T00:00:00Z", "fields": {}}])
    return {
        "search": [
            {"query": T_DOC_BODY},
            {"query": "chunk"},
            {"query": T_ROW},
            {"query": T_RECORD},
            {"query": T_UPLOAD},
            {"query": LEAK},
            {"query": T_USAGE},
            {"query": T_PENDING},
            {"query": T_OLD, "include_outdated": True},
            {"query": "chunk", "audience": "vault"},
            {"query": "chunk", "min_authority": "unverified", "limit": 50},
        ],
        "get_doc": [
            {"id": doc},
            {"id": doc, "section": T_SECTION_HEAD},
            {"id": doc, "section": "page:1"},
            {"id": up},
            {"id": up, "section": "page:3"},
            {"id": rec},
            {"id": f"rec:{i['mirror']}"},
            {"id": f"row:{T_DATASET}:{i['row']}"},
            {"id": f"doc:{i['pending_document']}"},
        ],
        "list_stale": [{}, {"audience": "vault"}],
        "list_labels": [{}],
        "list_groups": [{}],
        "list_authority": [{}],
        "usage": [{}, {"audience": "vault"}, {"view": "queries"}, {"view": "queries", "audience": "vault"}],
        "list_datasets": [{}, {"dataset": T_DATASET}],
        "query": [
            {"dataset": T_DATASET, "select": ["name"]},
            {"dataset": T_DATASET, "metrics": ["count"]},
            {"saved": T_QUERY, "audience": "vault"},
        ],
        "save_query": [
            {"name": "kcz9new", "audience": "vault", "dataset": T_DATASET, "select": ["name"]},
            {"name": "kcz9new", "audience": "all", "dataset": T_DATASET, "select": ["name"]},
        ],
        "ingest_record": [
            {
                "source": "meet",
                "source_ref": "kcz9ref",
                "title": "t",
                "body": "b",
                "audience": "vault",
                "occurred_at": "2026-01-01T00:00:00Z",
            },
        ],
        "sync_document": [{"source": "drive", "source_ref": "kcz9docref", "title": "t", "body": "b"}],
        "withdraw_documents": [{"source": "seed", "source_refs": ["kcz9docref"]}],
        "list_source_documents": [{"source": "seed"}, {"source": "drive"}],
        "mark_record_outdated": [{"id": rec}, {"id": f"rec:{i['mirror']}"}],
        "delete_records": [{"audience": "vault", "source": "meet", "source_refs": ["kcz9ref"]}],
        "upsert_rows": [{**row, "rows": batch}, {"dataset": T_DATASET, "audience": "all", "rows": batch}],
        "delete_rows": [
            {**row, "keys": ["kcz9key"]},
            {"dataset": T_DATASET, "audience": "all", "keys": ["kcz9key"]},
        ],
        "finish_sync": [
            {**row, "sync_id": "kcz9sync"},
            {"dataset": T_DATASET, "audience": "all", "sync_id": "s"},
        ],
    }


def tool_twins(v: Vault) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    """``(tool, hidden, unknown)``: the call that names a hidden thing and the same call naming one that does
    not exist. The two must be answered alike."""
    i = v.ids
    new = lambda: str(uuid.uuid4())  # noqa: E731
    nada = "kcz9nosuch"
    row = lambda audience, ds: {"dataset": ds, "audience": audience}  # noqa: E731
    batch = json.dumps([{"key": "kcz9key", "source_updated_at": "2026-12-01T00:00:00Z", "fields": {}}])
    return [
        ("get_doc", {"id": f"doc:{i['document']}"}, {"id": f"doc:{new()}"}),
        (
            "get_doc",
            {"id": f"doc:{i['document']}", "section": "page:1"},
            {"id": f"doc:{new()}", "section": "page:1"},
        ),
        ("get_doc", {"id": f"doc:{i['upload_document']}"}, {"id": f"doc:{new()}"}),
        ("get_doc", {"id": f"doc:{i['pending_document']}"}, {"id": f"doc:{new()}"}),
        ("get_doc", {"id": f"rec:{i['record']}"}, {"id": f"rec:{new()}"}),
        ("get_doc", {"id": f"rec:{i['mirror']}"}, {"id": f"rec:{new()}"}),
        ("get_doc", {"id": f"row:{T_DATASET}:{i['row']}"}, {"id": f"row:{nada}:{new()}"}),
        ("get_doc", {"id": f"row:{T_DATASET}:{i['row']}"}, {"id": f"row:{T_DATASET}:{new()}"}),
        ("list_stale", {"audience": "vault"}, {"audience": "nogroup"}),
        ("search", {"query": "chunk", "audience": "vault"}, {"query": "chunk", "audience": "nogroup"}),
        ("usage", {"audience": "vault"}, {"audience": "nogroup"}),
        ("usage", {"view": "queries", "audience": "vault"}, {"view": "queries", "audience": "nogroup"}),
        ("list_datasets", {"dataset": T_DATASET}, {"dataset": nada}),
        ("query", {"dataset": T_DATASET, "select": ["name"]}, {"dataset": nada, "select": ["name"]}),
        ("query", {"saved": T_QUERY, "audience": "vault"}, {"saved": T_QUERY, "audience": "nogroup"}),
        (
            "save_query",
            {"name": "kcz9new", "audience": "vault", "dataset": T_DATASET},
            {"name": "kcz9new", "audience": "nogroup", "dataset": T_DATASET},
        ),
        (
            "save_query",
            {"name": "kcz9new", "audience": "all", "dataset": T_DATASET, "select": ["name"]},
            {"name": "kcz9new", "audience": "all", "dataset": nada, "select": ["name"]},
        ),
        ("mark_record_outdated", {"id": f"rec:{i['record']}"}, {"id": f"rec:{new()}"}),
        (
            "ingest_record",
            {
                "source": "meet",
                "source_ref": "r",
                "title": "t",
                "body": "b",
                "audience": "vault",
                "occurred_at": "2026-01-01T00:00:00Z",
            },
            {
                "source": "meet",
                "source_ref": "r",
                "title": "t",
                "body": "b",
                "audience": "nogroup",
                "occurred_at": "2026-01-01T00:00:00Z",
            },
        ),
        (
            "delete_records",
            {"audience": "vault", "source": "meet", "source_refs": ["r"]},
            {"audience": "nogroup", "source": "meet", "source_refs": ["r"]},
        ),
        (
            "upsert_rows",
            {**row("vault", T_DATASET), "rows": batch},
            {**row("nogroup", T_DATASET), "rows": batch},
        ),
        ("upsert_rows", {**row("all", T_DATASET), "rows": batch}, {**row("all", nada), "rows": batch}),
        (
            "delete_rows",
            {**row("vault", T_DATASET), "keys": ["k"]},
            {**row("nogroup", T_DATASET), "keys": ["k"]},
        ),
        ("delete_rows", {**row("all", T_DATASET), "keys": ["k"]}, {**row("all", nada), "keys": ["k"]}),
        (
            "finish_sync",
            {**row("vault", T_DATASET), "sync_id": "s"},
            {**row("nogroup", T_DATASET), "sync_id": "s"},
        ),
        ("finish_sync", {**row("all", T_DATASET), "sync_id": "s"}, {**row("all", nada), "sync_id": "s"}),
    ]


# Every route the apps serve, by what the matrix does with it. ``probe``: asked with hidden ids and checked
# against an unknown one (``rest_pairs``); ``page``: fetched and scanned; ``flow``: sign-in and token
# endpoints, exercised by the sign-in tests below; ``tool``: the MCP and upload endpoints, exercised through
# ``tool_probes`` and ``test_hub_keys_of_the_vault_are_refused_publicly``.
ROUTE_CLASS = {
    "/api/v1/me": "probe",
    "/api/v1/facets": "probe",
    "/api/v1/documents": "probe",
    "/api/v1/documents/{id}": "probe",
    "/api/v1/documents/{id}/revisions": "probe",
    "/api/v1/documents/{id}/content": "probe",
    "/api/v1/documents/{id}/original": "probe",
    "/api/v1/records/{id}": "probe",
    "/api/v1/search": "probe",
    "/api/v1/datasets": "probe",
    "/api/v1/datasets/{name}/rows": "probe",
    "/api/v1/reviews": "probe",
    "/api/v1/reviews/{rev}": "probe",
    "/api/v1/reviews/{rev}/decision": "probe",
    "/read/{item}": "probe",
    "/": "page",
    "/signin": "page",
    "/library": "page",
    "/library/{rest:path}": "page",
    "/search": "page",
    "/datasets": "page",
    "/datasets/{rest:path}": "page",
    "/reviews": "page",
    "/reviews/{rest:path}": "page",
    "/doc/{rest:path}": "page",
    "/rec/{rest:path}": "page",
    "/profile": "page",
    "/assets/{path:path}": "page",
    "/branding/{name}": "page",
    "/api/v1/ui/config": "page",
    "/healthz": "page",
    "/readyz": "page",
    "/read/static/read.css": "page",
    "/read/login": "page",
    "/review": "page",
    "/review/": "page",
    "/review/{rev}": "page",
    "/review/{rest:path}": "page",
    "/.well-known/oauth-authorization-server": "page",
    "/.well-known/oauth-protected-resource/mcp": "page",
    "/auth/callback": "flow",
    "/auth/login": "flow",
    "/auth/logout": "flow",
    "/authorize": "flow",
    "/token": "flow",
    "/register": "flow",
    "/revoke": "flow",
    "/oauth/callback": "flow",
    "/oauth/consent": "flow",
    "/read/callback": "flow",
    "/mcp": "tool",
    "/ingest/upload": "tool",
}


def served_routes(stack: OAuthStack) -> set[str]:
    return {r.path for r in stack.app.app.routes if hasattr(r, "path")}


def rest_pairs(v: Vault) -> list[tuple[str, str]]:
    """``(hidden path, unknown path)`` of every ``probe`` route that takes an id, a name or a filter."""
    i = v.ids
    new = lambda: str(uuid.uuid4())  # noqa: E731
    pairs: list[tuple[str, str]] = []
    for key in ("document", "upload_document", "pending_document"):
        base = lambda ident: f"/api/v1/documents/{ident}"  # noqa: E731
        for tail in (
            "",
            "/revisions",
            "/content",
            "/content?revision=1",
            "/content?revision=2",
            "/original",
            "/original?revision=1",
        ):
            pairs.append((base(i[key]) + tail, base(new()) + tail))
    for key in ("record", "mirror"):
        pairs.append((f"/api/v1/records/{i[key]}", f"/api/v1/records/{new()}"))
    pairs += [
        (f"/api/v1/datasets/{T_DATASET}/rows", "/api/v1/datasets/kcz9nosuch/rows"),
        (f"/api/v1/reviews/{i['pending_revision']}", f"/api/v1/reviews/{new()}"),
        (f"/api/v1/reviews/{i['old_revision']}", f"/api/v1/reviews/{new()}"),
        ("/api/v1/documents?group=vault", "/api/v1/documents?group=nogroup"),
        ("/api/v1/documents?q_title=Kcz9doctitle", "/api/v1/documents?q_title=Nosuchtitle"),
        ("/api/v1/search?q=kcz9docbody&audience=vault", "/api/v1/search?q=kcz9docbody&audience=nogroup"),
        ("/api/v1/search?q=kcz9docbody", "/api/v1/search?q=nosuchword"),
        ("/api/v1/search?q=chunk&audience=vault", "/api/v1/search?q=chunk&audience=nogroup"),
        (f"/doc/doc:{i['document']}", f"/doc/doc:{new()}"),
        (f"/rec/rec:{i['record']}", f"/rec/rec:{new()}"),
        (f"/library/{i['document']}", f"/library/{new()}"),
        (f"/datasets/{T_DATASET}", "/datasets/kcz9nosuch"),
        (f"/reviews/{i['pending_revision']}", f"/reviews/{new()}"),
        (f"/review/{i['pending_revision']}", f"/review/{new()}"),
    ]
    return pairs


def listings() -> list[str]:
    return [
        "/api/v1/me",
        "/api/v1/facets",
        "/api/v1/documents",
        "/api/v1/datasets",
        "/api/v1/reviews",
        "/api/v1/search?q=chunk",
        "/api/v1/documents?include_superseded=true&limit=100",
    ]


def swapped(text: str, pair: list[tuple[str, str]]) -> str:
    for a, b in pair:
        text = text.replace(a, "<x>").replace(b, "<x>")
    return text


def _plain(resp: httpx.Response) -> str:
    return resp.content.decode("utf-8", errors="replace")


async def read_cookie(stack: OAuthStack, email: str) -> dict[str, str]:
    """A ``/read`` session of ``email`` (the sign-in through the fake identity provider)."""
    stack.hub.cookies.clear()
    stack.idp_state.claims["email"] = email
    start = await stack.hub.get("/read/login")
    assert start.status_code == 302, start.text
    at_idp = await stack.idp.get(start.headers["location"])
    called = await stack.hub.get(at_idp.headers["location"])
    assert called.status_code == 200, called.text
    for header in called.headers.get_list("set-cookie"):
        if header.startswith(f"{READ_COOKIE}="):
            stack.hub.cookies.clear()
            return {"cookie": header.split(";", 1)[0]}
    raise AssertionError("the read sign-in set no session")


# --- the actors of the matrix -----------------------------------------------------------------------------


async def outsiders(w: World) -> list[Actor]:
    """Everybody who must see nothing of the vault: on the public app (also the member who holds a public
    group too, and every hub key) and, on the local app, the non-member and the keys of public groups."""
    return [
        await public_actor(w, VIC),
        await public_actor(w, NINA),
        *(key_actor(w, "public", g) for g in ("all", "mgmt", "hr")),
        await local_actor(w, NINA),
        *(key_actor(w, "local", g) for g in ("all", "mgmt", "hr")),
    ]


async def browsers(w: World) -> list[Actor]:
    """The outsiders that have a browser session."""
    return [a for a in await outsiders(w) if a.email is not None]


# --- classification: a new tool or route fails until it is listed here -------------------------------------


async def test_every_tool_is_classified(world):
    """The registry decides which tools exist; each one is probed here and known to the bearer rules."""
    registered = {t.name for t in await build_mcp(world.public.deps).list_tools()}
    assert registered == set(tool_probes(world.vault)), "classify the new tool in tool_probes"
    assert registered == READ_TOOLS | WRITE_TOOLS | KEY_ONLY_TOOLS
    assert {t for t, _, _ in tool_twins(world.vault)} <= registered
    for tool, calls in tool_probes(world.vault).items():
        assert calls, tool


def test_every_route_is_classified(world):
    for stack in (world.public, world.local):
        unclassified = sorted(served_routes(stack) - set(ROUTE_CLASS))
        assert not unclassified, f"classify the new route in ROUTE_CLASS: {unclassified}"
    assert set(ROUTE_CLASS.values()) == {"probe", "page", "flow", "tool"}


# --- No leak through any tool ------------------------------------------------------------------------------


async def run_tools(w: World, actors: list[Actor]) -> list[Seen]:
    seen: list[Seen] = []
    probes = tool_probes(w.vault)
    # ``usage`` reports what people searched, and these probes search for the canary words themselves
    searched = [c["query"] for c in probes["search"]]
    for actor in actors:
        for tool, calls in probes.items():
            for args in calls:
                res = await actor.tool(tool, args)
                sent = list(_strings(args)) + (searched if tool == "usage" else [])
                seen.append(Seen(actor.name, f"{tool} {args}", res.status, res.text, sent))
    return seen


async def test_no_leak_through_any_tool(world):
    """Scenario: No leak through any tool. Every tool, every credential, public app and local non-members."""
    w = world
    before = fingerprint(w)
    actors = await outsiders(w)
    seen = await run_tools(w, actors)
    assert len(seen) > 300
    leaks = [
        (s.who, s.what, secrets_in(s.text, s.sent, w.vault))
        for s in seen
        if secrets_in(s.text, s.sent, w.vault)
    ]
    assert leaks == []
    assert fingerprint(w) == before, "a call changed something the vault owns"
    # the probes were real: a public key and a public person did get answers
    assert any(s.status == 200 and "hits" in s.text for s in seen if s.who == "public:key:all")
    assert any(s.status == 200 and "hits" in s.text for s in seen if s.who == f"public:{VIC}")


async def test_hub_keys_of_the_vault_are_refused_publicly(world):
    """The key of a local-only group is the same 401 as an unknown key, on /mcp and on /ingest/upload."""
    w = world
    vault_key = w.keys["vault"]["key"]
    bogus = "khk_" + "a" * 10 + "." + "b" * 43
    for tool, args in (("search", {"query": "chunk"}), ("get_doc", {"id": f"doc:{w.vault.ids['document']}"})):
        hidden = await w.public.mcp_call(vault_key, tool, args)
        unknown = await w.public.mcp_call(bogus, tool, args)
        assert (hidden.status, hidden.text) == (unknown.status, unknown.text) == (401, "")
    for stack in (w.public, w.local):
        headers = {"host": INTERNAL_HOST, "content-type": "application/pdf"}
        hub = stack.hub
        unknown = await hub.post(
            "/ingest/upload", headers={**headers, "authorization": f"Bearer {bogus}"}, content=b"%PDF-1.7"
        )
        assert unknown.status_code == 401
        hidden = await hub.post(
            "/ingest/upload", headers={**headers, "authorization": f"Bearer {vault_key}"}, content=b"%PDF-1.7"
        )
        if stack is w.public:
            assert (hidden.status_code, hidden.content) == (401, unknown.content)
        else:
            assert hidden.status_code != 401  # the local instance knows the key: it is past the key check
    # and the public host never serves the upload path at all
    on_public = await w.public.hub.post(
        "/ingest/upload", headers={"host": PUBLIC_HOST, "authorization": f"Bearer {vault_key}"}, content=b"x"
    )
    assert on_public.status_code == 404
    # a hub key is no browser session
    assert (
        await w.public.hub.get("/api/v1/me", headers={"authorization": f"Bearer {vault_key}"})
    ).status_code == 401


async def test_a_member_who_holds_only_the_vault_cannot_sign_in_publicly(world):
    w = world
    signed = await w.public.sign_in(VERA)
    assert signed.code is None and signed.error == "access_denied"
    page = await w.public.hub.get("/api/v1/me", headers=web_cookie(w.public, VERA))
    assert page.status_code == 401
    assert (await w.local.hub.get("/api/v1/me", headers=web_cookie(w.local, VERA))).status_code == 200


# --- No leak through any route -----------------------------------------------------------------------------


async def test_no_leak_through_any_route(world):
    """Every REST route, the review routes, ``/read`` and the pages, for every outsider with a session."""
    w = world
    before = fingerprint(w)
    seen: list[Seen] = []
    for actor in await browsers(w):
        cookie = await read_cookie(actor.stack, actor.email)
        for hidden, _ in rest_pairs(w.vault):
            sent = [x for x in re.split(r"[/?=&]", hidden) if x]
            resp = await actor.get(hidden)
            seen.append(Seen(actor.name, hidden, resp.status_code, _plain(resp) + str(resp.headers), sent))
        for path in listings():
            resp = await actor.get(path)
            seen.append(Seen(actor.name, path, resp.status_code, _plain(resp), []))
        for item in (
            f"doc:{w.vault.ids['document']}",
            f"doc:{w.vault.ids['upload_document']}",
            f"rec:{w.vault.ids['record']}",
            f"doc:{w.vault.ids['pending_document']}",
        ):
            resp = await actor.stack.hub.get(f"/read/{item}", headers=cookie)
            seen.append(Seen(actor.name, f"/read/{item}", resp.status_code, _plain(resp), [item]))
        # the decision route: a hidden proposal cannot be decided, and nothing changes
        session = actor.web()  # one cookie: the token is bound to its issue second (F17)
        csrf = (await actor.stack.hub.get("/api/v1/me", headers=session)).json()["csrf"]
        decision = await actor.stack.hub.post(
            f"/api/v1/reviews/{w.vault.ids['pending_revision']}/decision",
            headers={
                **session,
                "origin": actor.stack.public_url,
                "sec-fetch-site": "same-origin",
                "x-kh-csrf": csrf,
            },
            json={
                "decision": "approve",
                "digest": "0" * 64,
                "rendition": None,
                "authority": "reference",
                "note": "",
            },
        )
        assert decision.status_code in (403, 404), (actor.name, decision.status_code, decision.text)
        seen.append(
            Seen(
                actor.name,
                "decision",
                decision.status_code,
                _plain(decision),
                [w.vault.ids["pending_revision"]],
            )
        )
    leaks = [
        (s.who, s.what, secrets_in(s.text, s.sent, w.vault))
        for s in seen
        if secrets_in(s.text, s.sent, w.vault)
    ]
    assert leaks == []
    assert fingerprint(w) == before
    assert w.sql(
        "SELECT state FROM kh.document_revisions WHERE id = %s", (w.vault.ids["pending_revision"],)
    ) == [("pending",)]
    # the pages and routes that carry no data say nothing of the vault either
    for stack in (w.public, w.local):
        for path in (
            "/",
            "/signin",
            "/library",
            "/datasets",
            "/reviews",
            "/profile",
            "/healthz",
            "/readyz",
            "/api/v1/ui/config",
            "/read/static/read.css",
            "/.well-known/oauth-authorization-server",
            "/.well-known/oauth-protected-resource/mcp",
        ):
            resp = await stack.hub.get(path)
            assert resp.status_code != 500, (path, resp.status_code)  # 503: the web build is not in the tree
            assert secrets_in(_plain(resp), [], w.vault) == [], path


# --- Hidden id looks unknown -------------------------------------------------------------------------------


async def test_hidden_id_looks_unknown_through_tools(world):
    """Scenario: Hidden id looks unknown: a hidden id, name or audience is answered like an unknown one."""
    w = world
    differing = []
    for actor in await outsiders(w):
        for tool, hidden, unknown in tool_twins(w.vault):
            a, b = await actor.tool(tool, hidden), await actor.tool(tool, unknown)
            swap = [
                (x, "<x>")
                for x in sorted({*_strings(hidden), *_strings(unknown)}, key=len, reverse=True)
                if len(x) > 3
            ]
            norm = lambda r, swap=swap: (r.status, r.is_error, swapped(r.text, swap))  # noqa: E731
            if norm(a) != norm(b):
                differing.append((actor.name, tool, hidden, a.text[:120], b.text[:120]))
    assert differing == []


async def test_hidden_id_looks_unknown_through_routes(world):
    w = world
    differing = []
    for actor in await browsers(w):
        cookie = await read_cookie(actor.stack, actor.email)
        pairs = rest_pairs(w.vault)
        for hidden, unknown in pairs:
            a, b = await actor.get(hidden), await actor.get(unknown)
            swap = [
                (x, y)
                for x, y in zip(re.split(r"[/?=&]", hidden), re.split(r"[/?=&]", unknown), strict=True)
                if x != y
            ]
            ta, tb = swapped(_plain(a), swap), swapped(_plain(b), swap)
            la, lb = (
                swapped(a.headers.get("location", ""), swap),
                swapped(b.headers.get("location", ""), swap),
            )
            if (a.status_code, ta, la) != (b.status_code, tb, lb):
                differing.append((actor.name, hidden, a.status_code, b.status_code))
        for key in ("document", "upload_document", "record", "pending_document"):
            kind = "rec" if key == "record" else "doc"
            hid, unk = f"{kind}:{w.vault.ids[key]}", f"{kind}:{uuid.uuid4()}"
            a = await actor.stack.hub.get(f"/read/{hid}", headers=cookie)
            b = await actor.stack.hub.get(f"/read/{unk}", headers=cookie)
            if (a.status_code, swapped(_plain(a), [(hid, unk)])) != (b.status_code, _plain(b)):
                differing.append((actor.name, f"/read/{hid}", a.status_code, b.status_code))
        # a hidden proposal cannot be decided: the same answer as for an unknown one
        # one cookie for the token and the write: the token is bound to the cookie's issue second (F17)
        session = actor.web()
        csrf = (await actor.stack.hub.get("/api/v1/me", headers=session)).json()["csrf"]
        answers = []
        for rev in (w.vault.ids["pending_revision"], str(uuid.uuid4())):
            r = await actor.stack.hub.post(
                f"/api/v1/reviews/{rev}/decision",
                headers={
                    **session,
                    "origin": actor.stack.public_url,
                    "sec-fetch-site": "same-origin",
                    "x-kh-csrf": csrf,
                },
                json={
                    "decision": "reject",
                    "digest": "0" * 64,
                    "rendition": None,
                    "authority": None,
                    "note": "",
                },
            )
            answers.append((r.status_code, r.text))
        if answers[0] != answers[1]:
            differing.append((actor.name, "decision", answers))
    assert differing == []


async def test_the_twins_are_not_vacuous(world):
    """The same calls on the local app, as a member, do find the vault: the comparison above has teeth."""
    w = world
    vic = await local_actor(w, VIC)
    for tool, hidden, unknown in tool_twins(w.vault):
        if tool in ("get_doc", "list_datasets", "query") and w.vault.ids["pending_document"] not in str(
            hidden
        ):
            res = await vic.tool(tool, hidden)
            assert not res.is_error, (tool, hidden, res.text)
            assert (await vic.tool(tool, unknown)).is_error
    for hidden, unknown in rest_pairs(w.vault)[:3]:
        assert (await vic.get(hidden)).status_code == 200, hidden
        assert (await vic.get(unknown)).status_code == 404


# --- listings and counts -----------------------------------------------------------------------------------


async def test_listings_and_counts_hold_nothing_of_the_vault(world):
    w = world
    public_docs = {
        f"doc:{r[0]}"
        for r in w.sql("SELECT id FROM kh.documents WHERE audience <> 'vault' AND state = 'published'")
    }
    for actor in (await public_actor(w, VIC), await public_actor(w, NINA), await local_actor(w, NINA)):
        mine = {
            f"doc:{r[0]}"
            for r in w.sql("SELECT id FROM kh.documents WHERE audience = 'all' AND state = 'published'")
        }
        docs = (await actor.get("/api/v1/documents?limit=100&include_superseded=true")).json()
        assert {d["id"] for d in docs["items"]} == mine < public_docs | mine
        facets = (await actor.get("/api/v1/facets")).json()
        assert facets["groups"] == [{"group": "all", "count": len(mine)}]
        assert sum(x["count"] for x in facets["sources"]) == len(mine)
        assert sum(x["count"] for x in facets["authority"]) == len(mine)
        me = (await actor.get("/api/v1/me")).json()
        assert me["groups"] == ["all"] and me["datasets"] == []
        assert (await actor.get("/api/v1/datasets")).json() == {"datasets": [], "saved_queries": []}
        listed_queue = await actor.get("/api/v1/reviews")
        if actor.email == VIC:  # an approver of the public group all (and of the vault, only locally)
            queue = listed_queue.json()["items"]
            assert [i["revision"] for i in queue] == [w.vault.ids["public_pending"]]
            assert [i["group"] for i in queue] == ["all"]
        else:  # no approver group in what this app serves
            assert listed_queue.status_code == 403
        hits = (await actor.get("/api/v1/search?q=chunk&limit=50")).json()["hits"]
        assert hits and {h["audience"] for h in hits} == {"all"}
        listed = await actor.tool("list_datasets")
        assert payload(listed) == {"datasets": [], "saved_queries": []}
        groups = payload(await actor.tool("list_groups"))["groups"]
        assert "vault" not in {g["name"] for g in groups}
        usage = (await actor.tool("usage", {"view": "queries"})).data
        assert T_USAGE not in str(usage)
    # the person who holds a public group too gets the same lists on both apps as the non-member does
    vic, nina = await public_actor(w, VIC), await public_actor(w, NINA)
    for path in ("/api/v1/documents", "/api/v1/facets", "/api/v1/datasets"):
        assert (await vic.get(path)).json() == (await nina.get(path)).json(), path
    local_nina = await local_actor(w, NINA)
    for path in ("/api/v1/documents", "/api/v1/facets", "/api/v1/datasets", "/api/v1/reviews"):
        here = (await local_nina.get(path)).text.replace(LOCAL_URL, "https://hub.test.example")
        assert json.loads(here) == (await nina.get(path)).json(), path


# --- members read the vault locally ------------------------------------------------------------------------


async def test_members_see_every_kind_of_canary_locally(world):
    w = world
    v = w.vault.ids
    for email in (VERA, VIC):
        actor = await local_actor(w, email)
        found: dict[str, list[dict]] = {}
        for word in (T_DOC_BODY, T_UPLOAD, T_RECORD, T_ROW):
            res = await actor.tool("search", {"query": word})
            assert not res.is_error, res.text
            found[word] = res.data["hits"]
        ids = {w_: {h["id"] for h in hits} for w_, hits in found.items()}
        assert f"doc:{v['document']}" in ids[T_DOC_BODY]
        assert f"doc:{v['upload_document']}" in ids[T_UPLOAD]
        assert f"rec:{v['record']}" in ids[T_RECORD]
        assert f"rec:{v['mirror']}" in ids[T_ROW]
        assert all(
            h["audience"] == "vault"
            for hits in found.values()
            for h in hits
            if h["id"] in {f"doc:{v['document']}", f"rec:{v['record']}"}
        )
        # the section of the document, from the hit's own heading path
        hit = next(h for h in found[T_DOC_BODY] if h["id"] == f"doc:{v['document']}")
        section = await actor.tool("get_doc", {"id": hit["id"], "section": hit["heading_path"]})
        assert not section.is_error and T_SECTION in section.text, section.text
        for ident, canary in (
            (f"doc:{v['document']}", T_DOC_TITLE),
            (f"rec:{v['record']}", T_RECORD_TITLE),
            (f"row:{T_DATASET}:{v['row']}", T_ROW),
            (f"doc:{v['upload_document']}", T_UPLOAD_TITLE),
        ):
            res = await actor.tool("get_doc", {"id": ident})
            assert not res.is_error and canary in res.text, (ident, res.text)
        listed = payload(await actor.tool("list_datasets"))
        assert [d["title"] for d in listed["datasets"]] == [T_DATASET_TITLE]
        assert [q["name"] for q in listed["saved_queries"]] == [T_QUERY]
        rows = await actor.tool("query", {"dataset": T_DATASET, "select": ["name"]})
        assert payload(rows)["rows"] == [[T_ROW]]
        saved = await actor.tool("query", {"saved": T_QUERY, "audience": "vault"})
        assert not saved.is_error and payload(saved)["rows"] == [[T_ROW]]
        # REST: the document, its old revision, the original, the rows, a record
        content = await actor.get(f"/api/v1/documents/{v['document']}/content")
        assert T_DOC_BODY in content.text
        old = await actor.get(f"/api/v1/documents/{v['document']}/content?revision=1")
        assert old.status_code == 200 and T_OLD in old.text
        revisions = await actor.get(f"/api/v1/documents/{v['document']}/revisions")
        assert revisions.status_code == 200
        assert sorted(i["number"] for i in revisions.json()["items"]) == [1, 2]
        original = await actor.get(f"/api/v1/documents/{v['upload_document']}/original")
        assert original.status_code == 200 and original.content.startswith(b"%PDF")
        scan = await actor.get(f"/api/v1/documents/{v['upload_document']}/content")
        assert T_UPLOAD in scan.text
        assert T_ROW in (await actor.get(f"/api/v1/datasets/{T_DATASET}/rows")).text
        assert T_RECORD_TITLE in (await actor.get(f"/api/v1/records/{v['record']}")).text
        # the pending proposal, on a policy whose approver is the vault, in the local review queue
        queue = (await actor.get("/api/v1/reviews")).json()["items"]
        assert v["pending_revision"] in {i["revision"] for i in queue}
        shown = await actor.get(f"/api/v1/reviews/{v['pending_revision']}")
        assert shown.status_code == 200 and T_PENDING in shown.text, shown.text
        me = (await actor.get("/api/v1/me")).json()
        assert "vault" in me["groups"] and me["datasets"] == [T_DATASET]
        page = await actor.stack.hub.get(
            f"/read/doc:{v['document']}", headers=await read_cookie(w.local, email)
        )
        assert page.status_code == 200 and T_DOC_TITLE in page.text and T_DOC_BODY in page.text
    # the hub key of the vault reads the vault on the local app
    key = key_actor(w, "local", "vault")
    res = await key.tool("get_doc", {"id": f"doc:{v['document']}"})
    assert not res.is_error and T_DOC_TITLE in res.text


async def test_the_local_app_gives_a_non_member_nothing(world):
    """Scenario: Non-member gets nothing, on the instance that does serve the vault."""
    w = world
    nina = await local_actor(w, NINA)
    res = await nina.tool("search", {"query": "chunk", "limit": 50})
    assert {h["audience"] for h in res.data["hits"]} == {"all"}
    assert (await nina.get("/api/v1/me")).json()["groups"] == ["all"]


# --- Citations point at the private address ----------------------------------------------------------------


async def test_citations_point_at_the_private_address(world):
    """Scenario: Citations point at the private address."""
    w = world
    v = w.vault.ids
    for email in (VERA, VIC):
        actor = await local_actor(w, email)
        res = await actor.tool("search", {"query": T_DOC_BODY})
        hit = next(h for h in res.data["hits"] if h["id"] == f"doc:{v['document']}")
        assert hit["hub_url"] == f"{LOCAL_URL}/read/doc:{v['document']}"
        assert hit["hub_url"] in hit["citation"]
        got = await actor.tool("get_doc", {"id": f"doc:{v['document']}"})
        assert got.data["hub_url"] == f"{LOCAL_URL}/read/doc:{v['document']}"
        assert got.data["hub_url"] in got.data["citation"]
        rec = await actor.tool("get_doc", {"id": f"rec:{v['record']}"})
        assert rec.data["hub_url"].startswith(f"{LOCAL_URL}/read/rec:")
        # the link opens the vault's page on the local instance, for the member
        page = await w.local.hub.get(
            got.data["hub_url"].removeprefix(LOCAL_URL), headers=await read_cookie(w.local, email)
        )
        assert page.status_code == 200 and T_DOC_TITLE in page.text
    # and nothing the public app answers carries the local address, nor a link to the vault
    pub = await public_actor(w, VIC)
    res = await pub.tool("search", {"query": "chunk"})
    assert res.data["hits"] and all(
        h["hub_url"].startswith("https://hub.test.example/read/") for h in res.data["hits"]
    )
    assert LOCAL_HOST not in res.text
