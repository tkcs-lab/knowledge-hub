"""The shared signer: purposes and expiry."""

from __future__ import annotations

import pytest

from knowledge_hub.websession import Signer

pytestmark = pytest.mark.unit

KEY = b"k" * 32


@pytest.mark.parametrize("purpose", ["review-flow", "review-session"])
def test_sign_and_verify_per_purpose(purpose: str) -> None:
    s = Signer(KEY)
    token = s.sign(purpose, {"email": "a@x.test"}, 60, 1000.0)
    assert s.verify(purpose, token, 1001.0) == {"email": "a@x.test", "exp": 1060}
    other = "review-session" if purpose == "review-flow" else "review-flow"
    assert s.verify(other, token, 1001.0) is None


def test_expiry() -> None:
    s = Signer(KEY)
    token = s.sign("review-session", {"email": "a@x.test"}, 60, 1000.0)
    assert s.verify("review-session", token, 1059.0) is not None
    assert s.verify("review-session", token, 1060.0) is None


def test_other_key_refused() -> None:
    token = Signer(KEY).sign("review-flow", {}, 60, 1000.0)
    assert Signer(b"j" * 32).verify("review-flow", token, 1001.0) is None
