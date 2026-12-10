"""Help pages, the help assistant and the guided tour: content stays consistent with the app as it changes."""
import json
import re
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from yttriage import chat, db, helpdocs, runner, tools
from yttriage.config import DEFAULTS
from yttriage.web import app

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "frontend" / "src"


def _frontend() -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in SRC.rglob("*.tsx")) + "\n" + \
        "\n".join(p.read_text(encoding="utf-8") for p in SRC.rglob("*.ts"))


def _routes() -> list[str]:
    """Paths from the router in main.tsx, as app paths: '' -> '/', 'video/:id' -> '/video/:id'."""
    main = (SRC / "main.tsx").read_text(encoding="utf-8")
    return ["/"] + ["/" + p for p in re.findall(r"path: '([^'*]+)'", main)]


def test_entries_parse_with_unique_ids():
    entries = helpdocs.entries()
    assert len(entries) > 40
    ids = [e.id for e in entries]
    assert len(ids) == len(set(ids)), "duplicate help ids"
    for e in entries:
        assert e.question and e.markdown, e.id
        assert re.fullmatch(r"[a-z0-9-]+", e.id), e.id


def test_every_page_pattern_is_a_real_route():
    routes = _routes()
    for e in helpdocs.entries():
        for pattern in e.pages:
            ok = any(r == pattern or (pattern.endswith("/") and r.startswith(pattern)) for r in routes)
            assert ok, f"{e.id}: page {pattern} is not a route in main.tsx"


def test_every_page_has_help():
    for r in _routes():
        path = re.sub(r":\w+", "x", r)
        if path.startswith("/outputs/") or path == "/settings/usage/x":
            continue  # detail pages of lists that have help
        assert helpdocs.for_page(path), f"no help entry lists page {r}"


def test_help_links_resolve():
    ids = {e.id for e in helpdocs.entries()}
    text = "\n".join(p.read_text(encoding="utf-8") for p in helpdocs.DIR.glob("*.md")) + _frontend()
    for link in re.findall(r"/help#([a-z0-9-]+)", text):
        assert link in ids, f"/help#{link} points at no help entry"


def test_helptip_ids_exist():
    ids = {e.id for e in helpdocs.entries()}
    used = []
    for m in re.finditer(r"<HelpTip id=(\"[^\"]+\"|\{[^}]+\})", _frontend()):
        used += re.findall(r"['\"]([a-z0-9-]+)['\"]", m.group(1))
    assert used, "no HelpTip found"
    for i in used:
        assert i in ids, f"HelpTip id {i} is not a help entry"


def test_tour_anchors_exist():
    chapters = (SRC / "guidance" / "tour" / "chapters.ts").read_text(encoding="utf-8")
    anchors = set(re.findall(r"anchor: '([^']+)'", chapters))
    assert len(anchors) > 15
    marked = set(re.findall(r'data-tour="([^"]+)"', _frontend()))
    missing = anchors - marked
    assert not missing, f"tour anchors without a data-tour element: {sorted(missing)}"


def test_search_and_corpus():
    assert helpdocs.search("cookies watch later")[0].id in {"cookies", "import-wl", "wl-empty"}
    assert helpdocs.search("") == []
    corpus = helpdocs.corpus()
    assert "link: /help#channel-ratings" in corpus and "<!--" not in corpus


# ── API, assistant and tools ──

@pytest.fixture
def client(tmp_path, monkeypatch):
    path = tmp_path / "t.db"
    db.connect(path).close()
    monkeypatch.setattr(runner, "conn", lambda: db.connect(path))
    monkeypatch.setattr(chat, "load_config", lambda: {})
    return TestClient(app)


def test_api_help(client):
    d = client.get("/api/help", params={"page": "/video/abc"}).json()
    assert d["topics"][0]["entries"][0]["html"].startswith("<")
    assert "verdicts" in d["page"] and "channel-ratings" in d["page"]


def test_help_chat_kind_and_page(client, monkeypatch):
    seen, done = {}, threading.Event()

    def fake_run(conn, cfg, history, on_tool=None, on_text=None, kind="library", page="", **kw):
        seen.update(kind=kind, page=page)
        done.set()
        return {"reply": "See [ratings](/help#channel-ratings)", "tool_calls": []}

    monkeypatch.setattr(chat, "run", fake_run)
    sid = client.post("/api/chats", json={"text": "how do ratings work?", "kind": "help", "page": "/channels"}).json()["id"]
    assert done.wait(5)
    assert seen == {"kind": "help", "page": "/channels"}
    for _ in range(50):  # the reply is stored right after run() returns
        if len(client.get(f"/api/chats/{sid}").json()["messages"]) == 2:
            break
        threading.Event().wait(0.05)
    d = client.get(f"/api/chats/{sid}").json()
    assert d["kind"] == "help" and len(d["messages"]) == 2
    assert client.get("/api/chats").json() == []  # the Chat page lists library chats only
    assert client.get("/api/chats", params={"kind": "help"}).json()[0]["id"] == sid
    assert client.post("/api/chats", json={"text": "x", "kind": "admin"}).status_code == 400


def test_modes_keep_their_tool_boundary():
    cfg = {k: dict(v) for k, v in DEFAULTS.items()}
    h = chat.Mode(cfg, "help", "/channels")
    assert [t["name"] for t in h.tools] == ["get_app_state"]
    assert "link: /help#verdicts" in h.system and "/channels" in h.context
    assert h.model == "claude-haiku-5-5"
    lib = chat.Mode(cfg)
    assert "search_help" in {t["name"] for t in lib.tools} and lib.context == ""
    cfg["llm"]["provider"] = "openai"
    assert chat.help_model(cfg) == cfg["llm"]["chat_model"]
    cfg["llm"]["help_model"] = "small"
    assert chat.help_model(cfg) == "small"


def test_app_state_has_no_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("YOUTUBE_API_KEY", "secret-key-123")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret-ant-456")
    cfg = {k: dict(v) for k, v in DEFAULTS.items()}
    cfg["general"]["db_path"] = str(tmp_path / "t.db")
    conn = db.connect(tmp_path / "t.db")
    out = tools.get_app_state(conn, cfg)
    dumped = json.dumps(out, default=str)
    assert "secret" not in dumped
    assert out["youtube_api_key_set"] is True and "counts" in out
    assert tools.call_help_tool(conn, cfg, "search_videos", {}) == {"error": "unknown tool search_videos"}


def test_search_help_tool():
    r = tools.search_help("channel rating")
    assert r["entries"][0]["link"].startswith("/help#")
