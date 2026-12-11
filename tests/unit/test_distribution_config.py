import pytest

from knowledge_hub.distribution.config import DeploymentError, load_deployment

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
