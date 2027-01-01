"""The YAML examples of the processing guides are valid (plan 163, p39).

Every yaml block of ``processing-profiles.md`` and ``document-enhancement.md`` is loaded the way the product
loads it: a block with ``processing`` or ``policies`` goes into one ``kh.yaml`` (with a base of people and
groups) through the configuration models, each profile of it is resolved by the converter's resolver for every
content type it declares, and a block with ``converter`` is a ``deployment.yaml`` checked by its model. A
block with any other top-level key fails, so an example cannot be written that nothing checks.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from kh_convert.profiles.inventory import Inventory, load_manifest
from kh_convert.profiles.resolve import resolve
from kh_convert.profiles.security import SecurityPolicy
from knowledge_hub.config import parse_config
from knowledge_hub.distribution.config import DeploymentConfig

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
GUIDES = ("docs/guides/processing-profiles.md", "docs/guides/document-enhancement.md")
FENCE = re.compile(r"^```yaml\n(.*?)^```", re.S | re.M)
INVENTORY = Inventory(load_manifest(ROOT / "convert" / "models.json"))
GATED = SecurityPolicy(vlm_available=True, gate_route="docvlm")
BASE: dict[str, Any] = {
    "people": {"ann": "ann@example.org"},
    "groups": {
        "eng": {"members": ["ann"], "approvers": ["ann"]},
        "ops": {"members": ["ann"], "approvers": ["ann"]},
    },
}
KH_KEYS = {"processing", "policies"}


def blocks(guide: str) -> list[dict[str, Any]]:
    text = (ROOT / guide).read_text(encoding="utf-8")
    found = [yaml.safe_load(m.group(1)) for m in FENCE.finditer(text)]
    assert found, f"{guide} has no yaml example"
    assert all(isinstance(b, dict) for b in found), f"{guide}: an example is not a mapping"
    return found


def all_blocks() -> list[tuple[str, dict[str, Any]]]:
    return [(guide, block) for guide in GUIDES for block in blocks(guide)]


def test_every_example_is_a_kh_yaml_or_a_deployment_yaml_block() -> None:
    for guide, block in all_blocks():
        keys = set(block)
        assert keys <= KH_KEYS or keys == {"version", "converter"}, f"{guide}: unknown keys {sorted(keys)}"


def _kh_yaml() -> dict[str, Any]:
    data: dict[str, Any] = {**BASE, "processing": {"defaults": {}, "profiles": {}}, "policies": {}}
    for _guide, block in all_blocks():
        if set(block) <= KH_KEYS:
            processing = block.get("processing", {})
            data["processing"]["defaults"].update(processing.get("defaults", {}))
            data["processing"]["profiles"].update(processing.get("profiles", {}))
            data["policies"].update(block.get("policies", {}))
    return data


def test_the_kh_yaml_examples_load_together() -> None:
    config = parse_config(_kh_yaml())
    assert config.processing.profiles, "the guides define no profile"
    assert config.policies, "the guides define no policy"


def _resolved(config_data: dict[str, Any]) -> dict[str, dict[str, bool]]:
    """profile -> content type -> sends_pages, for every content type its recognition names."""
    profiles = config_data["processing"]["profiles"]
    out: dict[str, dict[str, bool]] = {}
    for name in profiles:
        types = _types(name, profiles)
        assert types, f"profile {name} names no content type"
        out[name] = {
            t: resolve(name, t, profiles, policy=GATED, inventory=INVENTORY).sends_pages
            for t in sorted(types)
        }
    return out


def _types(name: str, profiles: dict[str, Any], seen: tuple[str, ...] = ()) -> set[str]:
    body = profiles.get(name) or {}
    found = set((body.get("recognition") or {}).keys())
    parent = body.get("extends")
    if parent and parent in profiles and parent not in seen:
        found |= _types(parent, profiles, (*seen, name))
    elif parent and not found:
        found = {"application/pdf"}  # a built-in preset: its PDF reading is what the example changes
    return found


def test_every_profile_example_resolves() -> None:
    resolved = _resolved(_kh_yaml())
    assert resolved


def test_a_profile_that_sends_pages_is_used_only_as_an_enhancement_profile() -> None:
    data = _kh_yaml()
    sends = {n for n, by_type in _resolved(data).items() if any(by_type.values())}
    assert sends, "no example shows a profile that sends pages"
    for name, policy in data["policies"].items():
        assert policy.get("processing") not in sends, (
            f"policy {name} processes with a profile that sends pages"
        )
        chosen = (policy.get("enhancement") or {}).get("profile")
        if chosen in data["processing"]["profiles"]:
            assert chosen in sends, f"policy {name}: the enhancement profile {chosen} sends no pages"
    assert not (set(data["processing"]["defaults"].values()) & sends)


def test_every_deployment_example_validates() -> None:
    found = [b for _guide, b in all_blocks() if "converter" in b]
    assert len(found) >= 2, "the enhancement guide shows a direct and a router arrangement"
    routers = set()
    for block in found:
        config = DeploymentConfig.model_validate(block)
        assert config.converter.enhancement.enabled
        routers.add(config.converter.enhancement.router)
    assert routers == {"none", "bifrost"}
