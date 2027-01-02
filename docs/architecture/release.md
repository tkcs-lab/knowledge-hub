# Release architecture

One release operation builds or reuses the converter image, writes its digest into the release metadata of the hub image, tests the installed product and publishes the GitHub release last, after one approval. Source files hold only the declarative converter definition; the digest, the fingerprint and the source commit are generated, carried by the product and never committed.
Read this when you change the release workflow or the converter build (plan 121).

## Source versus release metadata

| Kind | File | Lifecycle |
|---|---|---|
| Source (Git) | `src/knowledge_hub/distribution/components.json` | Edited by developers: the converter's repository, Dockerfile, Docling version, platforms, `build_epoch` and the list of input globs. |
| Source (Git) | `Dockerfile.convert`, `convert/*.in`, `convert/*.txt`, `src/kh_convert/**` | The converter's build inputs. |
| Source (Git) | `scripts/release_metadata.py`, `scripts/release_tag.sh`, `.github/workflows/release.yml` | Release tooling. |
| Generated, never committed | `src/knowledge_hub/distribution/release.json` | Written by the release workflow into the build context before the hub image and the wheel are built. Gitignored, shipped as package data. |
| Published | the hub image (carries `release.json`), the release asset `VERSIONS.json`, the converter image | Immutable once the GitHub release is published. |

`release.json` holds `product`, `source_commit` and `converter` (`digest`, `image`, `fingerprint`, `version`, `docling`, `platforms`). `converter` is `null` only in a dry run that found no approved converter. `versions.py` reads the file at import and refuses a malformed one at once, so a broken release build cannot start. In a source build the file does not exist: `kh distribution version` prints `null` for `converter_image`, `converter_digest`, `converter_version`, `converter_fingerprint` and `source_commit`, and enabling the converter fails with `deployment.yaml: converter.enabled needs a published converter image; this build carries no release metadata: install a released version or set converter.image`.

`python3 scripts/release_metadata.py check` (run by CI and by the release) validates the definition: the schema, the key set, the platforms, `build_epoch`, that every input glob matches a file, that the Dockerfile is an input, that every `COPY` source of the Dockerfile is covered by an input, that the Docling version equals the pin in `convert/requirements.txt`, and that no `release.json` sits in the source tree.

## The fingerprint and `build_epoch`

The fingerprint is a SHA-256 over a version line, the whole converter definition (so a change of platforms, repository, Docling pin or `build_epoch` changes it) and, for every file that the input globs match (sorted, without `__pycache__` and `.pyc`), its relative path and content hash. `python3 scripts/release_metadata.py fingerprint` prints it.

- `release.yml` is not an input: editing the workflow must not rebuild an image that takes about 90 minutes per platform.
- Floating upstream content (Debian packages, the tokenizer snapshot) is covered only by the definition in `Dockerfile.convert`. One fingerprint maps to exactly one image for ever. To refresh the upstream content with unchanged files, raise `build_epoch` in `components.json`.
- A changed fingerprint means the next release builds a new converter; `khctl upgrade` then prints the converter hint and the operator runs `kh reprocess` (see the [runbook](../guides/runbook.md)).
- `kh_convert.__version__` is informational; nothing enforces a bump.

## Identity, reuse and trust

- The identity of a converter is the registry manifest digest of its image index: never a local image ID and never a tag. `release.json` and the released `VERSIONS.json` record it.
- The tag `ghcr.io/tkcs-lab/knowledge-hub-convert:fp-<fingerprint>` is the lookup key for reuse. Only the approved `publish` job creates it and it never moves. Reuse is trusted only through `fp-*`.
- Trust in `fp-*` equals write access to the repository or to the package. Registry tags are mutable, so any workflow of this repository that holds `packages: write`, or any write-scoped token, could create or overwrite `fp-<fingerprint>`; the offline self-test proves that the image runs, not where it came from. The approval summary `reusing the approved converter` is only as strong as that. Package write access is granted per repository, not per workflow, so it is the boundary that counts. `main` needs branch protection and the tags `v*` a tag ruleset. The owner accepted this residual risk. Attestation of the converter digest is a possible later hardening.
- A run that finds no approved image builds each platform natively, self-tests it with `--network none`, pushes it by digest with the fingerprint label `org.tkcs.kh-convert.fingerprint` and the OCI `revision` and `source` labels, pulls the pushed digest and self-tests again, then joins both under the run-scoped tag `cand-<fingerprint>-<run id>-<attempt>`. These pushes happen before the approval because the hub image must embed the digest before it can be tested. They make nothing reusable or installable.
- A run that finds an approved image checks, for every declared platform on a native runner, that the index has the platform, that the pulled image has the platform's architecture and the fingerprint label, and that the offline self-test passes. It builds nothing.
- Rejected designs: two approvals (component, then product); a bot commit of the digest; resolving the converter from the network at install time (render runs with `--network none` and rollback would depend on the registry).

## Model pins and the inventory

The converter image carries the models of staged document processing (plan 163), pinned so that one fingerprint still maps to one image:

| Pin | Where | Effect |
|---|---|---|
| Docling 2.159.2 and docling-core 2.110.0 (docling-parse, docling-ibm-models, transformers pinned with hashes) | `components.json`, `convert/requirements*.txt` | A changed Docling pin changes the fingerprint; a test checks the definition against `requirements.txt`. PyTorch comes from the CPU index with hashes (`requirements-torch.txt`). |
| The model inventory | `convert/models.json` (an input glob, so a change rebuilds the converter) | Per repository the 40-character commit and the SHA-256 and size of each file: the layout models (heron, egret-large), TableFormer and TableFormerV2, the form field classifier, the bge-m3 tokenizer, the Tesseract best data and its TSV configuration (read by the OCR of the evidence checks; recognition reads the Debian language data that `Dockerfile.convert` pins, with hashes in `kh_convert/profiles/ocr_data.py`); the Granite document model is listed `external` with no files, because it runs on the model server. |
| Fetch at build | `convert/fetch_models.py` | A wrong size or hash, a revision that is not a commit, an unsafe path or an extra file fails the build; the inventory manifest is written into the image and nothing is downloaded at run time. |
| Check at start and in profiles | `kh_convert/profiles/security.py` | The service verifies the files of the inventory at start; a profile that names a model or revision outside it is `model_unavailable`, and a preset whose model is missing is listed `available: false`. A model used by a profile is part of the recognition fingerprint. |

`kh processing catalog` and `GET /v2/catalog` carry the catalogue hash of the installed Docling; a new Docling version means a new review of the catalogue (the test suite names each new option that has no recorded class) and new pins here.

**Checkpoints.** `.github/workflows/converter-checkpoint.yml` builds the image on both platforms for a branch named `claude/*--*-checkpoint*`, runs the self-test (`kh_convert.selftest --stages`, with `--network none`) and `scripts/checkpoint_extra.sh`, reads the repository only and pushes nothing; `convert/checkpoints.json` records each run (commit, run id, platforms, image size). The image is about 2.9 GB on amd64. A checkpoint is not a release: the release workflow is unchanged and still builds, self-tests and approves the converter as above. The image job of `ci.yml`, the 0.13.1 upgrade job and the enhancement route in the distribution job have not run on the tree that closed plan 163.

## Tags and retention

| Tag | Created by | Moves? |
|---|---|---|
| `knowledge-hub-convert:cand-<fp>-<run>-<attempt>` | `converter-candidate`, before the approval | Never (new per run). |
| `knowledge-hub-convert:fp-<fp>` | `publish`, after the approval | Never. |
| `knowledge-hub-convert:hub-<V>` | `publish` | Never: it keeps every converter that a release references tagged. |
| `knowledge-hub:<V>` | `publish` | Only while no GitHub release `v<V>` is published (a retry rebuilds the hub with a new digest). |

`scripts/release_tag.sh REPO TAG DIGEST immutable|movable` points a tag at a digest. In `immutable` mode an existing tag must already point at that digest, otherwise it exits 1 and moves nothing; `movable` moves it. Only `knowledge-hub:<V>` is moved, and only through `movable`.

Retention: there is no registry cleanup job. **Never delete tagged versions of `knowledge-hub` or `knowledge-hub-convert`, and never delete untagged versions of either package by hand**: platform manifests are untagged children of a tagged index, so deleting one breaks the image. `cand-*` tags of runs that were never approved may be deleted after 30 days.

## The jobs

The workflow is `.github/workflows/release.yml`. Its job names start with `release-` so the green-checks step ignores the workflow's own earlier attempts. `concurrency: release` serializes runs.

| Job | Runs | Effect |
|---|---|---|
| `validate` | always | Runs `check` and `plan`, checks the changelog heading, stops when `v<V>` is already published, requires an existing tag `v<V>` to point at this commit, and requires every other check of the commit green with the named ci checks present. |
| `converter-resolve` | always | Looks up `fp-<fingerprint>` and prints the index digest or nothing. A registry error other than not-found fails the job. |
| `converter` (amd64, arm64) | always | Reuse: pull, verify, offline self-test. Otherwise build and self-test offline; when not a dry run, push by digest and self-test the pushed digest. |
| `converter-candidate` | not a dry run, nothing reused | Creates the `cand-*` index and verifies it against both pushed digests. |
| `hub` | always | Writes the release metadata, builds both platforms, checks `distribution version` of each image and of the wheel; when not a dry run pushes by digest, verifies its platforms and runs `--help` and `distribution version` on each pushed platform. Provenance and SBOM are off so a pushed digest is exactly the manifest that was tested. |
| `product-test` | always | Pulls the converter digest as the runner user, then runs `scripts/ci_distribution.sh` with the pushed hub digest (a dry run builds it locally from the same metadata) and with the converter fixture when a converter digest exists; `khctl version` must then show the source commit and the converter digest. |
| `publish` | not a dry run, `release` environment | Re-checks that the version is unreleased; creates `fp-<fingerprint>` (when a candidate was built), `hub-<V>` and `:<V>`; builds `VERSIONS.json`, the wheel, `SHA256SUMS` and `kh.example.yaml`; creates the tag `v<V>` if missing; deletes stale drafts; creates a draft release with every asset; compares asset names and sizes; publishes the draft as its last step. |

The converter push steps also set provenance and SBOM off, for the same reason as the hub: otherwise each pushed digest would be an index with an attestation entry and the digest check of `converter-candidate` would compare a child with an index. `.dockerignore` excludes `*.egg-info`, `build` and `dist` so the hub push reuses the cache of the tested build.

## Failure and retry

| Failure | What exists afterwards | Retry |
|---|---|---|
| Converter build or self-test | Nothing new, or untagged digests. | Run again: same fingerprint, builds again. |
| Registry push, missing platform, bad digest | Untagged digests or a `cand-*` tag. | Run again; nothing is reusable until approved. |
| Hub build, metadata check, product test | A candidate converter, an untagged hub digest. | Run again on the same commit. A code fix is a new commit and a new release run. |
| Approval rejected | The same as above. | Run again later. |
| `publish` partway | Possibly `fp-*`, `hub-<V>`, `:<V>`, the tag `v<V>`, a draft. | "Re-run failed jobs" or a new run: immutable tags are confirmed, `:<V>` moves, the tag is kept, drafts are replaced. The release becomes visible only by the final publish step. If the attempt reached the tagging of `hub-<V>` but failed before the tag `v<V>` exists, a later run for the same version from a new commit with changed converter inputs is refused after the approval by the immutable-tag check, so a partly published version needs a version bump when the converter inputs change. |

A version is released only when its GitHub release is published. A tag, an image tag or a draft alone does not make it released, and a published version is never replaced.

## Dry run

A dry run (`dry_run` true, the default) pushes nothing, tags nothing and creates no release. It runs `validate`, resolves the converter, and builds and self-tests the hub image and the converter (or verifies the reused one). If no approved converter exists it builds and self-tests the converter, but the product test runs with the converter off, because a digest that was never pushed cannot be proven. The summary of `converter-resolve` says `reusing the approved converter` or `no approved converter for these inputs: building one`.

## Reproducibility and rollback

- Install: `docker run --rm ghcr.io/tkcs-lab/knowledge-hub:<V> distribution export | sudo tar -x -C <home>`, set `converter.enabled: true`, run `khctl setup`. The release notes (an Images block) and the asset `VERSIONS.json` give `knowledge-hub:<V>@sha256:...` for an operator who wants to compare with `docker buildx imagetools inspect`.
- Upgrade and rollback use the same commands as before. Each release directory carries its own `VERSIONS.json` and each hub image its own `release.json`, so the converter digest follows the release in use, and `hub-<V>` keeps that converter in the registry.
- `khctl version` and `kh distribution version` list `source_commit`, `converter_digest` and `converter_fingerprint`.
- Changing the converter: edit its inputs and merge; the next release builds it. Raise `build_epoch` to rebuild with unchanged files.

## The owner-applied workflow file

`.github/workflows/release.yml` is a guarded workflow file: no automated change may edit it. The proposed file is kept in the repository under `docs/plans/121/release.yml` and tested with the scripts it calls; the product owner copies it to `.github/workflows/release.yml` in one pull request and merges it. A change to the release workflow later is applied by the owner by hand in the same way. `tests/unit/test_release_files.py` checks the live file once it holds this design.
