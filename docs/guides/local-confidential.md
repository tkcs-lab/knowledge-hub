# Local confidential consumer guide

How to run an isolated Open WebUI that reads local-only knowledge from the private hub address and has no other way out. For the operator of the hub. The design is in plan 128, 3.7 and 3.8; the general Open WebUI steps are in the [Open WebUI guide](open-webui.md).

## What you get

`deploy/open-webui-local/` holds two services:

- `open-webui` (`ghcr.io/open-webui/open-webui:v0.14.3`) sits only on the compose network `inside`, which is `internal: true`: it has no route to the internet or to your LAN. It has its own volume `open-webui-local-data`, so chats and uploads are not shared with a cloud-connected installation.
- `gateway` (`nginx:1.28-alpine`) sits on `inside` and `outside`. It publishes the web UI on `127.0.0.1:${WEBUI_PORT}` (your private TLS proxy serves that at `WEBUI_URL`) and forwards with `stream` to exactly two destinations: `${OLLAMA_HOST}:${OLLAMA_PORT}` and `${HUB_UPSTREAM}:443`. `HUB_PRIVATE_HOST`, the private hub name, is a network alias of the gateway on `inside`, so the application connects to the gateway under the hub's name and TLS (and its certificate) runs end to end.

**`HUB_UPSTREAM` must not be `HUB_PRIVATE_HOST`.** Docker resolves the alias to the gateway itself inside the container, so forwarding to it would loop. Set `HUB_UPSTREAM` to the address of the private hub listener (an IP, or a DNS name that is another name than the alias and that resolves when the gateway starts). `check.sh` refuses to run if they are equal. Deviation from plan 3.8, which forwarded to `${HUB_PRIVATE_HOST}:443`.

The hub has no Open WebUI specific code. A local model that fails is an error: there is no fallback to another model.

## Steps

1. **Register the client.** On the hub host, with the callback URL Open WebUI will show for the server (see step 5; it is built from `WEBUI_URL`):
   `kh client create --name "Open WebUI local" --redirect-uri <callback> --out secret-file`
   The file holds two lines, `client_id: …` and `client_secret: …`. It is shown once; keep it as a file with mode 0600.
2. **Configure.** Copy `env.example` to `env` and set `WEBUI_URL`, `OLLAMA_HOST`, `OLLAMA_PORT`, `HUB_PRIVATE_HOST`, `HUB_UPSTREAM` and `HUB_PUBLIC_HOST`. If the certificate of `HUB_PRIVATE_HOST` comes from a private CA, set `HUB_CA_FILE` to the CA file on the host and add `SSL_CERT_FILE=/certs/hub-ca.pem` to `env`; otherwise it must be publicly trusted. Put `WEBUI_SECRET_KEY=<random>` in a separate `secrets.env` (mode 0600, never committed). Do not put the client secret in either file or in a variable; you paste it into Open WebUI in step 5.
3. **Start.** `docker compose --env-file env --env-file secrets.env up -d`. Point your private proxy at `127.0.0.1:${WEBUI_PORT}`.
4. **Check the egress.** `bash check.sh` (see below). Do not continue until it prints `check: ok`.
5. **Add the MCP server.** In Admin Settings, Integrations, add an MCP (Streamable HTTP) server with URL `https://<HUB_PRIVATE_HOST>/mcp` and authentication "OAuth 2.1 (static)": the `client_id` and `client_secret` of the file. Copy the callback URL Open WebUI shows and, if it differs from the one you registered, create a new client with it and revoke the first. In the same place turn off Direct Connections and user tool servers: direct connections are made by the person's **browser**, outside this network, so the environment setting alone is not enough.
6. **Move n8n feeds.** Feeds of a local-only group use `http://knowledge-hub-local:8080`; the public `/mcp` refuses them.
7. **Release gate ma4.** Before you mark real groups `local_only`, run the canary test of plan 128 (a synthetic group, the member finds the document in the local Open WebUI and the non-member does not, the public connector finds nothing, stopping Ollama makes the chat fail without sending anything elsewhere, and Ollama's cloud-backed models are off on the Ollama host). `check.sh` again after stopping Ollama.

## Settings that are confirmed

`env.example` sets, and the names were found in the Open WebUI 0.14.3 source: `ENABLE_PERSISTENT_CONFIG=false`, `ENABLE_SIGNUP=false`, `ENABLE_OPENAI_API=false`, `ENABLE_WEB_SEARCH=false`, `ENABLE_CODE_EXECUTION=false`, `ENABLE_CODE_INTERPRETER=false`, `ENABLE_IMAGE_GENERATION=false`, `ENABLE_COMMUNITY_SHARING=false`, `ENABLE_VERSION_UPDATE_CHECK=false`, `OFFLINE_MODE=true`, `RAG_EMBEDDING_ENGINE=ollama`, `OLLAMA_BASE_URL` through the gateway and `TOOL_SERVER_CONNECTIONS=[]`.

**Unconfirmed:** `ENABLE_DIRECT_CONNECTIONS=false`. Its name was not found in the source, so treat it as a request and turn the setting off in the admin UI as well (step 5). The network isolation does not depend on any of these names; they reduce what the application tries.

## check.sh

Run on the host. It executes inside the `open-webui` container and requires that the gateway (Ollama) and `HUB_PRIVATE_HOST:443` connect, that a verified HTTPS request to `https://<HUB_PRIVATE_HOST>/.well-known/oauth-authorization-server` succeeds (this proves the forward reaches the hub and the certificate is trusted), and that `1.1.1.1:443`, `8.8.8.8:53`, `api.openai.com:443`, `huggingface.co:443`, `github.com:443` and `HUB_PUBLIC_HOST:443` do not. Any other result exits 1.

## What this does not protect against

- The hub proves the client and the path, not the model behind them. A trusted but misconfigured consumer can leak.
- An Ollama host that offers cloud models defeats the gateway; turn them off there (ma4 step 5). This is not verified here.
- Text a person copies out of a chat, and anything the browser sends elsewhere (direct connections, extensions), is outside this network.
- A stolen token works inside the private network until it expires or is revoked.
- Anyone who can reach the private listener can try to sign in: keep it to the consumer host and staff devices.

## Rotating the secret

`kh client rotate <client_id> --out new-secret-file` writes a new secret; the old one stops working. Paste the new `client_secret` into the MCP server in Open WebUI and delete the file. Revoke a client with `kh client revoke <client_id>`. `WEBUI_SECRET_KEY` is rotated by editing `secrets.env` and restarting; people sign in again.
