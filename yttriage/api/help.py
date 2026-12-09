"""Help content (yttriage/helpdocs.py): every topic for the Help page, or the entries for one page for the help panel."""
from fastapi import APIRouter

from .. import helpdocs as help_mod
from .deps import render_md

router = APIRouter(tags=["help"])


def _entry(e: help_mod.Entry) -> dict:
    return {"id": e.id, "question": e.question, "text": e.markdown, "html": render_md(e.markdown), "pages": e.pages}


@router.get("/help")
def get_help(page: str = ""):
    out = {"topics": [{"slug": t.slug, "title": t.title, "intro": t.intro, "entries": [_entry(e) for e in t.entries]}
                      for t in help_mod.topics()]}
    if page:
        out["page"] = [e.id for e in help_mod.for_page(page)]
    return out
