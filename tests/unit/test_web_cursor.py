"""Library list cursors: bound to the person, the sort and the filters, and signed."""

from __future__ import annotations

import base64
import uuid

import pytest

from knowledge_hub.mcp.errors import KhError
from knowledge_hub.web.cursor import decode_list_cursor, encode_list_cursor

KEY = b"c" * 32
EMAIL = "ann@example.test"
FILTERS = "authority=reference&labels=a%3Ab"
LAST = ("2026-01-02T03:04:05.123456+00:00", uuid.uuid4())


def _token(**over):
    args = dict(key=KEY, email=EMAIL, sort="updated_desc", last=LAST, filters=FILTERS)
    args.update(over)
    return encode_list_cursor(args["key"], args["email"], args["sort"], args["last"], args["filters"])


def _decode(token, **over):
    args = dict(key=KEY, email=EMAIL, sort="updated_desc", filters=FILTERS)
    args.update(over)
    return decode_list_cursor(args["key"], args["email"], args["sort"], args["filters"], token)


def _refused(token, **over):
    with pytest.raises(KhError) as exc:
        _decode(token, **over)
    assert exc.value.code == "bad_request"
    assert exc.value.text == "cursor: invalid"


def _flip(token, index):
    raw = bytearray(base64.urlsafe_b64decode(token + "=="))
    raw[index] ^= 1
    return base64.urlsafe_b64encode(bytes(raw)).decode().rstrip("=")


def test_round_trip():
    assert _decode(_token()) == (LAST[0], LAST[1])


def test_round_trip_null_value():
    token = _token(sort="review_by_asc", last=(None, LAST[1]))
    assert _decode(token, sort="review_by_asc") == (None, LAST[1])


def test_token_is_unpadded_urlsafe():
    token = _token()
    assert "=" not in token and "+" not in token and "/" not in token


def test_foreign_email():
    _refused(_token(), email="bob@example.test")


def test_other_sort():
    _refused(_token(), sort="updated_asc")


def test_changed_filters():
    _refused(_token(), filters="authority=reference")


def test_other_key():
    _refused(_token(), key=b"d" * 32)


def test_tampered_mac():
    _refused(_flip(_token(), 0))


def test_tampered_payload():
    _refused(_flip(_token(), 40))


@pytest.mark.parametrize("token", ["", "!!!", "abc", "A" * 10, "A" * 200])
def test_garbage(token):
    _refused(token)
