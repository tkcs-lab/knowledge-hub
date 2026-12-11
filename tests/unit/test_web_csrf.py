import pytest
from starlette.requests import Request

from knowledge_hub.web.csrf import CsrfError, check_write, csrf_token
from knowledge_hub.web.people import WebUser
from tests.unit._web_fakes import KEY, PUBLIC, make_web

pytestmark = pytest.mark.unit

USER = WebUser("ann@example.test", frozenset({"eng"}), frozenset(), False, 1_800_000_000)
SETTINGS = make_web().settings


def req(path="/api/v1/x", **headers):
    base = {
        "origin": PUBLIC,
        "content-type": "application/json",
        "x-kh-csrf": csrf_token(KEY, USER.iat, USER.email),
    }
    base.update({k.lower().replace("_", "-"): v for k, v in headers.items() if v is not None})
    for k, v in headers.items():
        if v is None:
            base.pop(k.lower().replace("_", "-"), None)
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": path,
            "query_string": b"",
            "scheme": "https",
            "server": ("hub.example.test", 443),
            "headers": [(k.encode(), v.encode()) for k, v in base.items()],
        }
    )


def test_valid_write_passes():
    check_write(req(), SETTINGS, USER)
    check_write(req(sec_fetch_site="same-origin"), SETTINGS, USER)


def test_missing_token():
    with pytest.raises(CsrfError) as exc:
        check_write(req(x_kh_csrf=None), SETTINGS, USER)
    assert exc.value.status_code == 403 and exc.value.body == {"error": "csrf"}


def test_wrong_token():
    with pytest.raises(CsrfError):
        check_write(req(x_kh_csrf=csrf_token(KEY, USER.iat + 1, USER.email)), SETTINGS, USER)


def test_origin_cases():
    for origin in (None, "https://evil.example.test", "http://hub.example.test"):
        with pytest.raises(CsrfError):
            check_write(req(origin=origin), SETTINGS, USER)


def test_sec_fetch_site():
    with pytest.raises(CsrfError):
        check_write(req(sec_fetch_site="cross-site"), SETTINGS, USER)
    with pytest.raises(CsrfError):
        check_write(req(sec_fetch_site="same-site"), SETTINGS, USER)


def test_content_type():
    with pytest.raises(CsrfError):
        check_write(req(content_type="text/plain"), SETTINGS, USER)
    check_write(req(content_type="application/json; charset=utf-8"), SETTINGS, USER)
    check_write(req(path="/auth/logout", content_type=None), SETTINGS, USER)


def test_token_is_bound_to_session():
    assert csrf_token(KEY, 1, "a@x") != csrf_token(KEY, 2, "a@x")
    assert csrf_token(KEY, 1, "a@x") != csrf_token(b"z" * 40, 1, "a@x")
    assert len(csrf_token(KEY, 1, "a@x")) == 64
