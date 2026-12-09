"""Chat conversations, library (Chat page) or help (the help panel): stored; replies run in the background
(chat.start) and the page polls."""
import time

from fastapi import APIRouter, Body, HTTPException

from .. import chat as chat_mod, chat_prompts, llm, runner
from ..config import load_config
from .deps import conn, json_list, render_md, rows

router = APIRouter(tags=["chat"])


def _text(body: dict) -> str:
    text = str(body.get("text") or "").strip()
    if not text:
        raise HTTPException(400, "Empty message")
    return text


def _page(body: dict) -> str:
    page = str(body.get("page") or "")[:200]
    return page if page.startswith("/") else ""


@router.get("/chats")
def list_chats(kind: str = "library"):
    with conn() as c:
        out = rows(c.execute("SELECT id, title, updated_at FROM chat_sessions WHERE kind=? "
                             "ORDER BY updated_at DESC, id DESC", (kind,)))
    for s in out:
        s["running"] = s["id"] in chat_mod.ACTIVE
    return out


@router.get("/chats/prompts")
def get_prompts():
    """Conversation starters for an empty chat: the stored AI-made ones, or free ones built from the library.
    refresh: true when the page should ask for new ones (POST) because they are a day old; at most once an hour."""
    with conn() as c:
        d = chat_prompts.load(c)
        d["refresh"] = chat_prompts.stale(d) and llm.ai_enabled(load_config()) and chat_prompts.may_retry(c)
    return d


@router.post("/chats/prompts")
def new_prompts():
    """New AI-made starters now (the Chat page's refresh button)."""
    cfg = load_config()
    try:
        with conn() as c:
            return chat_prompts.generate(c, cfg)
    except llm.LLMError as e:
        raise HTTPException(409 if isinstance(e, llm.LLMDisabled) else 502, runner._message(e)) from e


@router.post("/chats")
def new_chat(body: dict = Body(...)):
    text = _text(body)
    kind = body.get("kind") or "library"
    if kind not in chat_mod.KINDS:
        raise HTTPException(400, "kind must be library or help")
    with conn() as c:
        sid = chat_mod.create_session(c, text, kind)
        chat_mod.start(c, sid, text, _page(body))
    return {"id": sid}


@router.get("/chats/{sid}")
def get_chat(sid: int):
    with conn() as c:
        s = c.execute("SELECT id, title, kind, updated_at FROM chat_sessions WHERE id=?", (sid,)).fetchone()
        if s is None:
            raise HTTPException(404, "No such chat")
        msgs = rows(c.execute("SELECT id, role, content, tools FROM chat_messages WHERE session_id=? ORDER BY id",
                              (sid,)))
    for m in msgs:
        m["tools"] = json_list(m["tools"])
        m["html"] = render_md(m["content"]) if m["role"] == "assistant" else ""
    active = chat_mod.ACTIVE.get(sid)
    running = None
    if active:
        running = {"elapsed": round(time.time() - active["started"]), "tools": list(active["tools"]),
                   "html": render_md(active["text"])}
    return {**dict(s), "messages": msgs, "running": running}


@router.post("/chats/{sid}/messages")
def send(sid: int, body: dict = Body(...)):
    text = _text(body)
    with conn() as c:
        if c.execute("SELECT 1 FROM chat_sessions WHERE id=?", (sid,)).fetchone() is None:
            raise HTTPException(404, "No such chat")
        if not chat_mod.start(c, sid, text, _page(body)):
            raise HTTPException(409, "Still answering the previous message")
    return {"ok": True}


@router.post("/chats/{sid}/delete")
def delete_chat(sid: int):
    with conn() as c:
        c.execute("DELETE FROM chat_messages WHERE session_id=?", (sid,))
        c.execute("DELETE FROM chat_sessions WHERE id=?", (sid,))
        c.commit()
    return {"ok": True}
