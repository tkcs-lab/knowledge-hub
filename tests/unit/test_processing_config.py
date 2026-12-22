import pytest

from knowledge_hub.processing.config import ProcessingConfig, config_hash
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
    assert config_hash(CFG, dumped) == "a0588feb370890a99d3e37a9536df1ff5ea73303ae88fe715024646c02804bd6"
    with_pd = ConverterInfo(**{**dumped, "picture_description": {"version": 1}})
    assert with_pd.model_dump()["picture_description"] == {"version": 1}
