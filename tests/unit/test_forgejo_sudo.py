import pytest

from knowledge_hub.forgejo.reader import ForgejoHttpError
from knowledge_hub.forgejo.sudo import ForgejoSudo, SudoRefused
from tests.support.forgejo_pulls_fake import FakeForgejoPulls

SHA = "a" * 40


@pytest.fixture
def fake():
    f = FakeForgejoPulls(org="kh")
    f.add_user("anna", "anna@example.com")
    f.approvers["kb-all"] = {"anna"}
    f.add_pull("kb-all", 7, head_sha=SHA)
    return f


@pytest.fixture
async def sudo(fake):
    s = ForgejoSudo(
        "https://forgejo.test", "tok", "kh", frozenset({"kh-bot", "kh-indexer"}), transport=fake.transport
    )
    yield s
    await s.aclose()


async def test_merge_sends_fixed_body(fake, sudo):
    assert await sudo.merge("kb-all", 7, SHA, "anna", "anna@example.com") == "merged"
    assert fake.bodies[-1] == {
        "Do": "merge", "head_commit_id": SHA,
        "MergeMessageField": "Merged via the kh dashboard by anna@example.com",
    }
    assert fake.merged_by("kb-all", 7) == "anna"
    method, path, header = fake.requests[-1]
    assert (method, path, header) == ("POST", "/api/v1/repos/kh/kb-all/pulls/7/merge", "anna")


async def test_merge_changed_head_409(sudo):
    assert await sudo.merge("kb-all", 7, "b" * 40, "anna", "anna@example.com") == "changed"


async def test_merge_conflict_is_changed(fake, sudo):
    fake.pulls[("kb-all", 7)]["conflict"] = True
    assert await sudo.merge("kb-all", 7, SHA, "anna", "anna@example.com") == "changed"


async def test_merge_refused_when_not_approver(fake, sudo):
    fake.add_user("bob", "bob@example.com")
    assert await sudo.merge("kb-all", 7, SHA, "bob", "bob@example.com") == "refused"
    fake.no_merge.add("anna")
    assert await sudo.merge("kb-all", 7, SHA, "anna", "anna@example.com") == "refused"


async def test_merge_unavailable_on_other_status(sudo):
    assert await sudo.merge("kb-all", 99, SHA, "anna", "anna@example.com") == "unavailable"


async def test_verify_actor_ok(sudo):
    await sudo.verify_actor("anna", "Anna@Example.com")


async def test_verify_actor_refuses_reserved_login(fake, sudo):
    fake.add_user("kh-bot", "kh-bot@example.com")
    with pytest.raises(SudoRefused) as e:
        await sudo.verify_actor("kh-bot", "kh-bot@example.com")
    assert e.value.code == "forbidden"
    assert fake.requests == []


async def test_verify_actor_refuses_site_admin(fake, sudo):
    fake.add_user("root", "root@example.com", is_admin=True)
    with pytest.raises(SudoRefused) as e:
        await sudo.verify_actor("root", "root@example.com")
    assert e.value.code == "forbidden"


async def test_verify_actor_refuses_other_email(sudo):
    with pytest.raises(SudoRefused) as e:
        await sudo.verify_actor("anna", "mallory@example.com")
    assert e.value.code == "forbidden"


async def test_verify_actor_refuses_inactive(fake, sudo):
    fake.add_user("old", "old@example.com", active=False)
    fake.add_user("locked", "locked@example.com", prohibit_login=True)
    for login in ("old", "locked"):
        with pytest.raises(SudoRefused) as e:
            await sudo.verify_actor(login, f"{login}@example.com")
        assert e.value.code == "forbidden"


async def test_verify_actor_detects_ignored_sudo(fake, sudo):
    fake.sudo_mode = "ignore"
    with pytest.raises(SudoRefused) as e:
        await sudo.verify_actor("anna", "anna@example.com")
    assert e.value.code == "forbidden"


async def test_verify_actor_no_account_404(sudo):
    with pytest.raises(SudoRefused) as e:
        await sudo.verify_actor("ghost", "ghost@example.com")
    assert e.value.code == "no_account"


async def test_sudo_header_only_on_the_call_that_sets_it(fake, sudo):
    await sudo.verify_actor("anna", "anna@example.com")
    await sudo._json("GET", "/users/anna")
    assert fake.requests == [
        ("GET", "/api/v1/users/anna", None),
        ("GET", "/api/v1/user", "anna"),
        ("GET", "/api/v1/users/anna", None),
    ]
    assert all("sudo" not in r[1].lower() for r in fake.requests)


async def test_input_validation_rejects_bad_repo_number_login(fake, sudo):
    for args in (
        ("../x", 7, SHA, "anna"), ("kb-all", 0, SHA, "anna"), ("kb-all", True, SHA, "anna"),
        ("kb-all", "7", SHA, "anna"), ("kb-all", 7, "ABC", "anna"), ("kb-all", 7, SHA, "a/b"),
    ):
        with pytest.raises(SudoRefused) as e:
            await sudo.merge(*args, "anna@example.com")
        assert e.value.code == "invalid"
    with pytest.raises(SudoRefused):
        await sudo.close("kb-all", -1, "anna")
    with pytest.raises(SudoRefused):
        await sudo.comment("kb-all", 7, "x", "bad login")
    with pytest.raises(SudoRefused):
        await sudo.verify_actor("bad login", "x@example.com")
    assert fake.requests == []


async def test_close_and_comment(fake, sudo):
    await sudo.comment("kb-all", 7, "no thanks", "anna")
    await sudo.close("kb-all", 7, "anna")
    assert fake.comments == [("kb-all", 7, "no thanks\n\nvia kh dashboard")]
    assert fake.pull("kb-all", 7)["state"] == "closed"
    assert [r[2] for r in fake.requests] == ["anna", "anna"]


async def test_close_http_error_carries_status(fake, sudo):
    with pytest.raises(ForgejoHttpError) as e:
        await sudo.close("kb-all", 99, "anna")
    assert e.value.status == 404


async def test_no_cookie_is_kept_between_calls():
    import httpx

    seen = []

    def handler(request):
        seen.append(request.headers.get("cookie"))
        return httpx.Response(200, json={"login": "x"}, headers={"Set-Cookie": "sess=abc; Path=/"})

    s = ForgejoSudo("https://forgejo.test", "tok", "kh", frozenset(), transport=httpx.MockTransport(handler))
    try:
        await s._json("GET", "/user", headers={"Sudo": "anna"})
        await s._json("GET", "/user", headers={"Sudo": "bob"})
    finally:
        await s.aclose()
    assert seen == [None, None]
