"""doc_url: the browser link of a document, or None when there is no application to open it in."""

import pytest

from knowledge_hub.links import doc_url
from knowledge_hub.settings import Settings

pytestmark = pytest.mark.unit

ID = "6f1c1a4e-0000-4000-8000-000000000001"


class Fake:
    def __init__(self, public_url, web_enabled):
        self.public_url, self.web_enabled = public_url, web_enabled


def test_none_without_a_public_url_or_without_the_web_application():
    assert doc_url(Fake(None, True), ID) is None
    assert doc_url(Fake("https://hub.example.test", False), ID) is None


def test_the_plain_revision_and_page_shapes():
    s = Fake("https://hub.example.test/", True)
    assert doc_url(s, ID) == f"https://hub.example.test/doc/{ID}"
    assert doc_url(s, ID, revision=3) == f"https://hub.example.test/doc/{ID}/v/3"
    assert doc_url(s, ID, page=7) == f"https://hub.example.test/doc/{ID}#page=7"
    assert doc_url(s, ID, page=2, revision=3) == f"https://hub.example.test/doc/{ID}/v/3#page=2"


def test_a_real_settings_object_is_off_by_default():
    assert doc_url(Settings.model_construct(public_url=None), ID) is None
