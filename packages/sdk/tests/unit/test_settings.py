from pathlib import Path

import pytest
from dbsay import DbSayConfig
from dbsay.config import LLMConfig
from dbsay.errors import ConfigError
from pydantic import SecretStr

pytestmark = pytest.mark.unit

ENVIRONMENT = {
    "DBSAY_READ_DSN": "postgresql://reader:hunter-env@db/shop",
    "DBSAY_LLM__API_KEY": "hunter-key",
    "DBSAY_LLM__BASE_URL": "https://llm.example/v1",
    "DBSAY_LLM__MODEL": "big",
}


def load(file: Path | None = None, **options: object) -> DbSayConfig:
    environment = options.pop("environment", ENVIRONMENT)
    return DbSayConfig.load(file, environment, **options)  # type: ignore[arg-type]


@pytest.fixture(autouse=True)
def empty_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.chdir(tmp_path)


def test_arguments_beat_the_environment_and_that_beats_the_file(tmp_path: Path):
    (tmp_path / "dbsay.toml").write_text(
        'embedding_model = "file"\n[llm]\nmodel = "file"\nsmall_model = "file"\n'
        "[retrieval]\ntop_k_tables = 7\nkeep_best = 2\n"
    )
    config = load(environment={**ENVIRONMENT, "DBSAY_RETRIEVAL__TOP_K_TABLES": "8"})
    assert (config.embedding_model, config.llm.model, config.llm.small_model) == (
        "file",
        "big",
        "file",
    )
    assert (config.retrieval.top_k_tables, config.retrieval.keep_best) == (8, 2)
    config = load(retrieval={"top_k_tables": 9})
    assert (config.retrieval.top_k_tables, config.retrieval.keep_best) == (9, 2)


def test_secrets_never_show(tmp_path: Path):
    config = load(write_dsn="postgresql://writer:hunter-arg@db/shop")
    for text in (repr(config), str(config), str(config.model_dump()), config.model_dump_json()):
        assert "hunter" not in text
    assert config.llm.api_key.get_secret_value() == "hunter-key"


@pytest.mark.parametrize(
    ("changes", "named"),
    [
        ({"DBSAY_READ_DSN": ""}, "read_dsn"),
        ({"DBSAY_LLM__API_KEY": ""}, "llm.api_key"),
        ({"DBSAY_LLM__MODLE": "hunter"}, "llm.modle"),
        ({"DBSAY_BUDGET__QUESTION_DEADLINE_S": "hunter"}, "budget.question_deadline_s"),
        ({"DBSAY_EGRESS__ALLOW_CIDRS": "[hunter"}, "egress.allow_cidrs"),
    ],
)
def test_mistakes_are_named_without_their_value(changes: dict[str, str], named: str):
    with pytest.raises(ConfigError) as caught:
        load(environment={**ENVIRONMENT, **changes})
    assert named in caught.value.message
    assert "hunter" not in f"{caught.value!r} {caught.value.__cause__} {caught.value.__context__}"


def test_broken_file_is_not_quoted(tmp_path: Path):
    path = tmp_path / "other.toml"
    path.write_text('read_dsn = "hunter')
    with pytest.raises(ConfigError, match="not a valid TOML") as caught:
        load(path)
    assert caught.value.__context__ is None
    with pytest.raises(ConfigError, match="no settings file"):
        load(tmp_path / "missing.toml")


def test_lists_and_unrelated_variables():
    config = load(
        environment={
            **ENVIRONMENT,
            "DBSAY_EGRESS__ALLOW_CIDRS": '["172.30.240.0/24"]',
            "DBSAY_ADMIN_PASSWORD": "not a setting",
        }
    )
    assert config.egress.allow_cidrs == ("172.30.240.0/24",)


def test_built_in_code():
    llm = LLMConfig(base_url="https://llm.example/v1", api_key=SecretStr("k"), model="m")
    config = DbSayConfig(read_dsn=SecretStr("postgresql://db/shop"), llm=llm)
    assert config.write_dsn is None
    assert config.state_path.name == ".dbsay"
