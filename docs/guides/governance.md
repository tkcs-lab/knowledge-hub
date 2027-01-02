# Governance: authority, policies and review

How trust is set in the hub. An administrator defines authority categories and ingestion policies in `kh.yaml`, binds every hub key to one policy, and approvers review what a policy does not publish by itself. Names of keys and variables are in [configuration](../reference/configuration.md); the reasons are in [design](../architecture/design.md), "Authority and policies". The tools a workflow calls are in [feeds](feeds.md).

## The model in one page

- **Everything enters through n8n.** A workflow holds a hub key, and the key is bound to one **policy**. Records enter with `ingest_record`, documents with `sync_document`. Nothing is written by Claude, and the hub has no Git code.
- **Authority** says how far an item can be trusted. It is a category such as `authoritative`, `reference` or `unverified`, set by the policy (and by approvers), never by the format or the path the item took. Search weights by it and filters by it.
- **A policy** says which group a key may write to, which sources and content types it may use, up to which authority, and whether new or changed content is published at once or waits for an approver.
- **Revisions.** A document is a list of immutable revisions. Approval binds to one exact revision (content, metadata and requested authority); a changed revision is a new one.
- **Deny by default.** A key with no policy, or a write the policy does not list, is refused with `no ingestion policy permits this write` and recorded in the audit log.

## Authority categories

`kh.yaml` has an `authority:` mapping of name to `rank` (1 to 100, unique), `weight` (above 0, at most 10) and an optional `description`:

```yaml
authority:
  authoritative: {rank: 3, weight: 1.0, description: Approved company knowledge}
  reference:     {rank: 2, weight: 0.7, description: Indexed without review, but from a trusted source}
  unverified:    {rank: 1, weight: 0.4, description: Raw material}
```

Without the section these three are the defaults. The category with the highest rank is the **top** category. Names match `^[a-z][a-z0-9_-]{0,30}$`, and at most 10 categories exist. `kh setup apply` writes them to the database; a category that items still use cannot be removed (`authority <name> is in use`).

Agents read them with `list_authority`, search with `min_authority` (the lowest rank to search; empty means all) and `authority` (an explicit list), and every hit carries its `authority`. The weight multiplies the score, so a lower category ranks below an equal match of a higher one. An administrator can change one item with `kh authority set` (see "Audit and corrections").

## Policies

`kh.yaml` has a `policies:` mapping. Each policy names one group and one kind:

| Key | Default | Meaning |
|---|---|---|
| `group` | required | the audience of what the policy writes; an active group |
| `kind` | required | `record` or `document` |
| `sources` | required | allowed `source` names (`^[a-z0-9][a-z0-9:._-]{0,99}$`) |
| `scope` | any | allowed `source_ref` prefixes |
| `content_types` | `text/plain`, `text/markdown` | allowed content types; add processed types such as `application/pdf` to take uploaded originals (see "Processed originals") |
| `authority` | lowest category | authority given when the caller asks for none |
| `max_authority` | same as `authority` | highest authority a caller may ask for or an approver may grant |
| `labels` | none | labels added to every item |
| `operations` | `create, update, withdraw` | permitted operations |
| `publish` | `approval` | new documents: `auto` or `approval` |
| `on_update` | `approval` | a changed published document: `publish`, `publish_reduced` or `approval` |
| `reduced_authority` | none | with `publish_reduced`: the authority while the update waits |
| `on_source_delete` | `withdraw` | what `withdraw_documents` does: `withdraw` or `keep` |
| `approvers` | the policy's `group` | the group whose approvers review |
| `processing` | none | the [processing profile](processing-profiles.md) of this policy's originals; without it the default of the content type, else `legacy-v1`; a profile that sends pages is refused here |
| `verification` | `none` | `required`: a person must have compared the text with the original before it publishes |
| `override_approvers` | none | an active group whose approvers may publish against a hold, or accept the native text without the enhancement; none: nobody may |
| `enhancement` | off | `{mode, profile, provisional, promotion, auto_requires}`: a model's second reading of whole pages, held or provisional, promoted by a person or by rule; see [document enhancement](document-enhancement.md) |

Rules that `kh.yaml` enforces when it loads (the error starts `config: policy <name> `):

- A record policy must publish `auto`, cannot set `on_update`, and its `max_authority` must be below the top category: records never reach the top.
- A document policy that publishes automatically (`publish: auto`, or `on_update` of `publish` or `publish_reduced`) must have a `max_authority` below the top category. **Nothing reaches the top authority without an approver.**
- A policy needs at least one source, and two policies cannot share a `(group, source)` pair.
- Labels and categories must exist, and the approver group must be active and have an approver.

Two keys of one group with different policies cannot touch each other's documents: a document belongs to the policy that created it.

### Example 1: automatic records from n8n

A feed of raw captures (Slack threads, tickets). Nothing is reviewed; the records are searchable at once as `unverified`.

```yaml
policies:
  support-tickets:
    group: support
    kind: record
    sources: [zendesk]
    authority: unverified
    labels: [topic:support]
```

```bash
kh setup apply --config kh.yaml
kh key create --group support --tools ingest_record,delete_records --name zendesk-feed --policy support-tickets --out zendesk.key
```

### Example 2: a trusted Drive folder

Documents from a folder the company controls are indexed without review, but only as `reference`: useful, not normative. An approver can raise one to `authoritative` later with `kh authority set`.

```yaml
policies:
  drive-handbook:
    group: all
    kind: document
    sources: [drive:handbook]
    authority: reference
    max_authority: reference
    publish: auto
    on_update: publish
    on_source_delete: withdraw
```

A new file is published as `reference` in the same call, and so is a changed one. A file removed from the folder is withdrawn by `withdraw_documents`.

### Example 3: documents that wait for approval

Policy documents that Claude may quote as `authoritative`, so an approver must read each version first. `max_authority` is the top category, which is only allowed because nothing publishes automatically at that level.

```yaml
policies:
  policy-repo:
    group: mgmt
    kind: document
    sources: [git:company-policies]
    authority: authoritative
    max_authority: authoritative
    publish: approval
    on_update: approval
    approvers: mgmt
```

`sync_document` answers `state: pending` and a `review_url`. Until an approver publishes, search and `get_doc` keep showing the previous published revision (or nothing, for a new document). A middle way is `on_update: publish_reduced` with `reduced_authority: reference`: a changed document is published at once at the reduced authority, and a second revision that restores the requested authority waits for review. `max_authority` must then stay below the top category.

### Checking a policy

`kh setup plan` reports `+`, `~` or `-` lines named `governance: authority <name>`, `governance: policy <name>` and `governance: approver <group> <email>` when `kh.yaml` differs from the database copy, and the panel's `/api/policies` shows `in_sync`. The hub reads policies from the database at every write, never from the loaded file, so a change takes effect at `kh setup apply`, not at the restart. A policy that disappears from `kh.yaml` marks the pending revisions of its keys retired and the keys stop writing.

### Processed originals

A document policy that lists a processed content type (`application/pdf`, DOCX, PPTX, XLSX, `text/html`, `image/png`, `image/jpeg`, `image/tiff`) takes uploaded originals; the policy needs nothing else, and its `publish`, `on_update`, `max_authority` and approver rules apply as for text. See [document processing](document-processing.md).

```yaml
policies:
  manuals:
    group: all
    kind: document
    sources: [drive:manuals]
    content_types: [text/markdown, application/pdf]
    authority: reference
    max_authority: reference
    publish: auto
    on_update: publish
```

- **Publication waits for the extraction.** A revision of an original stays `pending` until its text was extracted. With a policy that publishes by itself, a **passed** extraction then publishes it (the rule stored at submission is applied only if the current policy still allows it: same group, source, content type and operation, a publish rule that still publishes by itself, and the authority within the current limits; and only if the hub key that submitted it is still live. Otherwise the revision waits for an approver). A **degraded** one is held; a **failed** one never publishes.
- **Reprocessing needs no approval.** After an upgrade, a new passed extraction of the published original becomes active at once. The revision, its approver and its authority stay.
- **Strict rules are not opened by an ordinary approval.** An approver can approve, accept a degraded text and promote, but cannot publish against `awaiting_enhancement`, `enhancement_failed`, `enhancement_unresolved`, `enhancement_not_available` or `verification_required`. That is an override, a separate decision with a written reason for a person who is an approver and in `override_approvers`; it is audited as `publication_overridden`. Accepting a native text without the enhancement is audited as `enhancement_waived`. A promotion or an override counts only for the exact text it names. The review page shows the reason and only the decisions the person may take.
- **The key** needs the tool `upload` besides `sync_document`; the policy must list the content type and the source (`X-KH-Source`), else the upload is refused with `no ingestion policy permits this write` and audited as `policy_denied` (reason `upload`).

## Keys and policies

```bash
kh key create --group mgmt --tools sync_document,withdraw_documents,list_source_documents,search --name policy-repo-feed --policy policy-repo
kh key set-policy KEY_ID policy-repo
kh key list
```

A key holds one group, and `--policy` must name a policy of that group (`key: policy <p> belongs to group <g>, not <k>` otherwise). `kh key list` shows the policy column; an empty one means the key cannot write. After the upgrade every existing key has no policy until `kh key set-policy` is run for it.

## Reviewing in the application

When a policy requires approval, the revision waits as `pending`. Approvers review it in the web application of the portal, at `<local_hub.public_url>/reviews` in the recommended set-up (the local instance; `<KH_PUBLIC_URL>/reviews` on an instance with `hub.web_app: true`). With `hub.web_app: false` the public instance has no review route: old public `/reviews/…` links answer 404. The server-rendered `/review` page is gone: `GET /review` redirects (308) to `/reviews`.

**Turning it on.** All of these are needed: the sign-in settings (`KH_PUBLIC_URL`, `KH_OIDC_*`), `KH_WEB_APP=true` and `KH_SESSION_KEY_FILE` (a file of at least 32 bytes that signs the browser session; the key alone turns nothing on) and `KH_DB_REVIEW_PASSWORD_FILE` (the password of the database role `kh_review`, which the application's review pool uses). Without `KH_WEB_APP` the application is off and pending revisions can only be decided once it is on; the `kh_review` pool, which the review decisions need, exists only with the password file. `sync_document` answers `review_url` (`<KH_PUBLIC_URL>/reviews/<revision>`) when the web application is on and the revision waits, `<KH_PORTAL_URL>/reviews/<revision>` when it is off and `KH_PORTAL_URL` is set (the product sets it from `local_hub.public_url`), and an empty one otherwise; only workflow keys get this field. `KH_REVIEW_KEY_FILE` is no longer used; a leftover one only logs a warning once at start. In the product, `hub.web_app: true` (or `local_hub.web_app: true`) in `deployment.yaml` sets all of this.

**One manual step.** Register the redirect URI `<KH_PUBLIC_URL>/auth/callback` (of the instance that serves the application, normally `<local_hub.public_url>/auth/callback`) at the identity provider (Google: the OAuth client's Authorized redirect URIs; Keycloak: the hub client's Valid redirect URIs). Sign-in fails until it is there. This is in addition to `/oauth/callback`; `/review/callback` is no longer used and can be removed.

**What an approver sees.** After signing in, Reviews lists the pending revisions of the groups whose approvers include the person (from `kh.yaml` and the directory, see the [identity runbook](runbook-identity.md)). A revision opens with its metadata diff, the requested authority, the submitter's key and policy, the source diff against the published revision shown first (control and format characters are shown as `⟨U+XXXX⟩`; long diffs stop at 2000 lines) and a digest. A formatted preview of the proposed text is only behind "Show formatted". The approver chooses:

- **Approve**, with an authority up to the policy's `max_authority`. The revision is published, the previous one retired, and the document is indexed within seconds.
- For an original (PDF, Office file, HTML, image) the page also shows the **extracted text** instead of the file, with the original's content type, the extraction state, its quality and the reasons. **Review the extracted text:** it is what search will return, and tables, diagrams and pictures may be missing or wrong. A passed extraction is approved as usual. A **degraded** one offers **Accept degraded extraction** instead of Approve; accepting it publishes the text with `extraction: degraded` on every hit and records who accepted. A failed or running extraction cannot be approved. **Unreadable text:** `some_unreadable_text` means a few characters are unreadable, so compare the text with the original before you accept it. `text_recovered` means pages were read by OCR; compare names and amounts with the original. `text_repaired` means symbols or hyphens were restored from the font or the drawn page; compare amounts and names with the original too. `table_unclear` means a table's column headings or checkboxes are not confirmed (the text says where, and hits carry `table_uncertain`); it does not hold a rendition, so compare the table with the original. `unreadable_text` is a failure: only Reject and Request changes are offered. `not_checked` (an extraction older than the check) also offers only those two, until an administrator reprocesses the document. Approval binds both the revision digest and the extraction the approver saw.
- **Reject** or **Ask for changes**, with a note. Nothing is published; the workflow sends a new revision when the source changes.

**Rules worth knowing.**

- Approval is bound to the digest the approver saw. If another revision was published in the meantime the application says "This proposal changed since you opened it" (409 `proposal_changed`) and nothing is published; reload to see the newer revision.
- A decision needs a fresh sign-in: older than `KH_REVIEW_SESSION_MINUTES` (5 to 60, default 60) answers 401 `reauth` and the application sends the person through sign-in again, which is silent while the identity provider's session is alive.
- A person outside the approver groups gets "not found" for every revision, as for a missing one.
- Only people approve. Keys and Claude cannot, and the database role `kh_review` is the only one that may publish.
- Every request re-checks the person's approver membership. Removing an approver takes effect at the next request; a signed session cookie is not revoked before it expires (`KH_SESSION_MINUTES`, default 480), but without approver membership it opens no review.
- Every decision needs the application's own origin and a CSRF token bound to the session; a failure answers 403 and changes nothing. The application's pages run under a strict content security policy.

## Local-only groups

`groups.<g>.local_only: true` in `kh.yaml`, applied by `khctl setup`, makes a group readable only on the local hub instance, by its members, through administrator-registered clients. Everything else about the group (authority, policies, labels, members) is unchanged, and items that need different handling go into different groups. A policy for a public group may not name a local-only approver group. Approvers of a local-only group review on the local instance: the public review queue shows no proposal of it. Removing the mark needs `khctl setup --declassify <group>`, and `kh move` out of the group needs `--declassify`. Details: [local confidential](local-confidential.md).

## Audit and corrections

Every decision is a row in an append-only log: `policy_denied`, `submitted`, `published`, `rejected`, `changes_requested`, `stale`, `withdrawn`, `authority_changed`, `moved`, `purged`, `retired`, `rendition_held`, `rendition_failed`, `rendition_activated`, `dataset_deleted`. A row names the actor (a key or a person), the target, the policy and a `detail` object that never holds content.

```bash
kh audit list --since 2026-12-01 --action policy_denied --limit 50
kh audit list --target doc:<uuid>
```

`kh audit list [--since YYYY-MM-DD] [--action A] [--target ID] [--limit N]` prints JSON lines, newest first (default limit 1000), as `kh_indexer`. A burst of `policy_denied` with a `reason` in `detail` usually means a workflow that is misconfigured or a key without a policy.

`kh authority set doc:<uuid> reference --by admin@example.com` changes the authority of one document or record as an administrator (`--by` must be in `admins`). It is audited as `authority_changed`; a record that mirrors a dataset row cannot be changed.

Withdrawn documents leave search at once and are deleted, with their revisions and blobs, after `KH_DOCUMENT_PURGE_DAYS` (90) by `kh daily`. A withdrawn document cannot be synced again; use a new `source_ref`.

An administrator can also withdraw selected documents whatever their policy says (`kh document withdraw`, audited as `withdrawn` with the reason `administrator`; no hub key or MCP caller can) and purge withdrawn documents before retention ends (`kh document purge`, audited as `purged`). A purge deletes the content and files and keeps the empty withdrawn row until retention ends, so the source reference stays blocked. Both need a preview and its digest; `kh dataset delete` works the same way and is audited as `dataset_deleted`. The files of every deleted document and revision are queued and retried until they are gone. See the runbook, "Withdraw, purge and delete".

## Limiting a group to approved AI clients

A group can name the OAuth clients that may read it. The hub cannot see the model provider behind a client, but it knows through which redirect host a token was issued, so an operator can keep a group out of frontends whose provider is not approved. This is a guard against unapproved frontends being set up against the hub, not a control over people:

```yaml
groups:
  mgmt:
    members: [anna]
    approvers: [anna]
    clients: [owui.example.com]   # tokens issued through these redirect hosts may read this group
```

- A group without `clients` is open to every client, as before. With `clients`, a person reads the group only through a token whose recorded redirect host is listed; through any other client (for example Claude) the group's documents are not found.
- The host is stored on the token when it is issued (migration 0025) and kept through refresh. **A token issued before the change, or one without a host, reads no limited group** (fail closed): the person signs in again through the approved client. Setting `clients` takes effect with the restart that every `kh.yaml` change causes.
- Entries are lower-case host names, never `localhost`, `127.0.0.1`, `::1` or `*.localhost`; `kh.yaml` is refused otherwise. The host is the one an administrator allowlisted in `KH_OAUTH_REDIRECT_ALLOWLIST`, never the client's self-chosen name.
- **Not limited:** the read page (`/read/<id>`), the browser application, hub keys and the development identity. The limit constrains AI clients that act for a person, not the person reading in the hub's own pages, and a hub key already holds one group and a tool allowlist.
- **What it does not do.** A signed-in person who deliberately registers their own client with an allowlisted redirect and redeems their own authorization code gets a token that carries the listed host, and so reads the group. The owner accepted this. A group that needs more is marked `local_only`: only registered confidential clients on the local instance read it.
- It does not stop an approved frontend from sending text to its model provider or keeping it in chat history. See [AI consumption](../architecture/ai-consumption.md) and the [Open WebUI guide](open-webui.md).

## What the model does not do

- Approval is not four-eyes: submitters are keys, approvers are people, so they are never the same actor, but the policy does not demand a second approver.
- A compromised `kh serve` process holds the passwords of all database roles and can publish; the `kh_review` role protects against defects in the MCP path, not against a stolen process. Keep the host trusted.
- Old chunks of a document stay searchable for a few seconds after a publication until the indexing job swaps them.
