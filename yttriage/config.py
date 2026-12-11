import json
import os
import re
import sqlite3
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Env overrides (used by the Docker image): YTTRIAGE_CONFIG, YTTRIAGE_HOST, YTTRIAGE_PORT
CONFIG_PATH = Path(os.environ.get("YTTRIAGE_CONFIG", ROOT / "config.toml"))

DEFAULTS = {
    "general": {"host": "127.0.0.1", "port": 8792, "db_path": "data/yttriage.db",
                "poll_interval_minutes": 120, "max_age_days": 14, "assume_watched_pct": 100,
                "max_watch_hours": 4, "opened_below_pct": 5},
    "youtube": {"cookies_file": "data/cookies.txt", "transcript_languages": ["en"], "comments_per_video": 10,
                "subscription_sync_hours": 24, "oauth_redirect": ""},
    "llm": {"provider": "anthropic", "base_url": "", "triage_model": "claude-opus-5-5",
            "summary_model": "claude-opus-5-5", "chat_model": "claude-opus-5-5",
            "triage_effort": "low", "summary_effort": "medium", "chat_effort": "medium", "fallbacks": True,
            "daily_limit_usd": 0},
    "triage": {"auto": True, "batch_size": 15, "skip_shorts": True, "min_duration_s": 0,
               "max_duration_s": 0, "use_comments": True,
               "learn": True},
    "embed": {"provider": "local", "model": "BAAI/bge-small-en-v1.5", "base_url": "", "auto": True,
              "backend": "numpy"},
    "rerank": {"enabled": True, "model": "Xenova/ms-marco-MiniLM-L-6-v2", "candidates": 30},
    "usage": {"keep_text_days": 90, "max_text_mb": 200, "prices": {}},
}


def _load_dotenv():
    """Minimal .env loader for native runs (Docker passes env_file itself). Existing env wins."""
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip()
        if v[:1] in ('"', "'") and v[1:].find(v[0]) >= 0:  # quoted: take what's inside
            v = v[1:1 + v[1:].find(v[0])]
        else:  # unquoted: ' #' starts a comment (same rule as docker compose)
            v = "" if v.startswith("#") else v.split(" #", 1)[0].strip()
        if v:
            os.environ.setdefault(k.strip(), v)


_load_dotenv()


# ── overrides from the app (Settings → Configuration) ──
# Values changed in the UI are stored in the DB (settings table, key OVERRIDE_KEY, JSON {"section.key": value}) and
# laid over config.toml on every load_config(); the file is never written. Only the keys below can be overridden:
# all are read per use, so a change applies without a restart. Kept file-only on purpose: host/port/db_path (read
# at start), cookies_file, llm base_url (where requests and API keys go) and the embedding model. The provider can be
# switched in the app, but only between fixed presets whose endpoint is set here, never typed in the UI.
OVERRIDE_KEY = "config_overrides"
PROVIDERS = ["anthropic", "openai", "ollama"]  # the app's choices; "custom" = an OpenAI-compatible base_url in the file
OPENAI_URL = "https://api.openai.com/v1"


def ollama_url() -> str:
    """Ollama's OpenAI-compatible endpoint: OLLAMA_BASE_URL from the environment, else localhost (from Docker:
    http://host.docker.internal:11434/v1)."""
    return (os.environ.get("OLLAMA_BASE_URL", "").strip() or "http://localhost:11434/v1").rstrip("/")


def provider_preset(cfg: dict) -> str:
    """Which provider choice cfg amounts to: anthropic | openai | ollama | custom (another OpenAI-compatible URL)."""
    c = cfg["llm"]
    if c.get("provider") in ("anthropic", "ollama"):
        return c["provider"]
    url = (c.get("base_url") or "").rstrip("/")
    if url in ("", OPENAI_URL):
        return "openai"
    if ":11434" in url or url == ollama_url():
        return "ollama"
    return "custom"


def file_value(key: str, cfg: dict):
    """A key's value as the Configuration page shows and compares it (the provider as its preset)."""
    if key == "llm.provider":
        return provider_preset(cfg)
    section, name = key.split(".", 1)
    return cfg[section].get(name, "")
_EFFORT = ["low", "medium", "high"]
_REASONING = ["anthropic", "openai"]  # providers that take an effort setting (OpenAI: reasoning effort)
SECTION_TITLES = {"general": "Polling & watch time", "youtube": "YouTube", "llm": "AI models", "triage": "Triage",
                  "rerank": "Search", "embed": "Search", "usage": "AI usage log"}
EDITABLE: dict[str, dict] = {
    "general.poll_interval_minutes": {"type": "int", "min": 5, "max": 10080, "label": "Check subscriptions every",
                                      "unit": "min"},
    "general.max_age_days": {"type": "int", "min": 1, "max": 3650, "unit": "days",
                             "label": "Ignore subscription videos older than",
                             "help": "Applies to the first check of a channel."},
    "general.assume_watched_pct": {"type": "int", "min": 0, "max": 100, "unit": "%",
                                   "label": "A watch without a known percent counts as",
                                   "help": "Used when Watch time's Unknown counts as is on config.toml."},
    "general.max_watch_hours": {"type": "float", "min": 0.1, "max": 48, "unit": "h",
                                "label": "One watch counts at most"},
    "general.opened_below_pct": {"type": "int", "min": 0, "max": 100, "unit": "%",
                                 "label": "Show \"Opened\" instead of \"Watched\" below",
                                 "help": "A watched video with a lower percent shows as Opened. 0 = off."},
    "youtube.transcript_languages": {"type": "list", "label": "Transcript languages",
                                     "help": "Language codes in order of preference, e.g. en, de."},
    "youtube.comments_per_video": {"type": "int", "min": 0, "max": 100, "label": "Top comments per video",
                                   "help": "0 = off. Needs a YouTube API key."},
    "youtube.subscription_sync_hours": {"type": "int", "min": 0, "max": 8760, "unit": "h",
                                        "label": "Sync the subscription list every", "help": "0 = off."},
    "llm.provider": {"type": "choice", "options": PROVIDERS, "label": "AI provider",
                     "help": "Keys come from .env. Ollama runs models on your own machine."},
    "llm.triage_model": {"type": "str", "label": "Triage model", "help": "Runs on every new video."},
    "llm.triage_effort": {"type": "choice", "options": _EFFORT, "label": "Triage effort", "only": _REASONING},
    "llm.summary_model": {"type": "str", "label": "Summary model"},
    "llm.summary_effort": {"type": "choice", "options": _EFFORT, "label": "Summary effort", "only": _REASONING},
    "llm.chat_model": {"type": "str", "label": "Chat model"},
    "llm.chat_effort": {"type": "choice", "options": _EFFORT, "label": "Chat effort", "only": _REASONING,
                        "help": "How long the model thinks before answering. Higher is better at multi-step "
                                "questions and costs more output tokens."},
    "llm.help_model": {"type": "str", "optional": True, "label": "Help assistant model",
                       "help": "Empty = claude-haiku-5-5 (Anthropic) or the chat model."},
    "llm.fallbacks": {"type": "bool", "label": "Retry refused requests on a fallback model",
                  "only": "anthropic"},
    "llm.daily_limit_usd": {"type": "float", "min": 0, "max": 10000, "unit": "USD", "label": "Daily AI spending limit",
                            "help": "0 = off. AI pauses until midnight once today's estimated cost reaches it."},
    "triage.auto": {"type": "bool", "label": "Triage new videos automatically"},
    "triage.batch_size": {"type": "int", "min": 1, "max": 50, "label": "Videos per LLM call"},
    "triage.skip_shorts": {"type": "bool", "label": "Skip Shorts without asking the AI"},
    "triage.min_duration_s": {"type": "int", "min": 0, "max": 86400, "unit": "s",
                              "label": "Skip videos shorter than", "help": "0 = off."},
    "triage.max_duration_s": {"type": "int", "min": 0, "max": 86400, "unit": "s",
                              "label": "Skip videos longer than", "help": "0 = off."},
    "triage.use_comments": {"type": "bool", "label": "Include top comments in triage"},
    "triage.learn": {"type": "bool", "label": "Learn from your ratings, comments and playlists",
                     "help": "Triage also reads what the AI learned about you and your ratings of comparable videos. "
                             "The summary is rebuilt at most once a day, only after your data changed."},
    "embed.auto": {"type": "bool", "label": "Embed new videos for meaning search"},
    "rerank.enabled": {"type": "bool", "label": "Re-score search results with the local re-ranker"},
    "rerank.candidates": {"type": "int", "min": 5, "max": 200, "label": "Results to re-score"},
    "usage.keep_text_days": {"type": "int", "min": 1, "max": 3650, "unit": "days", "label": "Keep prompt texts for"},
    "usage.max_text_mb": {"type": "int", "min": 10, "max": 10000, "unit": "MB", "label": "Prompt texts at most"},
}


def validate(key: str, value):
    """The value coerced to the key's type; ValueError with a readable message when it isn't allowed."""
    spec = EDITABLE.get(key)
    if spec is None:
        raise ValueError(f"{key} can't be changed in the app")
    t, label = spec["type"], spec["label"]
    if t == "bool":
        if not isinstance(value, bool):
            raise ValueError(f"{label}: expected on or off")
        return value
    if t in ("int", "float"):
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            raise ValueError(f"{label}: expected a number")
        try:
            v = float(value)
        except ValueError:
            raise ValueError(f"{label}: expected a number") from None
        if t == "int":
            if v != int(v):
                raise ValueError(f"{label}: expected a whole number")
            v = int(v)
        if not spec["min"] <= v <= spec["max"]:
            raise ValueError(f"{label}: must be between {spec['min']} and {spec['max']}")
        return v
    if t == "choice":
        if value not in spec["options"]:
            raise ValueError(f"{label}: must be one of {', '.join(spec['options'])}")
        return value
    if t == "list":
        items = value.split(",") if isinstance(value, str) else value
        if not isinstance(items, list):
            raise ValueError(f"{label}: expected a list")
        out = [str(x).strip() for x in items if str(x).strip()]
        if not out or any(not re.fullmatch(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*", x) for x in out):
            raise ValueError(f"{label}: expected language codes such as en, de, pt-BR")
        return out
    if not isinstance(value, str):  # str
        raise ValueError(f"{label}: expected text")
    v = value.strip()
    if (not v and not spec.get("optional")) or len(v) > 200 or any(ch in v for ch in "\n\r\t"):
        raise ValueError(f"{label}: expected a model name")
    return v


def parse_overrides(text: str | None) -> dict:
    """The stored JSON as a dict; {} when it is missing or broken."""
    try:
        d = json.loads(text or "{}")
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def read_overrides(path: Path) -> dict:
    """The app's overrides from the DB at path ({} when there is no DB or none are stored). Read-only: the DB is
    created and migrated by db.connect, not here."""
    if not path.exists():
        return {}
    try:
        c = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
        try:
            r = c.execute("SELECT value FROM settings WHERE key=?", (OVERRIDE_KEY,)).fetchone()
        finally:
            c.close()
    except sqlite3.Error:
        return {}
    return parse_overrides(r[0] if r else None)


def apply_overrides(cfg: dict, overrides: dict) -> dict:
    """Lay the overrides over cfg. Unknown keys and values that no longer validate are ignored (never fatal)."""
    for key, value in overrides.items():
        try:
            v = validate(key, value)
        except ValueError:
            continue
        section, name = key.split(".", 1)
        cfg.setdefault(section, {})[name] = v
        if key == "llm.provider":  # a preset brings its own endpoint; the file's base_url is for the file's provider
            cfg["llm"]["base_url"] = {"openai": OPENAI_URL, "ollama": ollama_url()}.get(v, "")
    return cfg


def load_config(path: Path | None = None, overrides: bool = True) -> dict:
    """config.toml with defaults filled in, then the app's overrides (overrides=False: the file alone)."""
    path = path or CONFIG_PATH
    if not path.exists():
        raise SystemExit(f"Config not found: {path}\nCopy config.example.toml to config.toml first.")
    with open(path, "rb") as f:
        cfg = tomllib.load(f)
    for section, values in DEFAULTS.items():
        s = cfg.setdefault(section, {})
        for k, v in values.items():
            s.setdefault(k, v)
    if overrides:
        apply_overrides(cfg, read_overrides(db_path(cfg)))
    g = cfg["general"]
    if os.environ.get("YTTRIAGE_HOST"):
        g["host"] = os.environ["YTTRIAGE_HOST"]
    if os.environ.get("YTTRIAGE_PORT"):
        g["port"] = int(os.environ["YTTRIAGE_PORT"])
    return cfg


def resolve(p: str) -> Path:
    path = Path(p)
    return path if path.is_absolute() else ROOT / path


def db_path(cfg: dict) -> Path:
    return resolve(cfg["general"]["db_path"])


def youtube_api_key() -> str:
    return os.environ.get("YOUTUBE_API_KEY", "").strip()


def cookies_path(cfg: dict) -> Path | None:
    """The cookies file, or None. It holds a full Google sign-in, so it is made owner-only (0600) on every use:
    a fresh browser export usually arrives readable by everyone."""
    p = resolve(cfg["youtube"]["cookies_file"])
    if not p.exists():
        return None
    try:
        if p.stat().st_mode & 0o077:
            p.chmod(0o600)
    except OSError:  # e.g. a read-only bind mount in Docker: still usable
        pass
    return p
