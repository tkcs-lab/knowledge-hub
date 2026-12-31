import pytest

from knowledge_hub.processing.config import ProcessingConfig, config_hash, effective_info
from knowledge_hub.settings import load_settings

pytestmark = pytest.mark.unit

CFG = ProcessingConfig("eng+hun", 1000, 512, 600)
INFO = {"contract": 1, "docling": "2", "models_digest": "aa"}


def test_from_settings_defaults(monkeypatch):
    s = load_settings()
    assert ProcessingConfig.from_settings(s) == CFG


def test_hash_stable_under_key_order():
    assert config_hash(CFG, INFO) == config_hash(CFG, dict(reversed(list(INFO.items()))))
    assert len(config_hash(CFG, INFO)) == 64


def test_hash_changes_with_max_tokens_and_models_digest():
    base = config_hash(CFG, INFO)
    assert config_hash(ProcessingConfig("eng+hun", 1000, 256, 600), INFO) != base
    assert config_hash(CFG, {**INFO, "models_digest": "bb"}) != base


def test_config_is_frozen():
    with pytest.raises(AttributeError):
        CFG.max_tokens = 1  # type: ignore[misc]


def test_hash_pinned_for_converter_info_dump():
    """Adding optional fields to ConverterInfo must not change the hash of installs that do not use them."""
    from knowledge_hub.processing.contract import ConverterInfo

    info = ConverterInfo(
        contract=1,
        kh_convert="1.0.0",
        docling="2.156.0",
        docling_core="2.1",
        models_digest="aa",
        tesseract="5.3",
        ocr_langs=["eng", "hun"],
        tokenizer="BAAI/bge-m3",
    )
    dumped = info.model_dump()
    assert "picture_description" not in dumped
    assert config_hash(CFG, dumped) == "9772505b586d6490257f24077a3190c65a392a4d482dc4b4a49cf29269c11e7e"
    with_pd = ConverterInfo(**{**dumped, "picture_description": {"version": 1}})
    assert with_pd.model_dump()["picture_description"] == {"version": 1}


PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
DESCRIBING = {**INFO, "picture_description": {"version": 1, "model": "m"}}
LISTED = frozenset({"hr"})


def test_effective_info_keeps_the_key_for_a_listed_audience_and_described_type():
    for ct in ("application/pdf", PPTX, "image/png", "image/jpeg", "image/tiff"):
        assert effective_info(DESCRIBING, audience="hr", content_type=ct, groups=LISTED) == (DESCRIBING, True)


def test_effective_info_group_not_listed_keeps_todays_hash():
    got, describe = effective_info(DESCRIBING, audience="all", content_type="application/pdf", groups=LISTED)
    assert (got, describe) == (INFO, False)
    assert config_hash(CFG, got) == config_hash(CFG, INFO)
    assert "picture_description" in DESCRIBING  # the argument is not changed


def test_effective_info_disabled_and_other_types_change_nothing():
    off = effective_info(DESCRIBING, audience="hr", content_type="application/pdf", groups=frozenset())
    assert off == (INFO, False)
    assert effective_info(DESCRIBING, audience="hr", content_type="text/html", groups=LISTED) == (INFO, False)
    docx = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    word = effective_info(DESCRIBING, audience="hr", content_type=docx, groups=LISTED)
    assert word == (INFO, False)
    plain = effective_info(INFO, audience="hr", content_type="application/pdf", groups=frozenset())
    assert plain == (INFO, False)


def test_effective_info_converter_without_the_feature_converts_without_descriptions():
    got, describe = effective_info(INFO, audience="hr", content_type="application/pdf", groups=LISTED)
    assert (got, describe) == (INFO, False)


def test_listed_audience_gets_its_own_hash():
    kept, _ = effective_info(DESCRIBING, audience="hr", content_type="application/pdf", groups=LISTED)
    other, _ = effective_info(DESCRIBING, audience="all", content_type="application/pdf", groups=LISTED)
    assert config_hash(CFG, kept) != config_hash(CFG, other)


def test_hash_covers_the_quality_gate(monkeypatch):
    from knowledge_hub.processing import config as mod

    base = config_hash(CFG, INFO)
    monkeypatch.setattr(mod, "GATE", mod.GATE + 1)
    assert config_hash(CFG, INFO) != base


# --- plan 163 3.14: the KH_ settings of the enhancement lane and the route file ---------------------------

import json  # noqa: E402

from knowledge_hub.processing.config import (  # noqa: E402
    EnhancementConfig,
    RetentionConfig,
    RouteConditions,
    RouteError,
)

ROUTE = {
    "confidential": True, "endpoint": "https://gate.example:8443", "model": "granite", "router": "none",
    "confidential_endpoints": ["https://gate.example:8443"], "router_local_only": False, "upstream": None,
    "tls_pinned_ca": True, "same_host": False, "key": True, "groups": ["hr"],
}


def test_enhancement_settings_defaults_and_retention(monkeypatch):
    s = load_settings()
    cfg = EnhancementConfig.from_settings(s)
    assert (cfg.url, cfg.token_file, cfg.route_file, cfg.max_queued, cfg.max_attempts) == (
        None, None, None, 10000, 3)
    assert RetentionConfig.from_settings(s) == RetentionConfig(1, 30)


def test_enhancement_address_needs_its_token_file(monkeypatch, tmp_path):
    monkeypatch.setenv("KH_CONVERTER_ENHANCE_URL", "http://enh:8080")
    with pytest.raises(Exception, match="KH_CONVERTER_ENHANCE_URL and KH_CONVERTER_ENHANCE_TOKEN_FILE"):
        load_settings()
    token = tmp_path / "t"
    token.write_text("x")
    monkeypatch.setenv("KH_CONVERTER_ENHANCE_TOKEN_FILE", str(token))
    assert EnhancementConfig.from_settings(load_settings()).url == "http://enh:8080"
    monkeypatch.setenv("KH_CONVERTER_ENHANCE_URL", "ftp://x")
    with pytest.raises(Exception, match="http or https"):
        load_settings()


def test_route_conditions_load_strictly(tmp_path):
    f = tmp_path / "route.json"
    f.write_text(json.dumps(ROUTE))
    route = RouteConditions.load(f)
    assert route.groups == ["hr"] and len(route.route_hash) == 64
    with pytest.raises(RouteError, match="not set"):
        RouteConditions.load(None)
    with pytest.raises(RouteError, match="cannot read"):
        RouteConditions.load(tmp_path / "missing.json")
    f.write_text("{")
    with pytest.raises(RouteError, match="not valid JSON"):
        RouteConditions.load(f)
    for key in ROUTE:
        f.write_text(json.dumps({k: v for k, v in ROUTE.items() if k != key}))
        with pytest.raises(RouteError, match=key):
            RouteConditions.load(f)
    f.write_text(json.dumps({**ROUTE, "extra": 1}))
    with pytest.raises(RouteError, match="extra"):
        RouteConditions.load(f)
    f.write_text(json.dumps({**ROUTE, "confidential": "true"}))
    with pytest.raises(RouteError, match="confidential"):
        RouteConditions.load(f)
    f.write_text(json.dumps({**ROUTE, "router": "other"}))
    with pytest.raises(RouteError, match="router"):
        RouteConditions.load(f)
