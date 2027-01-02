"""Render the cases of CASES and write them as JSON (fix-8 F13).

The golden file render_main.json was taken from origin/main (commit in its "_source" key) with:

    git worktree add /tmp/main origin/main
    cd /tmp/main && PYTHONPATH=src python <this file>/take_render.py out.json

It uses only the public render API, so it runs on any tree. Synthetic values only.
"""

from __future__ import annotations

import json
import sys

from knowledge_hub.config import parse_config
from knowledge_hub.distribution.config import load_deployment
from knowledge_hub.distribution.render import render

OIDC = "{issuer: 'https://sso.example.com', client_id: cid, allowed_domains: [example.com]}"
HUB = f"hub: {{public_url: 'https://kh.example.com', oidc: {OIDC}, web_app: true}}\n"
KH_GROUPS = {
    "people": {"ann": "ann@example.com"},
    "groups": {
        "eng": {"members": ["ann"], "approvers": ["ann"]},
        "ops": {"members": ["ann"], "approvers": ["ann"]},
    },
}
CASES: dict[str, str] = {
    "default": "",
    "converter": "converter: {image: 'kh-convert:1.0.0'}\n",
    "external_embedding": "embedding: {mode: external, url: 'http://mac.lan:11434/', model: 'bge-m3'}\n",
    "panel": f"panel: {{enabled: true, public_url: 'https://p.example.com', oidc: {OIDC}}}\n",
    "local_hub": HUB
    + "local_hub: {enabled: true, public_url: 'https://kb-local.example.internal',\n"
    "  allowed_hosts: [kb2.internal:8082]}\n",
    "picture_description": "converter: {image: 'kh-convert:1.0.0', picture_description: {enabled: true, "
    "url: 'https://gw.lan/v1/chat/completions', model: m, groups: [eng, ops]}}\n",
}


def render_cases() -> dict[str, dict[str, str]]:
    out = {}
    for name, text in CASES.items():
        out[name] = render(load_deployment("version: 1\n" + text), parse_config(KH_GROUPS))
    return out


if __name__ == "__main__":
    json.dump(render_cases(), open(sys.argv[1], "w"), indent=1, sort_keys=True)
