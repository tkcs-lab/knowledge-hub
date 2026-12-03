import pytest

from knowledge_hub.forgejo import ForgejoError, ForgejoReader
from tests.support.forgejo_fake import FakeForgejo, blob_sha


@pytest.fixture
def fake():
    f = FakeForgejo(org="kh", token="secret-token")
    f.add_repo("kb-all")
    return f


@pytest.fixture
async def reader(fake):
    r = ForgejoReader("https://forgejo.test", "secret-token", "kh", transport=fake.transport)
    yield r
    await r.aclose()


async def test_head_sha(fake, reader):
    sha = fake.commit("kb-all", {"a.md": "x"})
    assert await reader.head_sha("kb-all", "main") == sha


async def test_head_sha_unknown_branch(reader):
    with pytest.raises(ForgejoError, match="HTTP 404"):
        await reader.head_sha("kb-all", "nope")


async def test_list_tree_entries(fake, reader):
    sha = fake.commit("kb-all", {"a.md": "héllo", "docs/b.md": "b"})
    tree = await reader.list_tree("kb-all", sha)
    by_path = {e["path"]: e for e in tree}
    assert set(by_path) == {"a.md", "docs", "docs/b.md"}
    assert by_path["a.md"] == {"path": "a.md", "sha": blob_sha("héllo"), "type": "blob", "size": 6}
    assert by_path["docs"]["type"] == "tree"


async def test_list_tree_pages(fake, reader, monkeypatch):
    import knowledge_hub.forgejo.reader as mod

    monkeypatch.setattr(mod, "TREE_PAGE", 2)
    sha = fake.commit("kb-all", {f"f{i}.md": str(i) for i in range(5)})
    tree = await reader.list_tree("kb-all", sha)
    assert [e["path"] for e in tree] == [f"f{i}.md" for i in range(5)]
    assert sum(1 for m, p in fake.requests if "git/trees" in p) == 3


async def test_get_raw_at_sha_not_head(fake, reader):
    old = fake.commit("kb-all", {"a.md": "one"})
    fake.commit("kb-all", {"a.md": "two"})
    assert await reader.get_raw("kb-all", "a.md", old) == "one"
    assert await reader.get_raw("kb-all", "a.md", fake.head("kb-all")) == "two"


async def test_get_raw_missing(fake, reader):
    with pytest.raises(ForgejoError, match="HTTP 404"):
        await reader.get_raw("kb-all", "nope.md", fake.head("kb-all"))


async def test_is_ancestor(fake, reader):
    first = fake.commit("kb-all", {"a.md": "1"})
    second = fake.commit("kb-all", {"a.md": "2"})
    assert await reader.is_ancestor("kb-all", first, second) is True
    assert await reader.is_ancestor("kb-all", second, second) is True
    assert await reader.is_ancestor("kb-all", second, first) is False


async def test_is_ancestor_after_rewrite(fake, reader):
    old = fake.commit("kb-all", {"a.md": "1"})
    new = fake.rewrite("kb-all", {"a.md": "1"})
    assert await reader.is_ancestor("kb-all", old, new) is False


async def test_is_ancestor_unknown_sha_and_errors_answer_false(fake, reader):
    head = fake.head("kb-all")
    assert await reader.is_ancestor("kb-all", "f" * 40, head) is False
    assert await reader.is_ancestor("kb-missing", head, head) is False
    fake.fail_next("compare", 500)
    assert await reader.is_ancestor("kb-all", head, head) is False


async def test_errors_never_leak_token(fake, reader):
    fake.fail_next("branches", 500)
    with pytest.raises(ForgejoError) as exc:
        await reader.head_sha("kb-all", "main")
    assert str(exc.value) == "GET /repos/kh/kb-all/branches/main failed: HTTP 500"
    assert "secret-token" not in str(exc.value)


async def test_wrong_token_is_401_without_leak():
    fake = FakeForgejo(token="right")
    fake.add_repo("r")
    reader = ForgejoReader("https://forgejo.test", "wrong", "kh", transport=fake.transport)
    with pytest.raises(ForgejoError, match="HTTP 401") as exc:
        await reader.head_sha("r", "main")
    assert "wrong" not in str(exc.value)
    await reader.aclose()


async def test_sends_token_header(fake, reader):
    await reader.head_sha("kb-all", "main")
    assert fake.requests[-1] == ("GET", "/api/v1/repos/kh/kb-all/branches/main")


async def test_default_branch_reads_the_repo(fake, reader):
    fake.add_repo("trunk", branch="trunk")
    assert await reader.default_branch("kb-all") == "main"
    assert await reader.default_branch("trunk") == "trunk"


async def test_default_branch_missing_raises(fake, reader):
    fake.repos["kb-all"].default_branch = ""
    with pytest.raises(ForgejoError, match="no default_branch"):
        await reader.default_branch("kb-all")


# -- pull requests -------------------------------------------------------------------------------

from knowledge_hub.forgejo.reader import ForgejoHttpError, pull_summary  # noqa: E402
from tests.support.forgejo_pulls_fake import FakeForgejoPulls  # noqa: E402


@pytest.fixture
def pfake():
    f = FakeForgejoPulls(org="kh")
    return f


@pytest.fixture
async def preader(pfake):
    r = ForgejoReader("https://forgejo.test", "tok", "kh", transport=pfake.transport)
    yield r
    await r.aclose()


async def test_http_error_carries_status(preader):
    with pytest.raises(ForgejoHttpError, match="HTTP 404") as e:
        await preader.get_pull("kb-all", 1)
    assert e.value.status == 404
    assert isinstance(e.value, ForgejoError)


async def test_open_pulls_pages_and_truncation(pfake, preader):
    for n in range(1, 61):
        pfake.add_pull("kb-all", n)
    pfake.add_pull("kb-all", 99, state="closed")
    pulls, truncated = await preader.open_pulls("kb-all")
    assert len(pulls) == 60 and truncated is False
    for n in range(61, 111):
        pfake.add_pull("kb-all", n)
    pulls, truncated = await preader.open_pulls("kb-all")
    assert len(pulls) == 100 and truncated is True


async def test_open_pulls_full_page_without_header_is_truncated(pfake, preader):
    pfake.has_more_header = False
    for n in range(1, 101):
        pfake.add_pull("kb-all", n)
    pulls, truncated = await preader.open_pulls("kb-all")
    assert len(pulls) == 100 and truncated is True


async def test_get_pull_and_summary(pfake, preader):
    pfake.add_pull("kb-all", 3, title="T", body=None, author="kh-bot", head_sha="c" * 40)
    summary = pull_summary(await preader.get_pull("kb-all", 3))
    assert summary == {
        "number": 3, "title": "T", "body": "", "author": "kh-bot", "head_ref": "bot/x",
        "head_sha": "c" * 40, "base_ref": "main", "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-02T00:00:00Z", "state": "open",
    }
    with pytest.raises(ForgejoError):
        pull_summary({"number": 1})


async def test_pull_files_reduced_and_truncated(pfake, preader):
    pfake.add_pull("kb-all", 4, files=[{"path": f"d{i}.md", "status": "added"} for i in range(151)])
    files, truncated = await preader.pull_files("kb-all", 4)
    assert len(files) == 150 and truncated is True
    assert files[0] == {"path": "d0.md", "status": "added"}
    pfake.add_pull("kb-all", 5, files=[{"path": "a.md", "status": "changed"}])
    assert await preader.pull_files("kb-all", 5) == ([{"path": "a.md", "status": "changed"}], False)


async def test_pull_diff_cut_and_decode(pfake, preader):
    pfake.add_pull("kb-all", 6, diff="héllo\n" * 10)
    text, cut = await preader.pull_diff("kb-all", 6)
    assert text == "héllo\n" * 10 and cut is False
    text, cut = await preader.pull_diff("kb-all", 6, max_bytes=2)
    assert cut is True and text == "h�"
    pfake.add_pull("kb-all", 8, diff=b"ok\xff")
    text, cut = await preader.pull_diff("kb-all", 8)
    assert text == "ok�" and cut is False


async def test_pull_diff_and_raw_stop_reading_after_the_limit():
    import httpx

    sent = {"chunks": 0}

    async def body():
        for _ in range(1000):
            sent["chunks"] += 1
            yield b"x" * 100

    def handler(request):
        return httpx.Response(200, content=body())

    r = ForgejoReader("https://forgejo.test", "t", "kh", transport=httpx.MockTransport(handler))
    try:
        text, cut = await r.pull_diff("kb-all", 1, max_bytes=250)
        assert cut is True and len(text) == 250
        assert sent["chunks"] < 10
        from knowledge_hub.forgejo.reader import ForgejoTooLarge

        with pytest.raises(ForgejoTooLarge):
            await r.get_raw("kb-all", "a.md", "abc", max_bytes=250)
    finally:
        await r.aclose()
