import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from knowledge_hub.oauth.upstream import UpstreamError, VerifiedIdentity
from knowledge_hub.weblogin import INVALID, REFUSED, Refusal, WebLogin, build_login_routes
from knowledge_hub.websession import Signer

pytestmark = pytest.mark.unit

PUBLIC = "https://hub.example.test"
HEADERS = {"X-Frame-Options": "DENY", "Cache-Control": "no-store"}
NOW = 1_800_000_000.0


class FakeUpstream:
    def __init__(self, email="Ann@Example.test", fail_url=False):
        self.email = email
        self.fail_url = fail_url

    def new_pkce(self):
        return "verifier", "challenge"

    async def authorization_url(self, state, nonce, challenge):
        if self.fail_url:
            raise UpstreamError("discovery_failed")
        return f"https://idp.example.test/auth?state={state}"

    async def exchange(self, code, verifier):
        assert verifier == "verifier"
        return {"id_token": "t"}

    async def verify_id_token(self, id_token, nonce):
        return VerifiedIdentity(email=self.email, sub="s", hd=None)


class Recorder:
    def __init__(self, refusal=None):
        self.refusal = refusal
        self.admitted = []
        self.results = []
        self.landed = []

    async def admit(self, email, iat):
        self.admitted.append((email, iat))
        return self.refusal

    def landing(self, next_value):
        self.landed.append(next_value)
        return "<p>landed</p>"


def make(rec, *, samesite="strict", target=None, upstream=None, ttl=900):
    login = WebLogin(
        name="test",
        flow_cookie="__Host-t_flow",
        flow_purpose="t-flow",
        session_cookie="__Host-t_session",
        session_purpose="t-session",
        samesite=samesite,
        login_path="/t/login",
        callback_path="/t/callback",
        admit=rec.admit,
        landing=rec.landing,
        headers=HEADERS,
        on_result=rec.results.append,
        target=target,
    )
    signer = Signer(b"k" * 40)
    routes = build_login_routes(
        login, upstream=upstream or FakeUpstream(), signer=signer, now=lambda: NOW, session_ttl=ttl
    )
    return TestClient(Starlette(routes=routes), base_url=PUBLIC), signer


def has_headers(r):
    return all(r.headers.get(k) == v for k, v in HEADERS.items())


def start(c, path="/t/login"):
    r = c.get(path, follow_redirects=False)
    assert r.status_code == 302 and has_headers(r)
    return r, r.headers["location"].split("state=")[1]


def session_cookie(r):
    return [h for h in r.headers.get_list("set-cookie") if h.startswith("__Host-t_session=")]


def test_login_sets_flow_cookie_and_redirects():
    c, signer = make(Recorder())
    r, state = start(c)
    assert r.headers["location"].startswith("https://idp.example.test/auth?state=")
    cookie = r.headers["set-cookie"]
    assert cookie.startswith("__Host-t_flow=") and "HttpOnly" in cookie and "Secure" in cookie
    assert "Max-Age=600" in cookie and "samesite=lax" in cookie.lower()
    flow = signer.verify("t-flow", c.cookies["__Host-t_flow"], NOW)
    assert flow["state"] == state and flow["verifier"] == "verifier" and "next" not in flow


def test_signed_in_session_and_landing():
    rec = Recorder()
    c, signer = make(rec, ttl=lambda: 1200)
    _, state = start(c)
    r = c.get(f"/t/callback?code=c&state={state}")
    assert r.status_code == 200 and r.text == "<p>landed</p>" and has_headers(r)
    assert r.headers["content-type"] == "text/html; charset=utf-8"
    assert rec.admitted == [("ann@example.test", int(NOW))] and rec.results == ["ok"]
    assert rec.landed == [None]
    [cookie] = session_cookie(r)
    assert "Max-Age=1200" in cookie and "samesite=strict" in cookie.lower()
    data = signer.verify("t-session", c.cookies["__Host-t_session"], NOW)
    assert data["email"] == "ann@example.test" and data["iat"] == int(NOW)
    assert any(h.startswith('__Host-t_flow=""') for h in r.headers.get_list("set-cookie"))


def test_samesite_lax_on_session_cookie():
    c, _ = make(Recorder(), samesite="lax")
    _, state = start(c)
    [cookie] = session_cookie(c.get(f"/t/callback?code=c&state={state}"))
    assert "samesite=lax" in cookie.lower()


def test_wrong_state_is_invalid_request():
    rec = Recorder()
    c, _ = make(rec)
    start(c)
    r = c.get("/t/callback?code=c&state=wrong")
    assert r.status_code == 400 and INVALID in r.text and has_headers(r)
    assert rec.results == ["refused"] and rec.admitted == []
    assert r.headers["content-type"] == "text/html; charset=utf-8"


def test_refusal_answers_its_text_and_sets_no_session(caplog):
    rec = Recorder(Refusal("you hold no group", 403, "no group", "no_access"))
    c, _ = make(rec)
    _, state = start(c)
    with caplog.at_level("WARNING", logger="knowledge_hub.weblogin"):
        r = c.get(f"/t/callback?code=c&state={state}")
    assert r.status_code == 403 and "you hold no group" in r.text and has_headers(r)
    assert session_cookie(r) == [] and "__Host-t_session" not in c.cookies
    assert rec.results == ["no_access"] and rec.landed == []
    assert "test sign-in refused: no group" in caplog.text


def test_provider_error_and_missing_code():
    rec = Recorder()
    c, _ = make(rec)
    _, state = start(c)
    r = c.get(f"/t/callback?error=access_denied&state={state}")
    assert r.status_code == 403 and REFUSED in r.text and has_headers(r)
    _, state = start(c)
    r = c.get(f"/t/callback?state={state}")
    assert r.status_code == 403 and REFUSED in r.text
    assert rec.results == ["refused", "refused"]


def test_upstream_failure_at_login():
    rec = Recorder()
    c, _ = make(rec, upstream=FakeUpstream(fail_url=True))
    r = c.get("/t/login", follow_redirects=False)
    assert r.status_code == 403 and REFUSED in r.text and has_headers(r)
    assert rec.results == ["error"]


def test_target_travels_in_the_flow_cookie():
    rec = Recorder()
    doc = "doc:00000000-0000-0000-0000-000000000001"
    c, signer = make(rec, target=lambda request: request.query_params.get("id"))
    _, state = start(c, f"/t/login?id={doc}")
    assert signer.verify("t-flow", c.cookies["__Host-t_flow"], NOW)["next"] == doc
    assert c.get(f"/t/callback?code=c&state={state}&next=doc:evil").status_code == 200
    assert rec.landed == [doc]


def test_target_returning_none_lands_with_none():
    rec = Recorder()
    c, signer = make(rec, target=lambda request: None)
    _, state = start(c)
    assert "next" not in signer.verify("t-flow", c.cookies["__Host-t_flow"], NOW)
    c.get(f"/t/callback?code=c&state={state}")
    assert rec.landed == [None]


def test_login_route_is_limited_per_address():
    from knowledge_hub.weblogin import LOGINS_PER_MINUTE

    c, _ = make(Recorder())
    for _ in range(LOGINS_PER_MINUTE):
        assert c.get("/t/login", follow_redirects=False).status_code == 302
    r = c.get("/t/login", follow_redirects=False)
    assert r.status_code == 429 and has_headers(r)
    assert int(r.headers["retry-after"]) >= 1 and "set-cookie" not in r.headers


def test_idp_error_value_is_logged_escaped(caplog):
    c, _ = make(Recorder())
    _, state = start(c)
    with caplog.at_level("WARNING", logger="knowledge_hub.weblogin"):
        r = c.get(f"/t/callback?error=bad%0Aforged%20line&state={state}")
    assert r.status_code == 403
    assert "\n" not in caplog.text.strip("\n")
    assert "idp_error:'bad\\nforged line'" in caplog.text
