"""Mini-apps (launcher, one app's form and results, runs) and the Outputs they save."""
from dataclasses import asdict

from fastapi import APIRouter, Body, HTTPException

from .. import runner
from ..apps import GENERIC_ICON, App, registry
from .deps import conn, render_md, row, rows

router = APIRouter(tags=["apps"])


def _app(name: str, a: App, count: int = 0) -> dict:
    return {"name": name, "title": a.title, "description": a.description, "icon": a.icon or GENERIC_ICON,
            "href": a.href, "uses_llm": a.uses_llm, "fields": [asdict(f) for f in a.fields], "outputs": count}


@router.get("/apps")
def list_apps():
    with conn() as c:
        counts = {r["app"]: r["n"] for r in c.execute("SELECT app, count(*) n FROM outputs GROUP BY app")}
    return {"apps": [_app(n, a, counts.get(n, 0)) for n, a in registry().items()],
            "total_outputs": sum(counts.values())}


@router.get("/apps/{name}")
def get_app(name: str):
    apps = registry()
    if name not in apps:
        raise HTTPException(404, "No such mini-app")
    with conn() as c:
        playlists = rows(c.execute("SELECT id, title, item_count FROM playlists ORDER BY title"))
        outputs = rows(c.execute("SELECT id, title, created_at FROM outputs WHERE app=? ORDER BY id DESC LIMIT 100",
                                 (name,)))
    return {"app": _app(name, apps[name]), "playlists": playlists, "outputs": outputs}


@router.post("/apps/{name}")
def run_app(name: str, body: dict = Body(default={})):
    apps = registry()
    if name not in apps:
        raise HTTPException(404, "No such mini-app")
    return {"started": runner.start(f"app:{name}", apps[name].title, runner.app_job, name, body)}


@router.get("/outputs")
def list_outputs():
    titles = {n: a.title for n, a in registry().items()}
    with conn() as c:
        out = rows(c.execute("SELECT id, app, title, created_at FROM outputs ORDER BY id DESC LIMIT 500"))
    for o in out:
        o["app_title"] = titles.get(o["app"], "")
    return out


@router.get("/outputs/{oid}")
def get_output(oid: int):
    with conn() as c:
        o = row(c.execute("SELECT * FROM outputs WHERE id=?", (oid,)).fetchone())
    if o is None:
        raise HTTPException(404, "No such document")
    a = registry().get(o["app"])
    return {**o, "html": render_md(o["markdown"]), "app_title": a.title if a else ""}


@router.post("/outputs/{oid}/delete")
def delete_output(oid: int):
    with conn() as c:
        c.execute("DELETE FROM outputs WHERE id=?", (oid,))
        c.commit()
    return {"ok": True}
