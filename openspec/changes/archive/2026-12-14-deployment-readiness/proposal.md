## Why

The product distribution assumes it owns an Ollama container and a hand-built converter image, and it assumes `/opt/knowledge-hub`. The first real deployment is a shared Ubuntu host that uses an existing Ollama on another machine, a published converter image, an install directory under `/srv`, and Open WebUI as an MCP client. Today an unreachable embedding service also breaks `search` instead of falling back to full text, and embedding jobs give up after about five minutes of outage.

## What Changes

- `deployment.yaml` gets an `embedding` block with the modes managed and external; in external mode no Ollama container, image or volume is used and nothing is ever pulled or changed on the external service unless the operator allows a model pull.
- `khctl setup` checks an external endpoint (reachable, model present, 1024 dimensions) and `khctl status` reports it on its own line; a model change is reported until chunks are re-embedded.
- Embedding outages never break search and never exhaust embedding jobs.
- The converter image is published with a version and a digest that the release records; `converter.enabled` turns it on; it has a health check and its memory and CPU come from `deployment.yaml`.
- The hub, PostgreSQL and Garage get configurable memory limits.
- `khctl` finds its install directory from its own location.
- `deployment.yaml` can add redirect URIs and limit the OAuth scopes, so Open WebUI connects with per-user OAuth.

## Capabilities

### Modified Capabilities

- `distribution`: embedding modes, converter image, resource limits, install directory.
- `oauth-server`: deployment-configured redirect URIs and scopes.
- `document-indexing`: embedding outages and model changes.
- `mcp-search-and-read`: the embedding guard covers an unreachable service.

## Impact

The distribution (`deployment.yaml`, `compose.yaml`, `khctl`, status), the embedding providers, the index worker, `kh requeue-embeddings`, the converter image and its publishing workflow, the OAuth settings, and the guides.
