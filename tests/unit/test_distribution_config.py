import pytest

from knowledge_hub.distribution import versions
from knowledge_hub.distribution.config import DeploymentError, load_deployment, memory_bytes

pytestmark = pytest.mark.unit

OIDC = "{issuer: 'https://sso.example.com', client_id: c, allowed_domains: [example.com]}"


def err(text: str) -> list[str]:
    with pytest.raises(DeploymentError) as exc:
        load_deployment(text)
    return str(exc.value).splitlines()


def test_defaults():
    cfg = load_deployment("version: 1\n")
    assert (cfg.hub.bind_address, cfg.hub.port, cfg.panel.port, cfg.panel.enabled) == (
        "127.0.0.1",
        8080,
        8081,
        False,
    )
    assert (cfg.backup.keep, cfg.resources.ollama_memory, cfg.public_bind) == (7, "3g", False)


def test_version_required_and_one():
    assert err("hub: {port: 1}\n") == ["deployment.yaml: version: Field required"]
    assert err("version: 2\n")[0].startswith("deployment.yaml: version:")


def test_unknown_key_refused():
    assert err("version: 1\nhub: {colour: red}\n") == [
        "deployment.yaml: hub.colour: Extra inputs are not permitted"
    ]
    assert err("version: 1\nextra: 1\n") == ["deployment.yaml: extra: Extra inputs are not permitted"]


def test_non_loopback_needs_public_bind():
    text = "version: 1\nhub: {bind_address: 10.0.0.5}\n"
    assert err(text) == [
        "deployment.yaml: hub.bind_address 10.0.0.5 is not loopback; set public_bind: true to publish on it"
    ]
    assert load_deployment(text + "public_bind: true\n").hub.bind_address == "10.0.0.5"
    assert load_deployment("version: 1\nhub: {bind_address: '::1'}\n").hub.bind_address == "::1"


def test_bind_address_must_be_ip():
    assert err("version: 1\nhub: {bind_address: example.com}\n") == [
        "deployment.yaml: hub.bind_address example.com is not an IPv4 or IPv6 address"
    ]


def test_port_range():
    assert err("version: 1\nhub: {port: 0}\n")[0].startswith("deployment.yaml: hub.port:")
    assert err("version: 1\npanel: {port: 70000}\n")[0].startswith("deployment.yaml: panel.port:")


def test_review_page_was_renamed():
    assert err("version: 1\nhub: {review_page: true}\n") == [
        "deployment.yaml: hub.review_page was renamed to hub.web_app"
    ]


def test_web_app_needs_oidc():
    assert err("version: 1\nhub: {web_app: true}\n") == [
        "deployment.yaml: hub.web_app needs hub.public_url and hub.oidc"
    ]
    ok = f"version: 1\nhub: {{web_app: true, public_url: 'https://kh.example.com', oidc: {OIDC}}}\n"
    assert load_deployment(ok).hub.web_app


def test_panel_enabled_needs_oidc():
    assert err("version: 1\npanel: {enabled: true}\n") == [
        "deployment.yaml: panel.enabled needs panel.public_url and panel.oidc"
    ]
    ok = f"version: 1\npanel: {{enabled: true, public_url: 'https://p.example.com', oidc: {OIDC}}}\n"
    assert load_deployment(ok).panel.enabled


@pytest.mark.parametrize(
    "url", ["http://kh.example.com", "https://kh.example.com/x", "https://kh.example.com/"]
)
def test_public_url_must_be_https_without_path(url):
    assert err(f"version: 1\nhub: {{public_url: '{url}'}}\n") == [
        "deployment.yaml: hub.public_url must be an https URL without a path"
    ]
    assert err(f"version: 1\npanel: {{public_url: '{url}'}}\n") == [
        "deployment.yaml: panel.public_url must be an https URL without a path"
    ]


def test_google_issuer_needs_hosted_domains():
    oidc = "{issuer: 'https://accounts.google.com', client_id: c, allowed_domains: [example.com]}"
    assert err(f"version: 1\nhub: {{oidc: {oidc}}}\n") == [
        "deployment.yaml: hub.oidc.hosted_domains is required for a Google issuer"
    ]
    fixed = oidc[:-1] + ", hosted_domains: [example.com]}"
    assert load_deployment(f"version: 1\nhub: {{oidc: {fixed}}}\n").hub.oidc is not None


def test_allowed_domains_must_not_be_empty():
    text = "version: 1\nhub: {oidc: {issuer: 'https://sso.example.com', client_id: c}}\n"
    assert err(text) == ["deployment.yaml: hub.oidc.allowed_domains must not be empty"]


def test_backup_keep_range():
    assert err("version: 1\nbackup: {keep: 0}\n")[0].startswith("deployment.yaml: backup.keep:")
    assert err("version: 1\nbackup: {keep: 366}\n")[0].startswith("deployment.yaml: backup.keep:")


def test_invalid_yaml_and_shape():
    assert err("version: [\n") == ["deployment.yaml: invalid YAML"]
    assert err("- 1\n") == ["deployment.yaml: top level must be a mapping"]


EXT = "version: 1\nembedding: {mode: external, url: 'http://mac.lan:11434', model: bge-m3}\n"
DIGEST = "sha256:" + "ab" * 32


def test_embedding_default_is_managed_and_pinned():
    cfg = load_deployment("version: 1\n")
    assert (cfg.embedding.mode, cfg.embedding.model, cfg.embedding.url) == (
        "managed",
        versions.EMBED_MODEL,
        None,
    )


def test_embedding_external_loads():
    cfg = load_deployment(EXT)
    assert (cfg.embedding.mode, cfg.embedding.url, cfg.embedding.model) == (
        "external",
        "http://mac.lan:11434",
        "bge-m3",
    )


def test_embedding_managed_with_pinned_model_loads():
    cfg = load_deployment(f"version: 1\nembedding: {{mode: managed, model: {versions.EMBED_MODEL}}}\n")
    assert cfg.embedding.model == versions.EMBED_MODEL


def test_embedding_external_needs_url():
    assert err("version: 1\nembedding: {mode: external}\n")[0] == (
        "deployment.yaml: embedding.url is required with embedding.mode external"
    )


def test_embedding_managed_refuses_url():
    assert err("version: 1\nembedding: {url: 'http://x:11434'}\n") == [
        "deployment.yaml: embedding.url is only valid with embedding.mode external"
    ]


def test_embedding_managed_refuses_pull_missing():
    assert err("version: 1\nembedding: {pull_missing: true}\n") == [
        "deployment.yaml: embedding.pull_missing is only valid with embedding.mode external"
    ]


def test_embedding_managed_model_must_be_pinned():
    assert err("version: 1\nembedding: {model: bge-m3}\n") == [
        f"deployment.yaml: embedding.model must be {versions.EMBED_MODEL} with embedding.mode managed"
    ]


def test_embedding_external_model_must_be_bge_m3():
    for model in ("nomic-embed-text", "bge-m3x"):
        text = EXT.replace("model: bge-m3", f"model: {model}")
        assert err(text) == ["deployment.yaml: embedding.model must be a bge-m3 model (1024 dimensions)"]
    assert load_deployment(EXT.replace("model: bge-m3", "model: 'bge-m3:latest'"))


def test_embedding_digest_and_groups_only_external():
    assert err(f"version: 1\nembedding: {{model_digest: '{DIGEST}'}}\n") == [
        "deployment.yaml: embedding.model_digest is only valid with embedding.mode external"
    ]
    assert err("version: 1\nembedding: {groups: [eng]}\n") == [
        "deployment.yaml: embedding.groups is only valid with embedding.mode external"
    ]
    cfg = load_deployment(EXT.replace("}\n", f", model_digest: '{DIGEST}', groups: [eng]}}\n"))
    assert (cfg.embedding.model_digest, cfg.embedding.groups) == (DIGEST, ["eng"])


@pytest.mark.parametrize("group", ["a,b", "Eng", "a b", "", "-x", "x" * 64])
def test_embedding_groups_entry_shape(group):
    out = err(EXT.replace("}\n", f", groups: ['{group}']}}\n"))
    assert out and out[0].startswith("deployment.yaml: embedding.groups")


def test_embedding_digest_shape():
    assert err(EXT.replace("}\n", ", model_digest: nothex}\n"))[0].startswith(
        "deployment.yaml: embedding.model_digest:"
    )


URL_MESSAGE = (
    "deployment.yaml: embedding.url must be an http or https URL without credentials, path, query or fragment"
)


@pytest.mark.parametrize(
    "url",
    ["ftp://mac.lan", "http://", "mac.lan:11434", "http://u:p@mac.lan", "http://mac.lan/x", "http://mac.lan?a=1",
     "http://mac.lan#f", "http://mac.lan:abc", "http://mac.lan:99999", "http://mac.lan:0"],
)  # fmt: skip
def test_embedding_url_refused(url):
    assert err(EXT.replace("http://mac.lan:11434", url)) == [URL_MESSAGE]


@pytest.mark.parametrize("url", ["http://mac.lan:11434/", "https://mac.lan", "http://10.0.0.5:11434"])
def test_embedding_url_accepted(url):
    assert load_deployment(EXT.replace("http://mac.lan:11434", url)).embedding.url == url


def test_converter_enabled_and_image_exclude_each_other():
    assert load_deployment("version: 1\nconverter: {enabled: true}\n").converter.enabled
    assert not load_deployment("version: 1\n").converter.enabled
    lines = err("version: 1\nconverter: {enabled: true, image: 'kh-convert:1'}\n")
    assert any("converter.enabled and converter.image are mutually exclusive" in x for x in lines)


def test_converter_memory_below_3g_refused():
    lines = err("version: 1\nresources: {converter_memory: 2g}\n")
    assert any("resources.converter_memory must be at least 3g" in x for x in lines)
    assert (
        load_deployment("version: 1\nresources: {converter_memory: 3g}\n").resources.converter_memory == "3g"
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("7g", 7516192768), ("7G", 7516192768), ("512", 512), ("5b", 5), ("2k", 2048), ("2m", 2 * 1024**2),
        ("256MB", 256 * 1024**2), ("1kB", 1024), ("1GB", 1024**3), ("1TB", 1024**4), ("3gb", 3 * 1024**3),
    ],
)  # fmt: skip
def test_memory_bytes(text, expected):
    assert memory_bytes(text) == expected


def test_resource_limit_defaults():
    r = load_deployment("version: 1\n").resources
    assert (r.hub_memory, r.postgres_memory, r.garage_memory, r.converter_cpus) == ("3g", "2g", "512m", 4.0)


def test_resource_limits_refused():
    assert err("version: 1\nresources: {converter_cpus: 0.1}\n")[0].startswith(
        "deployment.yaml: resources.converter_cpus:"
    )
    assert err("version: 1\nresources: {postgres_shared_buffers: 3GB}\n") == [
        "deployment.yaml: resources.postgres_shared_buffers must be below resources.postgres_memory"
    ]


def test_oauth_redirect_uris_valid_loads():
    uri = "https://chat.example.com/oauth/clients/mcp:kh/callback"
    dep = load_deployment(f"version: 1\nhub: {{oidc: {OIDC}, oauth_redirect_uris: ['{uri}']}}\n")
    assert dep.hub.oauth_redirect_uris == [uri]
    assert load_deployment("version: 1\n").hub.oauth_redirect_uris == []


@pytest.mark.parametrize(
    "uri",
    [
        "http://chat.example.com/cb",
        "https://chat.example.com/cb?x=1",
        "https://chat.example.com/cb#frag",
        "https://user:pw@chat.example.com/cb",
        "https:///cb",
        "https://a.example.com/a,https://b.example.com",
    ],
)
def test_oauth_redirect_uris_unsafe_refused(uri):
    text = f"version: 1\nhub: {{oidc: {OIDC}, oauth_redirect_uris: ['https://ok.example.com/cb', '{uri}']}}\n"
    msg = "must be an https URL without query, fragment or credentials"
    assert err(text) == [f"deployment.yaml: hub.oauth_redirect_uris[1] {msg}"]


def test_oauth_redirect_uris_need_oidc():
    assert err("version: 1\nhub: {oauth_redirect_uris: ['https://chat.example.com/cb']}\n") == [
        "deployment.yaml: hub.oauth_redirect_uris needs hub.oidc"
    ]


def test_oauth_scopes_default_and_rules():
    assert load_deployment("version: 1\n").hub.oauth_scopes == ["kh:read", "kh:write"]
    assert load_deployment("version: 1\nhub: {oauth_scopes: [kh:read]}\n").hub.oauth_scopes == ["kh:read"]
    assert err("version: 1\nhub: {oauth_scopes: [kh:write]}\n") == [
        "deployment.yaml: hub.oauth_scopes must include kh:read"
    ]
    assert err("version: 1\nhub: {oauth_scopes: [kh:read, kh:admin]}\n")[0].startswith(
        "deployment.yaml: hub.oauth_scopes"
    )


LOCAL_HUB = f"hub: {{public_url: 'https://kh.example.com', oidc: {OIDC}}}\n"


def local(body: str, extra: str = LOCAL_HUB) -> str:
    return f"version: 1\n{extra}local_hub: {{{body}}}\n"


GOOD_LOCAL = "enabled: true, public_url: 'https://kb-local.example.internal'"


def test_local_defaults_off():
    cfg = load_deployment("version: 1\n")
    assert cfg.local_hub.model_dump() == {
        "enabled": False,
        "bind_address": "127.0.0.1",
        "port": 8082,
        "public_url": None,
        "allowed_hosts": [],
        "embedding_is_local": False,
        "web_app": True,
        "read_page": True,
        "mcp": True,
    }


def test_local_enabled_valid_with_private_bind():
    cfg = load_deployment(local(GOOD_LOCAL + ", bind_address: 10.1.2.3"))
    assert cfg.local_hub.enabled and cfg.local_hub.bind_address == "10.1.2.3"


def test_local_unknown_key_refused():
    assert err(local("colour: red")) == ["deployment.yaml: local_hub.colour: Extra inputs are not permitted"]


def test_local_needs_hub_oidc():
    lines = err(local(GOOD_LOCAL, extra=""))
    assert "deployment.yaml: local_hub.enabled needs hub.oidc" in lines


@pytest.mark.parametrize("address", ["0.0.0.0", "::", "8.8.8.8", "kb.internal"])
def test_local_bind_refused(address):
    """Scenario: Unsafe local settings refused."""
    lines = err(local(f"{GOOD_LOCAL}, bind_address: '{address}'"))
    assert any(line.startswith("deployment.yaml: local_hub.bind_address") for line in lines)


def test_local_public_bind_does_not_relax_bind():
    text = "public_bind: true\n" + LOCAL_HUB
    lines = err(local(f"{GOOD_LOCAL}, bind_address: 0.0.0.0", text))
    assert any("local_hub.bind_address" in line for line in lines)


def test_local_port_differs_from_hub_and_panel():
    hub = err(local(f"{GOOD_LOCAL}, port: 8080"))
    assert "deployment.yaml: local_hub.port must differ from hub.port" in hub
    panel = err(local(f"{GOOD_LOCAL}, port: 8081"))
    assert "deployment.yaml: local_hub.port must differ from panel.port" in panel


def test_local_public_url_rules():
    """Scenario: Unsafe local settings refused (the host equals the public one)."""
    assert any(
        line.startswith("deployment.yaml: local_hub.public_url")
        for line in err(local("enabled: true, public_url: 'http://kb.example.internal'"))
    )
    required = "deployment.yaml: local_hub.public_url is required with local_hub.enabled"
    assert required in err(local("enabled: true"))
    same = "enabled: true, public_url: 'https://KH.example.com'"
    assert "deployment.yaml: local_hub.public_url host must differ from hub.public_url" in err(local(same))
    panel_cfg = f"enabled: true, public_url: 'https://kb-local.example.internal', oidc: {OIDC}"
    panel = LOCAL_HUB + f"panel: {{{panel_cfg}}}\n"
    assert "deployment.yaml: local_hub.public_url host must differ from panel.public_url" in err(
        local(GOOD_LOCAL, extra=panel)
    )


def pd(body):
    return f"converter: {{enabled: true, picture_description: {body}}}\n"


ON = "{enabled: true, url: 'http://gw.lan/v1/chat/completions', model: m, groups: [eng]}"


def test_picture_description_defaults_off():
    cfg = load_deployment("version: 1\n").converter.picture_description
    assert cfg.enabled is False
    assert (cfg.timeout_seconds, cfg.max_pictures, cfg.min_area, cfg.max_seconds) == (60, 10, 0.05, 180)
    assert (cfg.max_output_tokens, cfg.max_total_tokens, cfg.reasoning_effort) == (1024, 10000, "none")
    assert (cfg.model_revision, cfg.groups) == ("", [])


def test_picture_description_enabled_valid():
    cfg = load_deployment("version: 1\n" + pd(ON)).converter.picture_description
    assert cfg.enabled and cfg.groups == ["eng"]


def test_picture_description_needs_converter():
    assert err(f"version: 1\nconverter: {{picture_description: {ON}}}\n") == [
        "deployment.yaml: converter.picture_description.enabled needs converter.enabled or converter.image"
    ]
    assert load_deployment(
        f"version: 1\nconverter: {{image: 'kh-convert:1.0.0', picture_description: {ON}}}\n"
    )


def test_picture_description_missing_group_list():
    lines = err("version: 1\n" + pd("{enabled: true, url: 'http://gw/v1', model: m}"))
    assert lines == [
        "deployment.yaml: converter.picture_description.groups needs at least one group "
        "when converter.picture_description.enabled is true"
    ]


def test_picture_description_needs_url_and_model():
    lines = err("version: 1\n" + pd("{enabled: true, groups: [eng]}"))
    assert len(lines) == 2
    assert "picture_description.url is required" in lines[0]
    assert "picture_description.model is required" in lines[1]


@pytest.mark.parametrize(
    "url",
    ["ftp://gw/v1", "http://u:p@gw/v1", "http://gw/v1?k=1", "http://gw/v1#x", "gw/v1", "http://gw:0/v1"],
)
def test_picture_description_url_refused(url):
    lines = err("version: 1\n" + pd(f"{{enabled: true, url: '{url}', model: m, groups: [eng]}}"))
    assert lines == [
        "deployment.yaml: converter.picture_description.url must be an http or https URL "
        "without credentials, query or fragment"
    ]


@pytest.mark.parametrize(
    "field",
    [
        "timeout_seconds: 4", "timeout_seconds: 121", "max_pictures: 0", "max_pictures: 51",
        "min_area: -0.1", "min_area: 1.1", "max_seconds: 9", "max_seconds: 181",
        "max_output_tokens: 63", "max_output_tokens: 4097", "max_total_tokens: 99",
        "max_total_tokens: 100001", "reasoning_effort: max", "groups: [Bad Group]", "prompt: ''",
    ],
)  # fmt: skip
def test_picture_description_limits(field):
    lines = err("version: 1\n" + pd(f"{{{field}}}"))
    assert len(lines) == 1 and "converter.picture_description." in lines[0]


def test_picture_description_unknown_key():
    assert err("version: 1\n" + pd("{colour: red}")) == [
        "deployment.yaml: converter.picture_description.colour: Extra inputs are not permitted"
    ]


def test_picture_description_bounds_accepted():
    body = "{max_seconds: 10, timeout_seconds: 120, max_pictures: 50, min_area: 1, max_total_tokens: 100000}"
    assert load_deployment("version: 1\n" + pd(body))


def test_converter_timeouts_stay_below_the_hub_timeout():
    from knowledge_hub.settings import Settings

    cfg = load_deployment("version: 1\n").converter.picture_description
    default_hub = Settings.model_fields["converter_timeout_seconds"].default
    assert 600 + 30 + cfg.max_seconds + 30 < default_hub
    assert 600 + 30 + 180 + 30 == 840 < 900 == default_hub
    assert Settings.model_fields["processing_document_timeout"].default == 600


def _nets(*items: str) -> str:
    return "hub:\n  networks:\n" + "".join(f"    - {i}\n" for i in items)


def test_networks_default_is_empty():
    assert load_deployment("version: 1\n").hub.networks == []


def test_networks_load():
    cfg = load_deployment("version: 1\n" + _nets("{name: shared.net-1, aliases: [kh-a, b2]}"))
    assert cfg.hub.networks[0].name == "shared.net-1"
    assert cfg.hub.networks[0].aliases == ["kh-a", "b2"]


@pytest.mark.parametrize("name", ["bridge", "host", "none", "default", "knowledge-hub_db"])
def test_networks_reserved_name_refused(name):
    with pytest.raises(DeploymentError) as exc:
        load_deployment("version: 1\n" + _nets(f"{{name: {name}, aliases: [a]}}"))
    assert f"hub.networks[0].name {name} is reserved" in str(exc.value)


@pytest.mark.parametrize(
    "alias",
    ["localhost", "postgres", "garage", "ollama", "kh-convert", "knowledge-hub-panel",
     "kh-private-postgres", "kh-private-garage", "kh-private-ollama", "kh-private-convert",
     "kh-vlm-gate", "kh-private-vlm-gate"],
)  # fmt: skip
def test_networks_reserved_alias_refused(alias):
    with pytest.raises(DeploymentError) as exc:
        load_deployment("version: 1\n" + _nets(f"{{name: n, aliases: [ok, {alias}]}}"))
    assert f"hub.networks[0].aliases: {alias} is reserved" in str(exc.value)


def test_networks_repeated_name_refused():
    with pytest.raises(DeploymentError) as exc:
        load_deployment("version: 1\n" + _nets("{name: n, aliases: [a]}", "{name: n, aliases: [b]}"))
    assert "hub.networks: n is listed twice" in str(exc.value)


@pytest.mark.parametrize(
    "item",
    [
        "{name: '-bad', aliases: [a]}",
        "{name: 'bad name', aliases: [a]}",
        "{name: n, aliases: []}",
        "{name: n}",
        "{name: n, aliases: [Upper]}",
        "{name: n, aliases: ['-x']}",
        "{name: n, aliases: [a, b, c, d, e, f, g, h, i]}",
        "{name: n, aliases: [a], extra: 1}",
    ],
)
def test_networks_shape_refused(item):
    with pytest.raises(DeploymentError):
        load_deployment("version: 1\n" + _nets(item))


def test_networks_at_most_eight():
    ok = [f"{{name: n{i}, aliases: [a{i}]}}" for i in range(8)]
    assert len(load_deployment("version: 1\n" + _nets(*ok)).hub.networks) == 8
    with pytest.raises(DeploymentError):
        load_deployment("version: 1\n" + _nets(*ok, "{name: n8, aliases: [a8]}"))


def test_networks_local_service_name_is_reserved():
    # the hub must not answer as knowledge-hub-local: local-only feeds address that name (plan 128, 3.6)
    with pytest.raises(DeploymentError) as exc:
        load_deployment("version: 1\n" + _nets("{name: n, aliases: [knowledge-hub-local]}"))
    assert "hub.networks[0].aliases: knowledge-hub-local is reserved" in str(exc.value)


def test_read_page_follows_web_app_unless_set():
    base = f"hub: {{public_url: 'https://kh.example.com', oidc: {OIDC}"
    assert not load_deployment("version: 1\n").hub.read_page_on
    assert load_deployment(f"version: 1\n{base}, web_app: true}}\n").hub.read_page_on
    assert not load_deployment(f"version: 1\n{base}, web_app: true, read_page: false}}\n").hub.read_page_on
    assert load_deployment(f"version: 1\n{base}, read_page: true}}\n").hub.read_page_on
    assert load_deployment("version: 1\nhub: {read_page: null}\n").hub.mcp is True


def test_read_page_without_sign_in_settings():
    """Scenario: Read page without sign-in settings."""
    assert err("version: 1\nhub: {read_page: true}\n") == [
        "deployment.yaml: hub.read_page needs hub.public_url and hub.oidc"
    ]
    only_url = "version: 1\nhub: {read_page: true, public_url: 'https://kh.example.com'}\n"
    assert err(only_url) == ["deployment.yaml: hub.read_page needs hub.public_url and hub.oidc"]
    # the application's own message stays and is not doubled by the page it implies
    assert err("version: 1\nhub: {web_app: true}\n") == [
        "deployment.yaml: hub.web_app needs hub.public_url and hub.oidc"
    ]


def test_citation_pages_and_mcp_only_is_valid():
    """Scenario: Citation pages and MCP only (the configuration side)."""
    ok = (
        "version: 1\nhub: {read_page: true, mcp: true, public_url: 'https://kh.example.com', "
        f"oidc: {OIDC}}}\n"
    )
    hub = load_deployment(ok).hub
    assert (hub.web_app, hub.read_page_on, hub.mcp) == (False, True, True)


RENAMED = (
    "deployment.yaml: local was renamed to local_hub: rename the block; to upgrade, write the new file "
    'as deployment.yaml.next and follow "Breaking configuration change" in the runbook'
)


def test_old_name_local_is_refused():
    """Scenario: Old name."""
    assert err("version: 1\nlocal: {enabled: false}\n") == [RENAMED]
    assert err("version: 1\nlocal: {}\n") == [RENAMED]


def test_both_names_local_and_local_hub_are_refused():
    """Scenario: Both names."""
    text = f"version: 1\n{LOCAL_HUB}local: {{enabled: true}}\nlocal_hub: {{{GOOD_LOCAL}}}\n"
    assert err(text) == [RENAMED]


def test_local_hub_needs_one_interface():
    off = err(local(f"{GOOD_LOCAL}, web_app: false, read_page: false, mcp: false"))
    assert "deployment.yaml: local_hub.enabled needs at least one of web_app, read_page and mcp" in off
    for one in ("web_app: true", "read_page: true", "mcp: true"):
        switches = {"web_app": "false", "read_page": "false", "mcp": "false"}
        switches[one.split(":")[0]] = "true"
        body = ", ".join(f"{k}: {v}" for k, v in switches.items())
        assert load_deployment(local(f"{GOOD_LOCAL}, {body}")).local_hub.enabled
    # a disabled block is not judged
    disabled = local("enabled: false, web_app: false, read_page: false, mcp: false")
    assert not load_deployment(disabled).local_hub.enabled


def test_local_hub_messages_name_local_hub_never_local():
    lines = err(local(f"{GOOD_LOCAL}, port: 8080, bind_address: 0.0.0.0", LOCAL_HUB))
    assert lines and all("local." not in line for line in lines)


# --- converter.enhancement (plan 163, 3.10) ---------------------------------------------------------

EP = "https://model.example.internal:8443/v1/chat/completions"
UP = "{endpoint: 'https://proxy.example.internal:8443/v1/chat/completions', ca_file: /etc/kh-ca/up.pem}"
BASE = f"enabled: true, endpoint: '{EP}', model: placeholder-model, ca_file: /etc/kh-ca/ca.pem"


def enh(body: str, converter: str = "enabled: true") -> str:
    return f"version: 1\nconverter: {{{converter}, enhancement: {{{body}}}}}\n"


def test_enhancement_defaults_off_and_names_no_model():
    cfg = load_deployment("version: 1\n").converter.enhancement
    assert cfg.enabled is False and cfg.model is None and cfg.endpoint is None
    assert (cfg.router, cfg.confidential, cfg.same_host, cfg.groups) == ("none", False, False, [])
    assert (cfg.timeout_seconds, cfg.max_image_bytes) == (180, 16 * 1024 * 1024)


def test_enhancement_complete_block_loads():
    cfg = load_deployment(enh(BASE)).converter.enhancement
    assert cfg.enabled and cfg.model == "placeholder-model" and cfg.endpoint == EP
    router = enh(BASE + f", router: bifrost, router_provider: p1, upstream: {UP}")
    assert load_deployment(router).converter.enhancement.upstream.ca_file == "/etc/kh-ca/up.pem"
    local = "enabled: true, endpoint: 'http://host.docker.internal:8000/v1/chat/completions', model: m"
    local += ", same_host: true"
    assert load_deployment(enh(local)).converter.enhancement.same_host


@pytest.mark.parametrize(
    ("body", "key"),
    [
        ("enabled: true, model: m", "converter.enhancement.endpoint is required"),
        (f"enabled: true, endpoint: '{EP}', ca_file: /etc/ca.pem", "converter.enhancement.model is required"),
        (
            f"enabled: true, endpoint: '{EP}', model: m",
            "converter.enhancement.ca_file is required with an https",
        ),
        (BASE + ", router: bifrost, router_provider: p", "converter.enhancement.upstream is required with"),
        (
            BASE + f", router: bifrost, upstream: {UP}",
            "converter.enhancement.router_provider is required with",
        ),
        (BASE + ", router_provider: p", "converter.enhancement.router_provider is only valid with"),
        (BASE + ", router_local_only: true", "converter.enhancement.router_local_only is only valid with"),
        (BASE + f", upstream: {UP}", "converter.enhancement.upstream is only valid with"),
        (BASE + ", ca_file: relative.pem", "converter.enhancement.ca_file must be an absolute path"),
        (
            BASE + ", confidential: true",
            "converter.enhancement.confidential needs converter.enhancement.endpoint listed",
        ),
        (
            BASE + f", confidential: true, confidential_endpoints: ['{EP}']",
            "converter.enhancement.groups needs at least one",
        ),
        (
            BASE + f", confidential_endpoints: ['{EP}']",
            "converter.enhancement.confidential_endpoints is only valid with",
        ),
        (BASE + ", groups: [a]", "converter.enhancement.groups is only valid with"),
        (BASE + ", same_host: true", "converter.enhancement.same_host needs an endpoint on one of"),
        (BASE + ", timeout_seconds: 0", "converter.enhancement.timeout_seconds"),
        (BASE + ", max_image_bytes: 10", "converter.enhancement.max_image_bytes"),
        (BASE + ", unknown_key: 1", "converter.enhancement.unknown_key"),
    ],
)
def test_enhancement_incomplete_combination_is_refused_with_its_key(body, key):
    assert any(key in line for line in err(enh(body))), key


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://8.8.8.8/v1/chat/completions",  # public address
        "http://10.0.0.5:8000/v1/chat/completions",  # plain text to another machine
        "http://localhost:8000/v1/chat/completions",  # not one of the three host names
        "https://m.internal/v1/models",  # not the chat completions path
        "https://user:pw@m.internal/v1/chat/completions",
        "https://m.internal/v1/chat/completions?x=1",
    ],
)
def test_enhancement_public_and_plain_text_endpoints_are_refused(endpoint):
    body = f"enabled: true, endpoint: '{endpoint}', model: m, ca_file: /etc/ca.pem, same_host: true"
    assert any(line.startswith("deployment.yaml: converter.enhancement.endpoint") for line in err(enh(body)))


def test_enhancement_plain_text_needs_same_host_even_for_the_three_names():
    body = "enabled: true, endpoint: 'http://127.0.0.1:8000/v1/chat/completions', model: m"
    assert any("same_host_required" in line for line in err(enh(body)))
    assert load_deployment(enh(body + ", same_host: true"))


def test_enhancement_upstream_must_be_https_and_private():
    for endpoint in ("http://proxy.internal/v1/chat/completions", "https://8.8.8.8/v1/chat/completions"):
        up = f"{{endpoint: '{endpoint}', ca_file: /etc/up.pem}}"
        lines = err(enh(BASE + f", router: bifrost, router_provider: p, upstream: {up}"))
        assert any("converter.enhancement.upstream.endpoint" in line for line in lines), endpoint


def test_enhancement_confidential_needs_every_condition():
    ok = BASE + f", confidential: true, confidential_endpoints: ['{EP}'], groups: [secret]"
    assert load_deployment(enh(ok)).converter.enhancement.confidential
    router = ok + f", router: bifrost, router_provider: p, upstream: {UP}"
    assert any("router_local_only must be true" in line for line in err(enh(router)))
    assert load_deployment(enh(router + ", router_local_only: true"))
    plain = "enabled: true, endpoint: 'http://127.0.0.1:8000/v1/chat/completions', model: m"
    plain += ", confidential: true, groups: [secret]"
    plain += ", confidential_endpoints: ['http://127.0.0.1:8000/v1/chat/completions']"
    assert any("same_host_required" in line for line in err(enh(plain)))
    assert load_deployment(enh(plain + ", same_host: true"))


def test_enhancement_switched_off_block_carries_no_setting():
    assert load_deployment(enh("enabled: false"))
    lines = err(enh("enabled: false, model: m, groups: [a]"))
    assert (
        "deployment.yaml: converter.enhancement.model is only valid with converter.enhancement.enabled"
        in lines
    )
    assert (
        "deployment.yaml: converter.enhancement.groups is only valid with converter.enhancement.enabled"
        in lines
    )


def test_enhancement_needs_a_converter_and_reserves_its_aliases():
    lines = err(enh(BASE, converter="enabled: false"))
    assert (
        "deployment.yaml: converter.enhancement.enabled needs converter.enabled or converter.image" in lines
    )
    assert load_deployment(enh(BASE, converter="image: 'kh-convert:1.0.0'"))
    for alias in (
        "kh-convert-enhance",
        "kh-docvlm-gate",
        "kh-private-convert-enhance",
        "kh-private-docvlm-gate",
    ):
        text = f"version: 1\nhub: {{networks: [{{name: shared, aliases: [{alias}]}}]}}\n"
        assert any(f"{alias} is reserved" in line for line in err(text)), alias


def test_enhancement_declared_model_identity_is_checked():
    """IR05: the declared revision and runtime of the route's model are optional, printable and bounded,
    and only valid with the block on."""
    ok = BASE + ", model_revision: 1188de9c73d1944d15bbd03ea8691fffe9d1ac09, model_runtime: 'MLX-VLM 0.8.6'"
    got = load_deployment(enh(ok)).converter.enhancement
    assert got.model_revision == "1188de9c73d1944d15bbd03ea8691fffe9d1ac09"
    assert got.model_runtime == "MLX-VLM 0.8.6"
    assert err(enh(BASE + ", model_revision: 'has space'"))
    assert err(enh(BASE + ", model_runtime: '" + "x" * 301 + "'"))
    lines = err(enh("enabled: false, model_revision: abc"))
    p = "converter.enhancement"
    assert f"deployment.yaml: {p}.model_revision is only valid with {p}.enabled" in lines
