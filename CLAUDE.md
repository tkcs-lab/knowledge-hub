# knowledge-hub

The trusted core of the company knowledge layer: one MCP interface over knowledge of different authority categories, filtered by the
caller's groups inside Postgres. Python package `knowledge_hub`, command line `kh`.

## Layout

- `src/knowledge_hub/`: the hub (`mcp/`, `tools/`, `search/`, `indexer/`, `datasets/`, `panel/`, `setup/`, `cli.py`)
- `web/`: the browser application (React, built into the image)
- `tests/unit/`, `tests/integration/`: pytest suites (`-m unit` is the fast one)
- `deploy/`: the example governance config and a rollback script; the product bundle is in `src/knowledge_hub/distribution/bundle/`
- `docs/`: documentation, see below; `sysml/`, `openspec/`: architecture model and specs
- `.tld/toolkit.yaml`: the tld project profile

## Commands

- `.venv/bin/python -m ruff check .`: lint
- `.venv/bin/python -m pytest -q -m unit`: fast tests
- `.venv/bin/python -m pytest -q`: full tests (the definition of done)
- `npm --prefix web run verify`: the browser application's lint, typecheck, tests and build

## Rules

- Secrets are files (`*_FILE` settings), never variables, chat text or committed values.
- `docs/architecture.md` is generated from `sysml/model/`; change the model with a plan, never the file.
- A change that adds, moves or deletes a doc updates its row in `docs/README.md`.

## Docs

Open [docs/README.md](docs/README.md) first, then only the rows that match your task.
