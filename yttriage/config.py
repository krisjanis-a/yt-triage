import os
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Env overrides (used by the Docker image): YTTRIAGE_CONFIG, YTTRIAGE_HOST, YTTRIAGE_PORT
CONFIG_PATH = Path(os.environ.get("YTTRIAGE_CONFIG", ROOT / "config.toml"))

DEFAULTS = {
    "general": {"host": "127.0.0.1", "port": 8792, "db_path": "data/yttriage.db",
                "poll_interval_minutes": 120, "max_age_days": 14, "assume_watched_pct": 100,
                "max_watch_hours": 4},
    "youtube": {"cookies_file": "data/cookies.txt", "transcript_languages": ["en"], "comments_per_video": 10,
                "subscription_sync_hours": 24, "oauth_redirect": ""},
    "llm": {"provider": "anthropic", "base_url": "", "triage_model": "claude-opus-5-5",
            "summary_model": "claude-opus-5-5", "chat_model": "claude-opus-5-5",
            "triage_effort": "low", "summary_effort": "medium", "fallbacks": True},
    "triage": {"auto": True, "batch_size": 15, "skip_shorts": True, "min_duration_s": 0,
               "max_duration_s": 0, "use_comments": True},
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


def load_config(path: Path | None = None) -> dict:
    path = path or CONFIG_PATH
    if not path.exists():
        raise SystemExit(f"Config not found: {path}\nCopy config.example.toml to config.toml first.")
    with open(path, "rb") as f:
        cfg = tomllib.load(f)
    for section, values in DEFAULTS.items():
        s = cfg.setdefault(section, {})
        for k, v in values.items():
            s.setdefault(k, v)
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
