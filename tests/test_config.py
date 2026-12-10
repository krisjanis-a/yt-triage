"""Configuration overrides: values changed in the app are stored in the DB and laid over config.toml, never written
to the file."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from yttriage import config, db, runner
from yttriage.api import settings


@pytest.fixture
def env(tmp_path, monkeypatch):
    path = tmp_path / "t.db"
    toml = tmp_path / "config.toml"
    toml.write_text(f'[general]\ndb_path = "{path.as_posix()}"\npoll_interval_minutes = 60\n'
                    '[llm]\ntriage_model = "file-model"\n')
    db.connect(path).close()
    monkeypatch.setattr(config, "CONFIG_PATH", toml)
    monkeypatch.setattr(runner, "conn", lambda: db.connect(path))
    app = FastAPI()
    app.include_router(settings.router, prefix="/api")
    return TestClient(app), toml


def _field(view, key):
    return next(f for g in view["groups"] for f in g["fields"] if f["key"] == key)


def test_override_applies_to_load_config_and_leaves_the_file_alone(env):
    tc, toml = env
    before = toml.read_text()
    r = tc.post("/api/settings/config", json={"values": {"llm.triage_model": "app-model", "triage.batch_size": "20",
                                                         "youtube.transcript_languages": "en, de"}})
    assert r.status_code == 200
    f = _field(r.json(), "llm.triage_model")
    assert f["value"] == "app-model" and f["file_value"] == "file-model" and f["overridden"]
    cfg = config.load_config()
    assert cfg["llm"]["triage_model"] == "app-model"
    assert cfg["triage"]["batch_size"] == 20
    assert cfg["youtube"]["transcript_languages"] == ["en", "de"]
    assert config.load_config(overrides=False)["llm"]["triage_model"] == "file-model"
    assert toml.read_text() == before


def test_null_or_the_file_value_removes_the_override(env):
    tc, _ = env
    tc.post("/api/settings/config", json={"values": {"general.poll_interval_minutes": 30, "llm.triage_model": "x"}})
    view = tc.post("/api/settings/config", json={"values": {"general.poll_interval_minutes": 60,
                                                            "llm.triage_model": None}}).json()
    assert not _field(view, "general.poll_interval_minutes")["overridden"]
    assert not _field(view, "llm.triage_model")["overridden"]
    cfg = config.load_config()
    assert cfg["general"]["poll_interval_minutes"] == 60 and cfg["llm"]["triage_model"] == "file-model"


@pytest.mark.parametrize("values", [
    {"general.db_path": "elsewhere.db"},           # not editable
    {"llm.base_url": "https://example.invalid"},  # not editable: where API keys are sent
    {"general.poll_interval_minutes": 1},         # below the minimum
    {"triage.batch_size": 2.5},                   # not a whole number
    {"triage.auto": "yes"},                       # not a bool
    {"llm.triage_effort": "max"},                 # not an option
    {"llm.triage_model": ""},                     # required
    {"youtube.transcript_languages": "en; rm -rf"},
])
def test_invalid_values_are_refused_and_nothing_is_saved(env, values):
    tc, _ = env
    r = tc.post("/api/settings/config", json={"values": {"llm.chat_model": "ok-model", **values}})
    assert r.status_code == 400
    assert config.load_config()["llm"]["chat_model"] == config.DEFAULTS["llm"]["chat_model"]


def test_stale_or_broken_overrides_never_break_loading(env):
    tc, toml = env
    c = runner.conn()
    db.set_setting(c, config.OVERRIDE_KEY, '{"general.port": 1, "triage.batch_size": "nope", "llm.chat_model": "m"}')
    c.close()
    cfg = config.load_config()
    assert cfg["general"]["port"] == config.DEFAULTS["general"]["port"]
    assert cfg["triage"]["batch_size"] == config.DEFAULTS["triage"]["batch_size"]
    assert cfg["llm"]["chat_model"] == "m"
    c = runner.conn()
    db.set_setting(c, config.OVERRIDE_KEY, "not json")
    c.close()
    assert config.load_config()["llm"]["chat_model"] == config.DEFAULTS["llm"]["chat_model"]


def test_no_db_yet_means_no_overrides(tmp_path, monkeypatch):
    toml = tmp_path / "config.toml"
    toml.write_text(f'[general]\ndb_path = "{(tmp_path / "missing.db").as_posix()}"\n')
    monkeypatch.setattr(config, "CONFIG_PATH", toml)
    assert config.load_config()["llm"]["triage_model"] == config.DEFAULTS["llm"]["triage_model"]
    assert not (tmp_path / "missing.db").exists()


# ── AI provider presets, availability and model lists ──

from yttriage import llm, llm_models  # noqa: E402


@pytest.fixture
def providers(env, monkeypatch):
    """Provider status without network: OpenAI needs a key, Ollama is unreachable, Anthropic lists two models."""
    llm_models._cache.clear()
    fake = {
        "anthropic": {"available": True, "models": [{"id": "claude-opus-5-5", "label": "Claude Opus 5.5"},
                                                    {"id": "claude-haiku-5-5", "label": "Claude Haiku 5.5"}]},
        "openai": {"available": False, "reason": "No OPENAI_API_KEY in .env"},
        "ollama": {"available": False, "reason": "Ollama isn't reachable"},
    }
    monkeypatch.setattr(llm_models, "_check", lambda cfg, p: fake[p])
    return env


def test_switching_provider_uses_the_preset_endpoint(providers):
    tc, toml = providers
    toml.write_text(toml.read_text().replace("[llm]\n", '[llm]\nprovider = "openai"\n'
                                             'base_url = "https://api.openai.com/v1"\n'))
    r = tc.post("/api/settings/config", json={"values": {"llm.provider": "anthropic"}})
    f = _field(r.json(), "llm.provider")
    assert r.status_code == 200 and f["overridden"] and (f["value"], f["file_value"]) == ("anthropic", "openai")
    cfg = config.load_config()
    assert cfg["llm"]["provider"] == "anthropic" and cfg["llm"]["base_url"] == ""
    # back to the file's provider drops the override, and the file's base_url applies again
    tc.post("/api/settings/config", json={"values": {"llm.provider": None}})
    assert config.load_config()["llm"]["base_url"] == "https://api.openai.com/v1"


def test_ollama_preset_sends_no_openai_key(providers, monkeypatch):
    llm_models._cache["ollama"] = (9e18, {"available": True, "models": []})
    tc, _ = providers
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://ollama.lan:11434/v1/")
    assert tc.post("/api/settings/config", json={"values": {"llm.provider": "ollama"}}).status_code == 200
    cfg = config.load_config()
    assert cfg["llm"]["base_url"] == "http://ollama.lan:11434/v1"
    p = llm.get(cfg)
    assert p.base_url == "http://ollama.lan:11434/v1" and p.headers == {}


def test_unavailable_provider_cannot_be_saved(providers):
    tc, _ = providers
    r = tc.post("/api/settings/config", json={"values": {"llm.provider": "openai"}})
    assert r.status_code == 400 and "OPENAI_API_KEY" in r.json()["detail"]
    assert config.load_config()["llm"]["provider"] == "anthropic"


def test_llm_overview_lists_availability_models_cost_and_suggestions(providers):
    tc, _ = providers
    d = tc.get("/api/settings/llm").json()
    assert d["current"] == "anthropic"
    by = {p["id"]: p for p in d["providers"]}
    assert set(by) == {"anthropic", "openai", "ollama"}
    assert not by["openai"]["available"] and "OPENAI_API_KEY" in by["openai"]["reason"]
    tiers = {m["id"]: m["cost"]["tier"] for m in by["anthropic"]["models"]}
    assert tiers == {"claude-opus-5-5": "high", "claude-haiku-5-5": "low"}
    assert by["anthropic"]["suggested"]["llm.triage_model"] == "claude-haiku-5-5"


def test_custom_endpoint_in_the_file_is_listed_and_kept(env, monkeypatch):
    tc, toml = env
    toml.write_text(toml.read_text().replace("[llm]\n", '[llm]\nprovider = "openai"\n'
                                             'base_url = "https://openrouter.ai/api/v1"\n'))
    assert config.provider_preset(config.load_config()) == "custom"
    llm_models._cache.clear()
    monkeypatch.setattr(llm_models, "_check", lambda cfg, p: {"available": True, "models": []})
    ids = [p["id"] for p in tc.get("/api/settings/llm").json()["providers"]]
    assert ids == ["anthropic", "openai", "ollama", "custom"]
    assert _field(tc.get("/api/settings/config").json(), "llm.provider")["value"] == "custom"


@pytest.mark.parametrize("provider, model, prices, tier, source", [
    ("anthropic", "claude-sonnet-5-5", {}, "mid", "list"),
    ("anthropic", "claude-fable-5-2", {}, "high", "list"),
    ("openai", "gpt-5.4-mini", {}, "low", "guess"),
    ("openai", "gpt-5.5", {}, "mid", "guess"),
    ("openai", "gpt-5.5-pro", {}, "high", "guess"),
    ("openai", "gpt-5.5", {"gpt-5.5": {"input": 1.0, "output": 30.0}}, "high", "config"),
    ("ollama", "llama3:70b", {}, "free", "local"),
])
def test_cost_hint(provider, model, prices, tier, source):
    cfg = {"usage": {"prices": prices}}
    c = llm_models.cost(cfg, provider, model)
    assert (c["tier"], c["source"]) == (tier, source)


def test_choosing_the_files_custom_endpoint_removes_the_override(env, monkeypatch):
    tc, toml = env
    toml.write_text(toml.read_text().replace("[llm]\n", '[llm]\nprovider = "openai"\n'
                                             'base_url = "https://openrouter.ai/api/v1"\n'))
    llm_models._cache.clear()
    monkeypatch.setattr(llm_models, "_check", lambda cfg, p: {"available": True, "models": []})
    tc.post("/api/settings/config", json={"values": {"llm.provider": "anthropic"}})
    r = tc.post("/api/settings/config", json={"values": {"llm.provider": "custom"}})
    assert r.status_code == 200 and not _field(r.json(), "llm.provider")["overridden"]
    assert config.load_config()["llm"]["base_url"] == "https://openrouter.ai/api/v1"


def test_price_matches_the_model_or_its_snapshot_not_a_longer_name():
    cfg = {"usage": {"prices": {"gpt-5.4": {"input": 2.0, "output": 16.0}}}}
    assert llm_models.cost(cfg, "openai", "gpt-5.4-2026-03-05")["source"] == "config"
    mini = llm_models.cost(cfg, "openai", "gpt-5.4-mini")
    assert (mini["tier"], mini["source"]) == ("low", "guess")


def test_dated_snapshots_are_hidden_when_the_alias_is_listed(monkeypatch):
    class R:
        status_code = 200
        def json(self):
            return {"data": [{"id": "gpt-5", "created": 2}, {"id": "gpt-5-2025-08-07", "created": 1},
                             {"id": "gpt-4o-2024-11-20", "created": 0}, {"id": "text-embedding-3-small"}]}
    monkeypatch.setattr(llm_models.httpx, "get", lambda *a, **k: R())
    ids = [m["id"] for m in llm_models._openai_compat("https://x", "k", "openai")["models"]]
    assert ids == ["gpt-5", "gpt-4o-2024-11-20"]


def test_opened_threshold_defaults_to_5_and_follows_configure(env):
    from yttriage.api import system
    tc, _ = env
    tc.app.include_router(system.router, prefix="/api")
    assert tc.get("/api/state").json()["opened_below_pct"] == 5
    r = tc.post("/api/settings/config", json={"values": {"general.opened_below_pct": "10"}})
    assert r.status_code == 200
    assert tc.get("/api/state").json()["opened_below_pct"] == 10
