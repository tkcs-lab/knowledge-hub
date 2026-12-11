import pytest

from knowledge_hub.branding import ui_config_answer
from knowledge_hub.config import ConfigError, KhConfig, parse_config

pytestmark = pytest.mark.unit


def _ui(**ui):
    return parse_config({"labels": {"product:ember": "Ember", "topic:a": "A"}, "ui": ui})


def test_defaults_without_ui_section():
    cfg = KhConfig()
    b = cfg.ui.branding
    assert (b.name, b.primary_color, b.secondary_color, b.default_theme) == (
        "Knowledge Hub",
        "#285B86",
        "#176958",
        "auto",
    )
    assert cfg.ui.facets == []
    answer = ui_config_answer(cfg)
    assert answer["short_name"] == "Knowledge Hub"
    assert answer["logo_url"] is None and answer["font_url"] is None and answer["facets"] == []


@pytest.mark.parametrize("value", ["285B86", "#285B8", "#GGGGGG", "red", "#285B86 "])
def test_bad_colour_refused(value):
    with pytest.raises(ConfigError, match=r"ui\.branding\.primary_color: must be #RRGGBB"):
        _ui(branding={"primary_color": value})
    with pytest.raises(ConfigError, match=r"ui\.branding\.secondary_color: must be #RRGGBB"):
        _ui(branding={"secondary_color": value})


@pytest.mark.parametrize(
    "name", ["../x.png", "a/b.png", "Logo.svg", "x.gif", "x.svg.exe", ".x.png", "a" * 64 + ".png"]
)
def test_unsafe_branding_file_name(name):
    with pytest.raises(ConfigError, match=r"ui\.branding\.logo: not a safe branding file name"):
        _ui(branding={"logo": name})


def test_branding_files_accepted_and_urls():
    cfg = _ui(branding={"logo": "l.svg", "font_family": "Source Sans 3", "font_file": "f.woff2"})
    answer = ui_config_answer(cfg)
    assert answer["logo_url"] == "/branding/l.svg"
    assert answer["font_url"] == "/branding/f.woff2"
    assert answer["font_family"] == "Source Sans 3"


def test_font_family_is_a_string_without_a_font():
    answer = ui_config_answer(_ui())
    assert answer["font_family"] == ""
    assert answer["font_url"] is None


def test_prefix_needs_a_label():
    with pytest.raises(ConfigError, match=r"ui\.facets\[1\]\.prefix: no label starts with region:"):
        _ui(facets=[{"prefix": "product:", "title": "P"}, {"prefix": "region:", "title": "R"}])


def test_prefix_shape_and_unique():
    with pytest.raises(ConfigError, match=r"ui\.facets\[0\]\.prefix"):
        _ui(facets=[{"prefix": "Product", "title": "P"}])
    with pytest.raises(ConfigError, match="listed twice"):
        _ui(facets=[{"prefix": "topic:", "title": "A"}, {"prefix": "topic:", "title": "B"}])


def test_facet_count_limit():
    labels = {f"p{i}:x": "d" for i in range(9)}
    facets = [{"prefix": f"p{i}:", "title": "T"} for i in range(9)]
    with pytest.raises(ConfigError, match="more than 8"):
        parse_config({"labels": labels, "ui": {"facets": facets}})
    parse_config({"labels": labels, "ui": {"facets": facets[:8]}})


@pytest.mark.parametrize("title", ["", "x" * 41, "a\nb"])
def test_facet_title_rules(title):
    with pytest.raises(ConfigError, match="ui.facets.title"):
        _ui(facets=[{"prefix": "topic:", "title": title}])


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("name", ""),
        ("name", "x" * 61),
        ("short_name", "x" * 21),
        ("welcome_title", "x" * 121),
        ("welcome_text", "x" * 501),
    ],
)
def test_branding_length_rules(key, value):
    with pytest.raises(ConfigError, match=f"ui.branding.{key}"):
        _ui(branding={key: value})


def test_unknown_key_and_theme_refused():
    with pytest.raises(ConfigError):
        _ui(branding={"nope": 1})
    with pytest.raises(ConfigError):
        _ui(branding={"default_theme": "blue"})
    with pytest.raises(ConfigError, match="font_family"):
        _ui(branding={"font_family": "a;b"})
