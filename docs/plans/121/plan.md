# Plan 121: one release operation for the whole product

> Historical record once merged: read it only to understand why a change was made.

## Summary

**Use it:** The product owner merges the change, starts the `release` workflow once (with `/tld:release`, or from Actions with `dry_run` false), approves the `release` environment once, and installs the released version. The workflow reuses the converter image when its build inputs are unchanged, or builds, self-tests and pushes a new one, and pins it by digest inside the released hub image. With `converter.enabled: true`, `khctl setup`, `up`, `upgrade` and `rollback` use that release's converter. `khctl version` shows the source commit and the converter digest and fingerprint. Nothing is committed after publication.

**Scope:** `converter.lock.json`, the inputs-hash and pin-check scripts and `convert-release.yml` go. A declarative `components.json`, a stdlib script `scripts/release_metadata.py` (fingerprint, generated gitignored `release.json`), `versions.py`, a tag helper, a converter-enabled product test and a new `release.yml` replace them. The owner applies `release.yml` by hand (guarded workflow); the exact file is `docs/plans/121/release.yml`. User-visible: `kh distribution version` gains `converter_fingerprint` and `source_commit` (null in a build without release metadata); the render error for an unpinned converter changes; releases gain a `VERSIONS.json` asset and an Images block in the notes; the upgrade hint prints 12-character converter fingerprints. Hub runtime, knowledge model, governance, UI, Ollama modes and the architecture model do not change.

**Security:** Converter images are pushed before the approval under a run-scoped `cand-*` tag; only the approved publish job creates the tag later releases trust (3.5). Version and retention tags are immutable once released (3.6). The diff changes `.github/workflows/ci.yml` and deletes `.github/workflows/convert-release.yml`.

**Performance:** A release with unchanged converter inputs skips the converter build of about 90 minutes per platform and only pulls and self-tests it. The release adds an installed-product test of about 60 minutes.

**Review focus:** the trust and tag rules, `fp-*` only after approval (3.5, 3.6); retry semantics and the draft-then-publish release (3.7); whether the tested hub image is the published one and the product test pulls the converter (3.7, 3.9); the fingerprint inputs and `build_epoch` (3.2); the owner-applied `release.yml` (3.8, 5).

## 1. Goal

Today a release cannot enable the converter, because the source tree pins `"digest": null` and the digest can only get there by a commit made after the converter is published ([#121](https://github.com/tkcs-lab/knowledge-hub/issues/121)). After this plan, Knowledge Hub is released with one operation: the workflow resolves or publishes the converter, generates the release metadata, builds and tests the hub image and the installed product with it, and publishes the release last, after one approval. Operators install one version and set `converter.enabled: true`; every `khctl` command uses the component images of that version.

## 2. Current state

- `src/knowledge_hub/distribution/converter.lock.json:1-11` holds `image`, `version` 0.1.0, `digest` null, `docling`, `platforms` and `inputs_sha256`. `versions.py:23-31` reads it into `CONVERT_IMAGE`, which is `None` while the digest is null; `as_dict()` (`versions.py:34-50`) is what `kh distribution version` prints and what `cli.py:58-59` exports as `releases/<V>/VERSIONS.json`.
- `render.py:111-118` (message at 115-118) refuses `converter.enabled` with "this release pins none: build one and set converter.image" when `CONVERT_IMAGE` is `None`.
- `.github/workflows/convert-release.yml` builds, self-tests and pushes the converter as `ghcr.io/<repo>-convert:<kh_convert.__version__>` behind the `release` environment and prints the digest "the owner pins" (line 5) in `converter.lock.json`: that is the post-publication commit the ask rejects.
- `scripts/convert_inputs_hash.py` hashes `Dockerfile.convert`, the two `convert/requirements*.txt` and `src/kh_convert/**` into `inputs_sha256`; `ci.yml:151-152` (`convert-image` job) and `tests/unit/test_converter_lock.py:53-59` fail until the hash is committed and `kh_convert.__version__` is bumped. `scripts/check_release_pins.py` is a pin check used only by `tests/unit/test_check_release_pins.py`.
- `.github/workflows/release.yml` (guarded: `release.workflow` in `.tld/toolkit.yaml`, so no agent may edit it, not even through the protected-change flow) builds the hub image with whatever `converter.lock.json` says, pushes it by digest before the approval, and after the approval tags `:<V>`, creates `v<V>` and the GitHub release in one step (`release.yml:184-217`). It never checks that `v<V>` is unreleased, and a failure after the tag leaves a tag without a release that blocks a retry.
- `khctl` (`bundle/khctl:33-35`, `461-468`, `498`) pulls `ghcr.io/tkcs-lab/knowledge-hub:<V>` by tag and runs `distribution export/render/version` from it; `khctl version` (`khctl:518-525`) prints `distribution version` of the current release. The upgrade hint (`khctl:475-478`) compares `converter_version`.
- `scripts/ci_distribution.sh:9,31,35` always builds `knowledge-hub:ci` from the checkout and installs `tests/fixtures/distribution/deployment.ci.yaml` (converter off).
- `tests/unit/test_release_files.py:7,38-42` pins the current `release.yml` job set `{build, publish}`.
- The distribution spec (`openspec/specs/distribution/spec.md:170-187`) requires a version bump for every converter input change.

**Root cause.** Release-generated information (the registry digest) is stored in a source-controlled file that the build reads, and the component is published by a different operation than the product. Any design that keeps the digest in Git needs a commit after publication.

## 3. Design

### 3.1 What lives where

| Kind | File | Lifecycle |
|---|---|---|
| Source (Git) | `src/knowledge_hub/distribution/components.json` | edited by developers; declarative converter definition |
| Source (Git) | `Dockerfile.convert`, `convert/*.in`, `convert/*.txt`, `src/kh_convert/**` | unchanged |
| Source (Git) | `scripts/release_metadata.py`, `scripts/release_tag.sh`, `.github/workflows/release.yml` | release tooling |
| Generated (never committed) | `src/knowledge_hub/distribution/release.json` | written by the release workflow into the build context before the hub image and wheel are built; gitignored; package data (`pyproject.toml` already ships `distribution/*.json`) |
| Published | the hub image (carries `release.json`), the release asset `VERSIONS.json` (adds the hub digest), the converter image | immutable once the GitHub release is published |

`components.json`, exactly:

```json
{
 "schema": 1,
 "converter": {
  "repository": "ghcr.io/tkcs-lab/knowledge-hub-convert",
  "dockerfile": "Dockerfile.convert",
  "docling": "2.156.0",
  "platforms": [
   "linux/amd64",
   "linux/arm64"
  ],
  "build_epoch": 1,
  "inputs": [
   "Dockerfile.convert",
   "convert/requirements-torch.in",
   "convert/requirements-torch.txt",
   "convert/requirements.in",
   "convert/requirements.txt",
   "src/kh_convert/**/*"
  ]
 }
}
```

`release.json`, generated (`converter` is `null` only in a dry run that found no approved converter):

```json
{
 "converter": {
  "digest": "sha256:<64 hex>",
  "docling": "2.156.0",
  "fingerprint": "<64 hex>",
  "image": "ghcr.io/tkcs-lab/knowledge-hub-convert@sha256:<64 hex>",
  "platforms": ["linux/amd64", "linux/arm64"],
  "version": "<kh_convert.__version__>"
 },
 "product": "<knowledge_hub.__version__>",
 "schema": 1,
 "source_commit": "<40 hex>"
}
```

`kh_convert.__version__` stays as an informational internal version; nothing enforces a bump any more.

### 3.2 The fingerprint

`fingerprint(root)` in `scripts/release_metadata.py`, stdlib only:

1. `conv = components["converter"]`.
2. Files: for each glob in `conv["inputs"]`, `sorted(root.glob(glob))`, keep `is_file()` paths, drop any path with a `__pycache__` part or a `.pyc` suffix; union, as POSIX paths relative to `root`, sorted, deduplicated.
3. `h = hashlib.sha256()`; `h.update(b"kh-convert-fingerprint/1\n")`; `h.update(json.dumps(conv, sort_keys=True, separators=(",", ":")).encode() + b"\n")`; for each file `h.update(f"{rel}\0{sha256(bytes).hexdigest()}\n".encode())`.
4. Return `h.hexdigest()` (64 lowercase hex).

The definition is part of the hash, so a change of platforms, repository, Docling pin or `build_epoch` changes it. `release.yml` is deliberately not an input: editing the workflow must not rebuild a 90-minute image and trigger a corpus reprocess. Floating upstream content (Debian packages, the Hugging Face tokenizer snapshot) is covered only by its definition in `Dockerfile.convert`; reuse means one fingerprint maps to exactly one image for ever, and a developer who wants fresh upstream content bumps `build_epoch` (documented in 3.10).

`check` (CI and release) also proves the inputs cover the build context: every source of every `COPY` line of `conv["dockerfile"]` without `--from` (tokens after `COPY` that do not start with `--`, minus the last token) is an input file or a directory prefix of one.

Rejected: a committed hash (the current `inputs_sha256`) forces a commit for every converter edit and adds nothing the release cannot compute itself; including `release.yml` (rebuilds on workflow edits); registry attestations (`actions/attest-build-provenance`) would add an action whose pinned SHA cannot be checked offline here, and the label plus offline self-test plus approval-only `fp-*` tags already bind the image to its inputs (left as an option in Risks).

### 3.3 `scripts/release_metadata.py` (stdlib only)

Constants: `ROOT = Path(__file__).resolve().parent.parent`; `COMPONENTS = Path("src/knowledge_hub/distribution/components.json")`; `RELEASE = Path("src/knowledge_hub/distribution/release.json")`; `VERSION_FILE = Path("src/knowledge_hub/__init__.py")` (regex `^__version__ = "(\d+\.\d+\.\d+)"$`, multiline); `CONVERT_VERSION_FILE = Path("src/kh_convert/__init__.py")` (regex `^__version__\s*=\s*"([^"]+)"`); `REQUIREMENTS = Path("convert/requirements.txt")` (regex `^docling-slim==(\S+)`); `DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}")`; `LABEL = "org.tkcs.kh-convert.fingerprint"`.

Every function takes `root: Path` where it reads files, so tests use `tmp_path`. `main(argv: list[str]) -> int` with `argparse`, subcommands below; a problem prints one line per problem on stderr and exits 1; usage errors exit 2.

| Subcommand | Function | Output / behaviour | Phase |
|---|---|---|---|
| `check` | `problems(root) -> list[str]` | prints `release metadata: ok` or the problem lines | p1 |
| `fingerprint` | `fingerprint(root) -> str` | prints the hex | p1 |
| `plan` | `release_plan(root) -> dict[str, str]` | prints `version=<V>`, `fingerprint=<hex>`, `converter_repository=<repo>`, one per line in that order | p1 |
| `write --commit SHA [--converter-digest D] --out PATH` | `release_document(root, commit, converter_digest) -> dict` | writes `json.dumps(doc, indent=1, sort_keys=True) + "\n"`; `--commit` must match `[0-9a-f]{40}`, `D` must match `DIGEST_RE` | p1 |
| `verify-index INDEX MANIFEST [--platforms P,P] [--expect PLATFORM=DIGEST]...` | `verify_index(index, manifest, platforms, expect) -> str` | prints `digest=<index digest>` | p2 |
| `check-versions LISTING --commit SHA [--converter-digest D]` | `check_versions(listing, root, commit, converter_digest) -> list[str]` | prints `release versions: ok` | p2 |
| `product-versions LISTING --hub-digest D --out PATH` | `product_versions(listing, hub_digest) -> dict` | writes the asset `VERSIONS.json` | p2 |
| `notes VERSIONS` | `notes(versions) -> str` | prints the Markdown block | p2 |

`problems(root)` returns these exact lines (in this order of checks):

- `release.json exists in the source tree: delete src/knowledge_hub/distribution/release.json` (when `root / RELEASE` exists)
- `components.json: schema must be 1`
- `components.json: converter keys must be build_epoch, dockerfile, docling, inputs, platforms, repository` (exact key set)
- `components.json: platforms must be a non-empty list of linux/<arch>` (each item matches `linux/[a-z0-9]+`, no duplicates)
- `components.json: build_epoch must be a positive integer` (an `int`, not a `bool`, `>= 1`)
- `components.json: input <glob> matches no file`
- `components.json: the dockerfile <dockerfile> is not an input`
- `components.json: <dockerfile> COPY source <src> is not covered by an input`
- `components.json: docling <x> differs from convert/requirements.txt <y>` (`<y>` is `unpinned` when the regex finds none)

`release_document` returns the 3.1 document: `product` from `VERSION_FILE`, `source_commit` the commit, `converter` `None` without a digest, else `{"image": f"{repository}@{digest}", "digest", "fingerprint": fingerprint(root), "version": <CONVERT_VERSION_FILE>, "docling", "platforms"}` from `components.json`. It raises `ValueError` with `--commit must be 40 lowercase hex characters` or `--converter-digest must be sha256:<64 hex>`; `main` prints the message and exits 2.

`verify_index(index, manifest, platforms, expect)`: `index` is the raw OCI index (`imagetools inspect --raw`), `manifest` the `{{json .Manifest}}` descriptor. Errors (raise `ValueError`, `main` prints and exits 1): `not an image index` (mediaType not `application/vnd.oci.image.index.v1+json` or `application/vnd.docker.distribution.manifest.list.v2+json`), `missing platforms: <a>, <b>` (`os/architecture` of the `manifests` entries; default `platforms` is the `components.json` list), `<platform> is <found>, expected <digest>` for each `--expect`, `unexpected digest: <d>` (manifest `digest` not `DIGEST_RE`). Returns the manifest digest.

`check_versions(listing, root, commit, converter_digest)` (listing = `kh distribution version` JSON) returns lines: `source_commit is <x>, expected <commit>`; `product is <x>, expected <V>`; `converter_digest is <x>, expected <D or null>`; `converter_fingerprint is <x>, expected <fingerprint(root) or null>` (null exactly when no digest).

`product_versions(listing, hub_digest)` returns `listing` plus `hub_image_digest: hub_digest` and `hub_image_pinned: f"{listing['hub_image']}@{hub_digest}"`; `hub_digest` must match `DIGEST_RE`.

`notes(versions)` returns:

```
\n## Images\n\n- Hub: `<hub_image_pinned>`\n- Converter: `<converter_image>` (fingerprint `<converter_fingerprint>`)\n- Source commit: `<source_commit>`\n
```

(with `Converter: none` when `converter_image` is null).

### 3.4 `versions.py`

Replace `_CONVERT_LOCK` (lines 23-31) with:

- `_COMPONENTS = json.loads((resources.files("knowledge_hub.distribution") / "components.json").read_text(encoding="utf-8"))`; `CONVERT_REPOSITORY: str`, `CONVERT_PLATFORMS: list[str]`, `DOCLING_VERSION: str` from `_COMPONENTS["converter"]`.
- `class ReleaseMetadataError(ValueError)`.
- `load_release(text: str | None) -> dict | None`: `None` for `None`; otherwise validate and raise `ReleaseMetadataError` with exactly: `release.json: not a JSON object`; `release.json: keys must be converter, product, schema, source_commit`; `release.json: schema must be 1`; `release.json: product <p> differs from this build <__version__>`; `release.json: source_commit must be 40 lowercase hex characters`; `release.json: converter keys must be digest, docling, fingerprint, image, platforms, version` (when not `None`); `release.json: converter digest must be sha256:<64 hex>`; `release.json: converter image must be <CONVERT_REPOSITORY>@<digest>`; `release.json: converter fingerprint must be 64 lowercase hex characters`; `release.json: converter docling <x> differs from components.json <DOCLING_VERSION>`; `release.json: converter platforms differ from components.json`. Invalid JSON raises `release.json: not a JSON object` too.
- `_release_text() -> str | None`: the text of `release.json` from `resources.files(...)`, `None` when it `is_file()` is false.
- `RELEASE = load_release(_release_text())` at import: a broken release build fails at once.
- `SOURCE_COMMIT`, `CONVERT_IMAGE`, `CONVERT_DIGEST`, `CONVERT_VERSION`, `CONVERT_FINGERPRINT`: from `RELEASE`, `None` when there is no file or `converter` is null.
- `as_dict()` keeps every existing key and adds `converter_fingerprint` and `source_commit`. In a build without `release.json`, `converter_image`, `converter_digest`, `converter_version`, `converter_fingerprint` and `source_commit` are `null`.

`render.py:114-118`: the message becomes exactly `deployment.yaml: converter.enabled needs a published converter image; this build carries no release metadata: install a released version or set converter.image`.

### 3.5 Component identity, reuse and trust

- Identity is the registry manifest digest of the converter's image index (never a local image ID, never a tag). `release.json` and the released `VERSIONS.json` record it.
- `ghcr.io/tkcs-lab/knowledge-hub-convert:fp-<fingerprint>` is the lookup key for reuse. Only the approved `publish` job creates it, and never moves it (`release_tag.sh ... immutable`). Reuse is trusted only through `fp-*`.
- A run without an approved image builds each platform natively, self-tests it with `--network none`, pushes it by digest with the label `org.tkcs.kh-convert.fingerprint=<fp>` and the OCI `revision`/`source` labels, pulls the pushed digest and self-tests again, then joins both under the run-scoped tag `cand-<fp>-<run_id>-<attempt>`. These pushes happen before the approval (as the hub digest push already does today) because the hub image must embed the digest before it can be tested; they make nothing reusable or installable.
- Reuse verification, per declared platform on a native runner: the index has every declared platform (`verify-index`), the pulled image has the platform's architecture and the fingerprint label, and the offline self-test passes.
- Rejected: two approvals (component then product); a bot commit of the digest; resolving the converter at install time from the network (render runs with `--network none`; rollback would depend on the registry API).

### 3.6 Tags and retention

| Tag | Created by | Moves? |
|---|---|---|
| `knowledge-hub-convert:cand-<fp>-<run>-<attempt>` | `converter-candidate`, before approval | never (new per run) |
| `knowledge-hub-convert:fp-<fp>` | `publish`, after approval | never |
| `knowledge-hub-convert:hub-<V>` | `publish` | never: keeps every converter a release references tagged |
| `knowledge-hub:<V>` | `publish` | only while no GitHub release `v<V>` is published (a retry rebuilds the hub with a new digest) |

`scripts/release_tag.sh REPO TAG DIGEST immutable|movable`, exactly:

```bash
#!/usr/bin/env bash
# Point REPO:TAG at REPO@DIGEST (plan 121). immutable: an existing tag must already point at DIGEST.
# movable: an existing tag is moved. Prints what it did; exits 1 on any mismatch.
set -euo pipefail
[ $# -eq 4 ] || { echo "usage: release_tag.sh REPO TAG DIGEST immutable|movable" >&2; exit 2; }
repo="$1"; tag="$2"; digest="$3"; mode="$4"
case "$mode" in immutable | movable) ;; *) echo "release_tag.sh: mode must be immutable or movable" >&2; exit 2 ;; esac
printf '%s\n' "$digest" | grep -Eq '^sha256:[0-9a-f]{64}$' || { echo "release_tag.sh: $digest is not a digest" >&2; exit 2; }
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
current() {
  if docker buildx imagetools inspect "$repo:$tag" --format '{{json .Manifest}}' >"$tmp/m.json" 2>"$tmp/err"; then
    python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["digest"])' "$tmp/m.json"
  elif grep -qi "not found" "$tmp/err"; then
    echo ""
  else
    cat "$tmp/err" >&2; exit 1
  fi
}
now="$(current)"
if [ "$now" = "$digest" ]; then echo "$repo:$tag already points at $digest"; exit 0; fi
if [ -n "$now" ] && [ "$mode" = immutable ]; then
  echo "$repo:$tag points at $now, not $digest: refusing to move it" >&2; exit 1
fi
docker buildx imagetools create --prefer-index=false -t "$repo:$tag" "$repo@$digest"
after="$(current)"
[ "$after" = "$digest" ] || { echo "$repo:$tag points at $after after tagging, expected $digest" >&2; exit 1; }
echo "$repo:$tag -> $digest"
```

Retention: there is no registry cleanup job, and none is added. The runbook states the rule: never delete a tagged version of `knowledge-hub` or `knowledge-hub-convert`, and never delete untagged versions of either package by hand (platform manifests are untagged children of a tagged index). `cand-*` tags of runs that were never approved may be deleted after 30 days.

### 3.7 The release workflow, failure and retry

The full proposed file is [`docs/plans/121/release.yml`](release.yml). Job names start with `release-` so the green-checks step ignores this workflow's own earlier attempts.

| Job | Runs | Effect |
|---|---|---|
| `validate` | always | `check`, `plan`, the changelog heading, no published `v<V>` (else stop), an existing tag `v<V>` must point at this commit, every other check green and the named ci checks present |
| `converter-resolve` | always | looks up `fp-<fp>`; prints the index digest or nothing (a registry error other than not-found fails) |
| `converter (amd64, arm64)` | always | reuse: pull, verify, offline self-test; else build and offline self-test, and when not a dry run push by digest and self-test the pushed digest |
| `converter-candidate` | not dry run, nothing reused | `cand-*` index, verified against both pushed digests |
| `hub` | always | `write` the release metadata, build both platforms, check `distribution version` of each image and of the wheel, and when not a dry run push by digest (`provenance: false`, `sbom: false`, so a pushed digest is the manifest that was tested), verify its platforms, and run `--help` and `distribution version` on each pushed platform |
| `product-test` | always | pulls the converter digest as the runner user (khctl runs as root and the converter package may still be private), then `scripts/ci_distribution.sh` with `KH_CI_IMAGE` the pushed hub digest (dry run: built locally from the same metadata) and the converter fixture when a converter digest exists; then `khctl version` must show the commit and the converter digest |
| `publish` | not dry run, `release` environment | still unreleased; `fp-<fp>` (when a candidate was built), `hub-<V>`, `:<V>`; `VERSIONS.json`, `kh.example.yaml`, wheel, `SHA256SUMS`; tag `v<V>` if missing; delete stale drafts; create a draft with all assets; compare asset names and sizes; publish the draft as the last step |

| Failure | What exists afterwards | Retry |
|---|---|---|
| converter build or self-test | nothing new, or untagged digests | run again: same fingerprint, builds again |
| registry push, missing platform, bad digest | untagged digests or a `cand-*` tag | run again; nothing is reusable until approved |
| hub build, metadata check, product test | candidate converter, untagged hub digest | run again on the same commit (fix the code first: that is a new commit and a new release run) |
| approval rejected | same as above | run again later |
| `publish` partway | possibly `fp-*`, `hub-<V>`, `:<V>`, tag `v<V>`, a draft | "Re-run failed jobs" or a new run: immutable tags are confirmed, `:<V>` moves, the tag is kept, drafts are replaced; the release is published only by the final PATCH |

The converter push steps also set `provenance: false` and `sbom: false`: otherwise each pushed digest is an index with an attestation entry and the `--expect` check of `converter-candidate` would compare a child digest with an index digest. The wheel step builds in the checkout, so `.dockerignore` gets `*.egg-info`, `build` and `dist`: the hub push must reuse the cache of the tested build, not rebuild it with build output in the context.

A dry run pushes nothing, tags nothing and creates no release; if no approved converter exists it builds and self-tests the converter but the product test runs with the converter off (it cannot prove a digest that was never pushed). `concurrency: release` serializes runs.

### 3.8 The owner-applied workflow file

`.github/workflows/release.yml` is the profile's guarded release workflow: no phase edits it. Phase p2 keeps `docs/plans/121/release.yml` in step with the scripts and tests it, and `tests/unit/test_release_files.py` checks the live file once it holds the new design (the live file is chosen when it contains `scripts/release_metadata.py`, otherwise the plan copy). The owner copies the file in one pull request (manual step ma1). Until then the current `release.yml` keeps working exactly as today (it reads none of the removed files and ships `converter_image: null`).

### 3.9 `khctl`, CI and the product test

- `bundle/khctl:475-478` becomes, exactly:

  ```sh
  oc="$(version_key "$H/current/VERSIONS.json" converter_fingerprint)"
  nc="$(version_key "$NEW_REL/releases/$target/VERSIONS.json" converter_fingerprint)"
  [ "$oc" != null ] || oc=""
  [ -z "$nc" ] || [ "$nc" = null ] || [ "$nc" = "$oc" ] ||
    echo "khctl: the converter changes from $(printf '%.12s' "${oc:-none}") to $(printf '%.12s' "$nc"); run \"kh reprocess\" as docs/guides/runbook.md says"
  ```

  `tests/support/fake_docker.sh`: `FAKE_CONVERTER_VERSION` is replaced by `FAKE_CONVERTER_FINGERPRINT`, which adds `"converter_fingerprint": "<value>",` to the exported `VERSIONS.json` (same position).
- `scripts/ci_distribution.sh`: line 9 becomes `export KHCTL_IMAGE="${KH_CI_IMAGE:-knowledge-hub:ci}"`; add `DEPLOYMENT="$ROOT/${KH_CI_DEPLOYMENT:-tests/fixtures/distribution/deployment.ci.yaml}"` after it; line 31 becomes `if [ -n "${KH_CI_IMAGE:-}" ]; then docker pull "$KHCTL_IMAGE"; else docker build -t "$KHCTL_IMAGE" "$ROOT"; fi`; line 35 installs `"$DEPLOYMENT"`. Defaults keep the CI job unchanged.
- `tests/fixtures/distribution/deployment.converter.yaml`, exactly:

  ```yaml
  # The release product test (plan 121): the CI defaults with the converter of the release enabled.
  version: 1
  hub:
    bind_address: 127.0.0.1
    port: 8080
  panel:
    enabled: false
  converter:
    enabled: true
  resources:
    converter_memory: 4g
    converter_cpus: 2
  ```
- `ci.yml` `convert-image` job: the step `Converter inputs match the lock file` becomes two steps, `Source definitions` (`python3 scripts/release_metadata.py check`) and `Fingerprint` (`python3 scripts/release_metadata.py fingerprint`), each with `set -euo pipefail`. Nothing else in `ci.yml` changes. Pull request CI therefore validates the definitions, builds and self-tests the converter and runs both distribution jobs without publishing anything.
- `.gitignore` gets `src/knowledge_hub/distribution/release.json`; `.dockerignore` gets the lines `*.egg-info`, `build` and `dist`.

### 3.10 Operations after this plan

- Install: `docker run --rm ghcr.io/tkcs-lab/knowledge-hub:<V> distribution export | sudo tar -x -C <home>`, set `converter.enabled: true`, `khctl setup`. The release notes and the asset `VERSIONS.json` give `knowledge-hub:<V>@sha256:...` for an operator who wants to compare (`docker buildx imagetools inspect`).
- Upgrade and rollback: unchanged commands; each release directory carries its own `VERSIONS.json` and its hub image carries its own `release.json`, so the converter digest follows the release in use; `hub-<V>` keeps that converter in the registry.
- Changing the converter: edit its inputs and merge; the next release builds it. Bump `build_epoch` in `components.json` to rebuild with unchanged files (new Debian packages or tokenizer snapshot).

### 3.11 The spec change

`openspec/changes/single-release-operation/` (committed with this plan; `tld ops spec validate --change single-release-operation` exits 0) modifies "Published converter image" (scenarios: Enabling needs only configuration; Release without a published converter; Image and enabled switch exclude each other; Unchanged converter inputs are reused; Converter change needs a version change (its scenario title is kept because a modified requirement must keep its scenarios; the body now says the fingerprint changes); Component listing names the release inputs) and adds "One release operation" (scenarios: Dry run publishes nothing; Failed release is not published; Published version is not replaced).

No architecture model change: no component, port or dependency changes; the release tooling is not part of the runtime model.

## 4. ADRs

Not used in this repository (no `docs.adr_dir`).

## 5. Manual steps

The release workflow is guarded, so its change and the first release that needs it on `main` happen around the feature merge. implement lists ma1 and ma2 as unchecked items in the feature pull request; ma1's pull request is opened before the feature merges and merged right after it; ma2 is a follow-up tracked on #121 that cannot gate the feature pull request, because it needs the new version and the merged workflow.

### Before implementation

None.

### After implementation

**ma1 - Apply the release workflow (about 10 minutes).**

1. Open [docs/plans/121/release.yml on the feature branch](https://github.com/tkcs-lab/knowledge-hub/blob/feature/single-release-operation/docs/plans/121/release.yml) and read it; the design is section 3.7 of this plan.
2. On your machine: `git fetch origin && git switch -c chore/release-workflow-121 origin/main`.
3. `git show origin/feature/single-release-operation:docs/plans/121/release.yml > .github/workflows/release.yml` (after the feature merged: `git show origin/main:docs/plans/121/release.yml > .github/workflows/release.yml`).
4. `git commit -am "ci: one release operation (plan 121)" && git push -u origin chore/release-workflow-121`, then open the pull request at [compare](https://github.com/tkcs-lab/knowledge-hub/compare/main...chore/release-workflow-121).
5. Merge it right after the feature pull request. You see `ci` green on it; the `release` workflow is not run by a pull request.
6. Report: `ma1: pass` with the pull request link.

**ma2 - First release, dry run first (with the next version; about 3 hours the first time, because the converter is built).**

1. Run `/tld:release` as the runbook says; it opens the version pull request and dispatches the dry run and then the release. The dry run must show `no approved converter for these inputs: building one`, both `release-converter` jobs green, `release-converter-candidate` and `release-publish` skipped, `release-hub` and `release-product-test` green, and no new version in [the converter package](https://github.com/orgs/tkcs-lab/packages/container/package/knowledge-hub-convert) or [the hub package](https://github.com/tkcs-lab/knowledge-hub/pkgs/container/knowledge-hub).
2. Approve the `release` environment once (the run, "Review deployments").
3. After the first release, open the [package settings](https://github.com/orgs/tkcs-lab/packages/container/knowledge-hub-convert/settings): set visibility to Public (operators pull without a login, like the hub image) and under "Manage Actions access" make sure `tkcs-lab/knowledge-hub` has Write. The release itself does not need this: the product test pulls the converter with the run's own login.
4. Check on any host: `docker run --rm ghcr.io/tkcs-lab/knowledge-hub:<V> distribution version` shows a `converter_digest` and `source_commit`, and `docker pull ghcr.io/tkcs-lab/knowledge-hub-convert:hub-<V>` works without a login.
5. On the release after that (no converter change): the `release-converter-resolve` summary says `reusing the approved converter`.
6. Report: `ma2: pass` with the release link, or the first red job and its last 20 log lines.

## 6. Risks and open questions

- **`imagetools` error text.** `converter-resolve` and `release_tag.sh` treat an error containing `not found` as a missing tag. If the first dry run (ma2) fails there with a different text, adjust the grep in both; the workflow fails closed meanwhile.
- **`--prefer-index=false` digest.** `release_tag.sh` verifies that the new tag resolves to the same digest; if buildx rewrote the index, publish stops with `points at ... after tagging` and nothing is published. Fallback: tag from the child digests and record the new digest (a follow-up plan).
- **Floating upstream content.** Debian packages and the tokenizer snapshot are not pinned; reuse makes an approved image permanent, and `build_epoch` refreshes it. Pinning the Hugging Face revision is a separate change.
- **Hub pulled by tag.** `khctl` still pulls `knowledge-hub:<V>`; the tag is immutable after publication by rule (3.6), and the digest is in the release notes. Digest-pinned pulls in `khctl` are out of scope.
- **Pre-approval pushes.** Converter and hub digests and `cand-*` tags exist before approval; nothing trusts them. If the owner wants no push before approval, the converter push moves behind a second approval (rejected in 3.5 for one approval per release).
- **Attestations.** Build provenance attestations could later replace the label check; not needed for this plan.
- **A worker sees** `versions.py` raising at import in the test suite: a stray `src/knowledge_hub/distribution/release.json` exists in the working tree; delete it, never commit it. A worker who finds that `kh distribution version` output or `test_distribution_cli.py` depends on `converter_version` being a string stops with `status=blocked` and names the test.
- **First run lookups.** GHCR may answer a lookup on a package that was never published with `denied`, which `converter-resolve` and `release_tag.sh` do not treat as missing; the run then fails closed at `converter-resolve`. Fallback: extend the grep in both with the text the log shows and run again. `validate` also treats any API error on its release and tag lookups as "not there"; the run still fails closed later (a 422 at the tag or the release).
- **Disk.** The converter is several GB and is held in the buildx cache, loaded into Docker and pulled again after the push; if `ubuntu-24.04` runs out of space, add a free-disk step to the `converter` job.
- **Required ci check names.** `validate` requires `web`, `convert-image (amd64|arm64)`, `distribution`, `distribution-external` in addition to today's four; if ci.yml renames a job, the release stops with the missing name.

## Implementation manifest

```yaml
plan_slug: single-release-operation
feature_branch: feature/single-release-operation
tracking_issue: 121
spec_change: single-release-operation
max_parallel: 1
manual_before: []
manual_after:
  - id: ma1-apply-release-workflow
    title: Copy docs/plans/121/release.yml to .github/workflows/release.yml in one pull request and merge it right after the feature
    why: release.yml is the guarded release workflow; no agent may change it, and the one release operation lives there
  - id: ma2-first-release
    title: Dry run, then release the next version with one approval, make the converter package public, and check reuse on the release after
    why: only a dispatched run on main exercises the registry lookups, the converter build and the installed-product test, and proves the digest reaches an installed product without a commit
verify_after_merge:
  - .venv/bin/python -m pytest -q -m unit -k release
  - .venv/bin/python -m pytest -q -m unit -k khctl
final_checks:
  - "`tld plan deviations check --file docs/plans/121/deviations.md --plan docs/plans/121/plan.md --all` exits 0"
  - "CHANGELOG.md has entries under ## [Unreleased] and no new version heading"
  - "`tld ops docs-index check --profile .tld/toolkit.yaml` exits 0"
  - "`tld ops spec validate --profile .tld/toolkit.yaml` exits 0 and openspec/changes/single-release-operation does not exist"
phases:
  - id: p1-release-metadata
    title: Declarative converter definition, fingerprint and generated release metadata
    depends_on: []
    complexity: M
    touches:
      - src/knowledge_hub/distribution/components.json
      - src/knowledge_hub/distribution/converter.lock.json
      - src/knowledge_hub/distribution/versions.py
      - src/knowledge_hub/distribution/render.py
      - scripts/release_metadata.py
      - scripts/convert_inputs_hash.py
      - scripts/check_release_pins.py
      - .github/workflows/convert-release.yml
      - .github/workflows/ci.yml
      - .gitignore
      - .dockerignore
      - tests/unit/test_release_metadata.py
      - tests/unit/test_components.py
      - tests/unit/test_converter_lock.py
      - tests/unit/test_check_release_pins.py
      - tests/unit/test_distribution_render.py
    brief: |
      Read first: README.md, docs/plans/121/plan.md sections 3.1-3.4 and 3.9, docs/reference/distribution.md
      Verify: `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q -m unit` (create the venv with
      `python3 -m venv --upgrade-deps .venv && .venv/bin/python -m pip install -e ".[dev]"` if it is missing).
      1. Create src/knowledge_hub/distribution/components.json with exactly the JSON of plan 3.1.
      2. Create scripts/release_metadata.py (stdlib only, executable, module docstring naming plan 121) with the
         constants, `fingerprint`, `problems`, `release_plan`, `release_document` and `main` with the subcommands
         `check`, `fingerprint`, `plan` and `write` exactly as plan 3.2 and 3.3 say (messages verbatim). Leave the
         p2 subcommands out.
      3. Rewrite the converter part of src/knowledge_hub/distribution/versions.py as plan 3.4 says
         (`ReleaseMetadataError`, `load_release`, `_release_text`, the constants, `as_dict` with the two new keys).
      4. src/knowledge_hub/distribution/render.py:114-118: the message of plan 3.4, verbatim.
      5. `git rm` src/knowledge_hub/distribution/converter.lock.json, scripts/convert_inputs_hash.py,
         scripts/check_release_pins.py, .github/workflows/convert-release.yml, tests/unit/test_converter_lock.py and
         tests/unit/test_check_release_pins.py.
      6. .github/workflows/ci.yml, job `convert-image`: replace the step `Converter inputs match the lock file` with
         the two steps of plan 3.9; change nothing else in the file. Do not edit .github/workflows/release.yml (it
         is guarded): if a test or a grep makes you want to, stop with status=blocked.
      7. .gitignore: add the line `src/knowledge_hub/distribution/release.json`. .dockerignore: add the lines `*.egg-info`, `build` and `dist`.
      8. tests/unit/test_release_metadata.py (unit marker), with tmp_path trees like the removed
         test_check_release_pins.py `_tree` helper builds: the fingerprint is stable across two calls; it changes
         when an input file, `build_epoch` or `platforms` changes; it ignores `__pycache__` and `.pyc`; `problems`
         returns each message of plan 3.3 for a tree that breaks exactly that rule and `[]` for a clean tree
         (including a COPY source not covered, and a stray release.json); `release_plan` prints the three keys;
         `release_document` with and without a digest, and its two ValueErrors; `main(["check"])` on the real
         repository returns 0; `main(["write", ...])` output loads with `versions.load_release` (monkeypatch
         `versions.__version__` is not needed: write uses the real version file of the repository root).
      9. tests/unit/test_components.py (unit marker): components.json has the plan 3.1 keys and platforms; its
         docling equals the convert/requirements.txt pin; in this source tree (no release.json) `versions.RELEASE`,
         `CONVERT_IMAGE`, `CONVERT_DIGEST`, `CONVERT_FINGERPRINT` and `SOURCE_COMMIT` are None and `as_dict()` has
         `converter_fingerprint` and `source_commit` set to None; `load_release` returns the dict for a valid
         document and raises `ReleaseMetadataError` with each message of plan 3.4 for a document that breaks
         exactly that rule.
      10. tests/unit/test_distribution_render.py: update the expected message in
         `test_converter_enabled_without_a_published_image` to the plan 3.4 text, and keep the monkeypatched value
         of `test_converter_enabled_uses_the_pinned_image` in the `repo@sha256:<64 hex>` form. If another test
         fails because it read the removed lock file or the old `as_dict` key set, stop with status=blocked and
         name the test.
      11. `grep -rn "converter.lock\|convert_inputs_hash\|check_release_pins\|inputs_sha256" src scripts tests .github`
         prints nothing; docs are changed in p3, not here.
      Stop with status=blocked if: `kh distribution version` or another test depends on `converter_version` being a
      string in a source build; or `pyproject.toml` package data does not ship `distribution/*.json`.
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_release_metadata.py tests/unit/test_components.py -q passes"
      - ".venv/bin/python -m pytest tests/unit/test_distribution_render.py::test_converter_enabled_uses_the_pinned_image -q passes (scenario: Enabling needs only configuration)"
      - ".venv/bin/python -m pytest tests/unit/test_distribution_config.py -q passes (scenario: Image and enabled switch exclude each other)"
      - ".venv/bin/python -m pytest tests/unit/test_components.py -q passes (scenario: Component listing names the release inputs: as_dict has converter_fingerprint and source_commit)"
      - "grep -c egg-info .dockerignore prints 1"
      - "python3 scripts/release_metadata.py check prints `release metadata: ok` and exits 0"
      - "python3 scripts/release_metadata.py plan prints exactly the lines version=, fingerprint=, converter_repository="
      - "test ! -e src/knowledge_hub/distribution/converter.lock.json && test ! -e .github/workflows/convert-release.yml"
      - "grep -rn \"converter.lock\\|convert_inputs_hash\\|check_release_pins\\|inputs_sha256\" src scripts tests .github prints nothing"
      - "grep -n \"release_metadata.py check\" .github/workflows/ci.yml matches"
      - "grep -n \"this build carries no release metadata: install a released version or set converter.image\" src/knowledge_hub/distribution/render.py matches (scenario: Release without a published converter)"
      - ".venv/bin/python -m ruff check . passes"
  - id: p2-release-pipeline
    title: Index and listing checks, the tag helper, the product test inputs, the khctl hint and the release workflow tests
    depends_on: [p1-release-metadata]
    complexity: M
    touches:
      - scripts/release_metadata.py
      - scripts/release_tag.sh
      - scripts/ci_distribution.sh
      - tests/fixtures/distribution/deployment.converter.yaml
      - src/knowledge_hub/distribution/bundle/khctl
      - tests/support/fake_docker.sh
      - docs/plans/121/release.yml
      - tests/unit/test_release_metadata.py
      - tests/unit/test_release_tag.py
      - tests/unit/test_release_files.py
      - tests/unit/test_khctl_upgrade.py
      - tests/unit/test_distribution_fixtures.py
    brief: |
      Read first: README.md, docs/plans/121/plan.md sections 3.3, 3.5-3.9, docs/plans/121/release.yml
      Verify: `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q -m unit`.
      1. scripts/release_metadata.py: add `verify_index`, `check_versions`, `product_versions`, `notes` and the
         subcommands `verify-index`, `check-versions`, `product-versions` and `notes` exactly as plan 3.3 says.
      2. Create scripts/release_tag.sh with exactly the text of plan 3.6, mode 0755.
      3. scripts/ci_distribution.sh: the three edits of plan 3.9, nothing else.
      4. Create tests/fixtures/distribution/deployment.converter.yaml with exactly the text of plan 3.9; extend
         tests/unit/test_distribution_fixtures.py so it loads with the deployment config loader like
         deployment.ci.yaml does and has `converter.enabled` true.
      5. src/knowledge_hub/distribution/bundle/khctl: replace lines 475-478 with the block of plan 3.9;
         tests/support/fake_docker.sh: FAKE_CONVERTER_VERSION becomes FAKE_CONVERTER_FINGERPRINT as plan 3.9 says
         (also in its header comment).
      6. tests/unit/test_khctl_upgrade.py: `test_upgrade_hints_a_converter_change` uses
         FAKE_CONVERTER_FINGERPRINT="0123456789ab" + "c" * 52 and expects
         `khctl: the converter changes from none to 0123456789ab; run`; the no-hint test writes
         `"converter_fingerprint": "<same value>"` into the installed VERSIONS.json; add a case where the installed
         value is `null` and the hint says `from none to`.
      7. tests/unit/test_release_metadata.py: cases for each `verify_index` error and the success path (an OCI
         index and a Docker manifest list), `check_versions` (ok, each mismatch, null converter), `product_versions`
         (adds the two keys, refuses a bad digest), `notes` (with and without a converter).
      8. tests/unit/test_release_tag.py (unit marker): run scripts/release_tag.sh with a fake `docker` first on
         PATH (a tmp_path shell script that keeps tags in a state file: `buildx imagetools inspect REPO:TAG
         --format ...` prints `{"digest": "<d>"}` or writes `ERROR: REPO:TAG: not found` to stderr and exits 1;
         `buildx imagetools create --prefer-index=false -t REPO:TAG REPO@D` records D). Cases: a new tag is created;
         the same digest exits 0 without `create`; immutable refuses a different digest with exit 1 and the
         `refusing to move it` text; movable moves it; another inspect error exits 1; a bad mode or digest exits 2.
      9. Rewrite tests/unit/test_release_files.py: `WORKFLOW` is `.github/workflows/release.yml` when its text
         contains `scripts/release_metadata.py`, else `docs/plans/121/release.yml`. Tests: only the `dry_run` input,
         boolean, default true; top-level permissions `{contents: read}`; concurrency group `release` with
         cancel-in-progress false; the job set is exactly validate, converter-resolve, converter,
         converter-candidate, hub, product-test, publish; every job `name` starts with `release-`; only `publish`
         has an environment and it is `release`; the jobs with `packages: write` are exactly converter,
         converter-candidate, hub, publish; `TLD_RELEASE_TOKEN` appears only in publish; publish and
         converter-candidate `if` contain `inputs.dry_run == false`; every step whose `with.outputs` contains
         `push=true` has an `if` containing `inputs.dry_run == false`; `fp-` appears only in the converter-resolve and
         publish jobs (search the parsed YAML of each job, comments excluded); both converter push steps and the hub push step set
         `provenance: false` and `sbom: false`; the last step of publish contains `draft=false` and the step that runs `gh release create`
         passes `--draft`; `release_tag.sh` with `movable` appears only once and with `$HUB`; the converter matrix
         arches equal the components.json platforms; every `run` starts with `set -euo pipefail`; every `uses` is
         `actions/<name>@v4` or pinned to a 40-hex SHA; no `:latest` and no `skip_checks`; every script the file
         calls (`scripts/release_metadata.py <sub>`, `scripts/release_tag.sh`, `scripts/ci_distribution.sh`)
         exists and each `release_metadata.py` subcommand it names is one `main` accepts.
      10. If a test shows docs/plans/121/release.yml disagrees with the scripts (an option name, an output key), fix
         the workflow copy to match plan 3.3 and 3.6, and list each change in your report. Do not edit
         .github/workflows/release.yml.
      Stop with status=blocked if: the deployment config loader rejects the converter fixture's keys; or
      fake_docker.sh is used by other tests that need FAKE_CONVERTER_VERSION.
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_release_metadata.py tests/unit/test_release_tag.py tests/unit/test_release_files.py -q passes (scenarios: Dry run publishes nothing, Published version is not replaced, Failed release is not published, Unchanged converter inputs are reused, Converter change needs a version change)"
      - ".venv/bin/python -m pytest tests/unit/test_khctl_upgrade.py tests/unit/test_distribution_fixtures.py -q passes"
      - "grep -n \"converter_fingerprint\" src/knowledge_hub/distribution/bundle/khctl matches"
      - "grep -n \"KH_CI_IMAGE\" scripts/ci_distribution.sh matches"
      - "test -x scripts/release_tag.sh"
      - "git diff --quiet origin/main -- .github/workflows/release.yml"
      - ".venv/bin/python -m ruff check . passes"
  - id: p3-docs-and-spec
    title: Release and operations docs, changelog, docs index and the spec archive
    depends_on: [p2-release-pipeline]
    complexity: M
    touches:
      - docs/architecture/release.md
      - docs/guides/runbook.md
      - docs/guides/deployment.md
      - docs/guides/document-processing.md
      - docs/reference/distribution.md
      - docs/README.md
      - README.md
      - CHANGELOG.md
      - openspec/**
    brief: |
      Read first: README.md, docs/README.md, docs/plans/121/plan.md (all of section 3 and section 5),
      docs/plans/121/deviations.md, docs/guides/runbook.md section "Releasing", docs/guides/deployment.md section on
      the converter
      1. Create docs/architecture/release.md (`# Release architecture`, a summary of at most 3 lines, under 400
         lines): source versus release metadata (plan 3.1), the fingerprint and `build_epoch` (3.2), identity, reuse
         and trust (3.5), tags and retention including "never delete tagged versions or untagged versions by hand"
         (3.6), the jobs and the failure and retry tables (3.7), what a dry run does, reproducibility and rollback
         (3.10), and the owner-applied workflow file (3.8). Write it in your own words from the plan; reconcile with
         deviations.md. Never name the removed files (the lock file, the inputs-hash and pin-check scripts or the
         old converter workflow): describe the design as it is.
      2. docs/guides/runbook.md, "Releasing": rewrite it to the product owner's three steps (merge; `/tld:release`
         or dispatch `release` with dry_run; approve the `release` environment once) plus what the dry run and the
         release show, the release assets (wheel, SHA256SUMS, kh.example.yaml, VERSIONS.json) and that a version is
         released only when its GitHub release is published; replace the sentence about protected-change pull
         requests with: changes to `.github/workflows/release.yml` are applied by the owner by hand. In "Upgrade",
         the hint text becomes `khctl: the converter changes from <old> to <new>; run "kh reprocess" as
         docs/guides/runbook.md says` with <old>/<new> the first 12 characters of the converter fingerprints. Link
         docs/architecture/release.md.
      3. docs/guides/deployment.md (the converter section), docs/guides/document-processing.md (converter upgrade)
         and docs/reference/distribution.md (`khctl version` / `kh distribution version` keys: add
         converter_fingerprint and source_commit, null in a build without release metadata): make them true.
         README.md: only if it names a removed file.
      4. docs/README.md: add under Architecture the row
         `- [Release architecture](architecture/release.md) - source definitions versus generated release metadata, the converter fingerprint, reuse, tags, retention, failure and retry of the one release operation; read when you change the release workflow or the converter build.`
         and keep the Guides runbook row true.
      5. CHANGELOG.md under `## [Unreleased]`: one entry saying a release now builds or reuses the converter and
         pins its digest in the release with no commit afterwards, `khctl version` names the source commit and the
         converter fingerprint and digest, and the owner applies the new release workflow (plan 121). No version
         heading.
      6. `grep -rn "converter.lock\|convert-release\|convert_inputs_hash\|check_release_pins\|inputs_sha256" docs README.md CHANGELOG.md --exclude-dir=plans`
         prints nothing except CHANGELOG lines under released versions.
      7. Spec: (1) reconcile openspec/changes/single-release-operation/ with docs/plans/121/deviations.md so the
         deltas describe what was built; (2) `git diff --quiet $(git merge-base HEAD origin/main) origin/main --
         openspec/specs` must exit 0, otherwise stop with status=blocked; (3) `tld ops spec archive --profile
         .tld/toolkit.yaml single-release-operation`; (4) `tld ops spec validate --profile .tld/toolkit.yaml` must
         exit 0; (5) `grep -rn "TBD" openspec/specs` must print nothing; (6) commit the moved change and the updated
         specs.
      8. `tld ops docs-index check --profile .tld/toolkit.yaml` until it exits 0.
    acceptance:
      - "test -f docs/architecture/release.md and its line count is below 400"
      - "grep -n \"architecture/release.md\" docs/README.md matches"
      - "`tld ops docs-index check --profile .tld/toolkit.yaml` exits 0"
      - "`tld ops spec validate --profile .tld/toolkit.yaml` exits 0 and openspec/changes/single-release-operation does not exist"
      - "grep -n \"Component listing names the release inputs\" openspec/specs/distribution/spec.md matches"
      - "grep -n \"One release operation\" openspec/specs/distribution/spec.md matches"
      - "grep -rn \"converter.lock\\|convert-release\\|inputs_sha256\" docs/guides docs/reference docs/architecture prints nothing"
      - "the Unreleased section of CHANGELOG.md names plan 121"
```
