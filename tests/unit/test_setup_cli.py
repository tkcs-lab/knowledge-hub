"""``kh setup``: argument parsing, ``--only``, exit codes and missing credentials."""

import pytest

from knowledge_hub import cli
from knowledge_hub.setup import cli as setup_cli
from knowledge_hub.setup.steps import Change

pytestmark = pytest.mark.unit


class FakeStep:
    def __init__(self, name, changes=()):
        self.name = name
        self.changes = list(changes)
        self.calls = []

    async def plan(self):
        self.calls.append("plan")
        return self.changes

    async def apply(self, prune):
        self.calls.append(("apply", prune))
        return self.changes


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    import os

    for k in list(os.environ):
        if k.startswith("KH_"):
            monkeypatch.delenv(k)


@pytest.fixture
def config(tmp_path):
    path = tmp_path / "kh.yaml"
    path.write_text("{}\n")
    return str(path)


@pytest.fixture
def fakes(monkeypatch):
    steps = {n: FakeStep(n) for n in setup_cli.STEP_NAMES}
    built = []
    declassified = []

    def builders(settings, config, create_bucket, admin_dsn=None, declassify=()):
        built.append(create_bucket)
        declassified.append(tuple(declassify))
        return {n: (lambda n=n: steps[n]) for n in steps}

    monkeypatch.setattr(setup_cli, "build_steps", builders)
    steps["built"] = built
    steps["declassified"] = declassified
    return steps


def test_parser_requires_mode_and_config(capsys):
    with pytest.raises(SystemExit) as exc:
        setup_cli.main(["plan"])
    assert exc.value.code == 2
    with pytest.raises(SystemExit):
        setup_cli.main(["--config", "x"])
    with pytest.raises(SystemExit):
        setup_cli.main(["plan", "--config", "x", "--only", "nope"])


def test_runs_all_steps_in_order(config, fakes, capsys):
    for name in setup_cli.STEP_NAMES:
        step = fakes[name]
        step.changes = [Change("i", name)]
    assert setup_cli.main(["plan", "--config", config]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines == [f"i {n}" for n in setup_cli.STEP_NAMES]


def test_only_runs_one_step(config, fakes):
    assert setup_cli.main(["apply", "--config", config, "--only", "labels", "--prune"]) == 0
    assert fakes["labels"].calls == [("apply", True)]
    assert all(fakes[n].calls == [] for n in ("postgres", "governance", "ollama", "s3"))


def test_create_bucket_is_passed(config, fakes):
    setup_cli.main(["apply", "--config", config, "--create-bucket"])
    assert fakes["built"] == [True]


def test_exit_codes(config, fakes):
    fakes["labels"].changes = [Change("+", "label x")]
    assert setup_cli.main(["plan", "--config", config]) == 1
    assert setup_cli.main(["apply", "--config", config]) == 0
    fakes["labels"].changes = [Change("!", "label x: in use")]
    assert setup_cli.main(["apply", "--config", config]) == 2


def test_unreadable_config_is_exit_2(tmp_path, capsys):
    assert setup_cli.main(["plan", "--config", str(tmp_path / "missing.yaml")]) == 2


def test_missing_ollama_url(config, capsys):
    assert setup_cli.main(["plan", "--config", config, "--only", "ollama"]) == 2
    assert capsys.readouterr().out == "setup: KH_OLLAMA_URL is not set\n"


def test_kh_delegates_setup(monkeypatch):
    seen = []
    monkeypatch.setattr(setup_cli, "main", lambda argv: seen.append(argv) or 7)
    assert cli.main(["setup", "plan", "--config", "x"]) == 7
    assert seen == [["plan", "--config", "x"]]


def test_setup_help_exits_zero():
    with pytest.raises(SystemExit) as exc:
        cli.main(["setup", "--help"])
    assert exc.value.code == 0


def test_step_names():
    assert setup_cli.STEP_NAMES == ("postgres", "labels", "governance", "ollama", "s3")


def test_build_steps_uses_given_admin_dsn(tmp_path):
    from knowledge_hub.config import KhConfig
    from knowledge_hub.settings import Settings

    file_dsn = tmp_path / "dsn"
    file_dsn.write_text("host=file\n")
    settings = Settings.model_construct(setup_pg_admin_dsn_file=file_dsn)
    config = KhConfig(org="kh")
    given = setup_cli.build_steps(settings, config, False, admin_dsn="host=given")["postgres"]()
    assert given._admin == "host=given"
    fallback = setup_cli.build_steps(settings, config, False)["postgres"]()
    assert fallback._admin == "host=file"


def test_declassify_is_repeatable_and_reaches_the_builders(config, fakes):
    argv = ["apply", "--config", config, "--declassify", "hr", "--declassify", "legal"]
    assert setup_cli.main(argv) == 0
    assert fakes["declassified"] == [("hr", "legal")]


def test_declassify_defaults_to_none(config, fakes):
    assert setup_cli.main(["plan", "--config", config]) == 0
    assert fakes["declassified"] == [()]


def test_build_steps_gives_declassify_to_the_postgres_step():
    from knowledge_hub.config import KhConfig
    from knowledge_hub.settings import Settings

    builders = setup_cli.build_steps(
        Settings.model_construct(), KhConfig(org="kh"), False, admin_dsn="host=x", declassify=["hr"]
    )
    assert builders["postgres"]()._declassify == frozenset({"hr"})
