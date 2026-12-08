import re

import pytest

from knowledge_hub.distribution.secrets import generate

pytestmark = pytest.mark.unit


def test_password_is_urlsafe_and_long():
    value = generate("password")
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", value)


@pytest.mark.parametrize("kind", ["hex32", "token", "garage-secret"])
def test_hex_kinds_are_64_hex_characters(kind):
    assert re.fullmatch(r"[0-9a-f]{64}", generate(kind))


def test_garage_key_id_format():
    assert re.fullmatch(r"^GK[0-9a-f]{24}$", generate("garage-key-id"))


def test_values_differ():
    assert generate("token") != generate("token")


def test_unknown_kind_refused():
    with pytest.raises(ValueError, match="^gen-secret: unknown kind nope$"):
        generate("nope")
