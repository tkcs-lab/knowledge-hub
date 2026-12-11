import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from knowledge_hub.metrics import METRICS
from knowledge_hub.web import csrf, people, session
from tests.unit._web_fakes import KEY, PUBLIC, Clock, FakeUpstream, make_config, make_web

pytestmark = pytest.mark.unit


def client(web):
    return TestClient(Starlette(routes=session.build_session_routes(web)), base_url=PUBLIC)


def sign_in(c, web):
    r = c.get("/auth/login", follow_redirects=False)
    assert r.status_code == 302
    state = r.headers["location"].split("state=")[1]
    return c.get(f"/auth/callback?code=c&state={state}")


@pytest.fixture(autouse=True)
def _metrics():
    METRICS.reset()


def test_sign_in_of_a_member():
    web = make_web()
    c = client(web)
    r = c.get("/auth/login", follow_redirects=False)
    assert "__Host-kh_web_flow" in r.headers["set-cookie"] and "HttpOnly" in r.headers["set-cookie"]
    state = r.headers["location"].split("state=")[1]
    r = c.get(f"/auth/callback?code=c&state={state}")
    assert r.status_code == 200 and 'url=/"' in r.text
    cookie = [h for h in r.headers.get_list("set-cookie") if h.startswith("__Host-kh_session=")][0]
    assert (
        "HttpOnly" in cookie
        and "Secure" in cookie
        and "SameSite=strict" in cookie.replace("Strict", "strict")
    )
    assert f"Max-Age={480 * 60}" in cookie
    sql, params = web.app_pool.log[-1]
    assert "audit_put('signed_in'" in sql and params == ("u:ann@example.test",)
    assert 'kh_web_signins_total{result="ok"} 1' in METRICS.render()


@pytest.mark.asyncio
async def test_signed_in_user_resolves_groups():
    web = make_web()
    c = client(web)
    sign_in(c, web)

    class Req:
        cookies = {"__Host-kh_session": c.cookies["__Host-kh_session"]}

    user = await people.resolve_user(Req(), web)
    assert user.email == "ann@example.test"
    assert user.groups == {"eng"} and user.approver_groups == {"eng"} and not user.admin


def test_person_without_a_group():
    web = make_web(upstream=FakeUpstream("stranger@example.test"))
    c = client(web)
    r = sign_in(c, web)
    assert r.status_code == 403 and "you have no access to the knowledge hub" in r.text
    assert "__Host-kh_session" not in c.cookies
    assert web.app_pool.log == []
    assert 'kh_web_signins_total{result="no_access"} 1' in METRICS.render()


def test_admin_without_group_signs_in():
    web = make_web(upstream=FakeUpstream("cy@example.test"))
    assert sign_in(client(web), web).status_code == 200


def test_bad_state_and_provider_error():
    web = make_web()
    c = client(web)
    assert c.get("/auth/callback?code=c&state=x").status_code == 400
    r = c.get("/auth/login", follow_redirects=False)
    state = r.headers["location"].split("state=")[1]
    r = c.get(f"/auth/callback?error=access_denied&state={state}")
    assert r.status_code == 403 and "sign-in refused" in r.text
    web2 = make_web(upstream=FakeUpstream(fail=True))
    assert sign_in(client(web2), web2).status_code == 403


@pytest.mark.asyncio
async def test_removed_member_loses_access():
    web = make_web()
    c = client(web)
    sign_in(c, web)
    token = c.cookies["__Host-kh_session"]

    class Req:
        cookies = {"__Host-kh_session": token}

    assert await people.resolve_user(Req(), web) is not None
    gone = make_config(
        groups={
            "eng": {"members": ["bob"], "approvers": ["bob"]},
            "ops": {"members": ["bob"], "approvers": ["bob"]},
        },
    )
    web2 = make_web(config=gone)
    assert await people.resolve_user(Req(), web2) is None


@pytest.mark.asyncio
async def test_future_iat_refused_and_expiry():
    clock = Clock()
    web = make_web(clock=clock)

    def req(tok):
        class R:
            cookies = {"__Host-kh_session": tok}

        return R()

    ok = web.signer.sign("web-session", {"email": "ann@example.test", "iat": int(clock.t) + 30}, 600, clock.t)
    assert await people.resolve_user(req(ok), web) is not None
    future = web.signer.sign(
        "web-session", {"email": "ann@example.test", "iat": int(clock.t) + 61}, 600, clock.t
    )
    assert await people.resolve_user(req(future), web) is None
    tok = web.signer.sign("web-session", {"email": "ann@example.test", "iat": int(clock.t)}, 600, clock.t)
    clock.t += 601
    assert await people.resolve_user(req(tok), web) is None


def test_logout():
    web = make_web()
    c = client(web)
    sign_in(c, web)
    user = people.user_for(web, "ann@example.test", int(web.now()))
    iat = int(web.now())
    token = c.cookies["__Host-kh_session"]
    assert user is not None
    headers = {"Origin": PUBLIC, "X-KH-CSRF": csrf.csrf_token(KEY, iat, "ann@example.test")}
    assert c.post("/auth/logout", headers={"Origin": PUBLIC}).status_code == 403
    r = c.post("/auth/logout", headers=headers)
    assert r.status_code == 204
    assert 'kh_session=""' in r.headers["set-cookie"] or "Max-Age=0" in r.headers["set-cookie"]
    assert token  # the cookie was real
    # no session: still 204
    assert client(web).post("/auth/logout").status_code == 204
