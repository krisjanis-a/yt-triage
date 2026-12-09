"""AI usage (Settings -> AI usage): logged LLM calls, token totals and estimated costs. Read-only: the log is
pruned automatically and cleared only from the CLI (`yttriage usage prune | clear`)."""
from fastapi import APIRouter, HTTPException

from .. import usage
from ..config import load_config
from .deps import conn

router = APIRouter(tags=["usage"])


@router.get("/usage/stats")
def get_stats(days: int = 30):
    with conn() as c:
        return usage.stats(c, load_config(), max(1, min(365, days)))


@router.get("/usage/calls")
def get_calls(feature: str = "", model: str = "", status: str = "", trigger: str = "", ref: str = "",
              since: str = "", until: str = "", before: int | None = None, limit: int = 50):
    with conn() as c:
        return usage.calls(c, load_config(), feature, model, status, trigger, ref, since, until, before, limit)


@router.get("/usage/calls/{call_id}")
def get_call(call_id: int):
    with conn() as c:
        r = usage.call(c, load_config(), call_id)
    if r is None:
        raise HTTPException(404, "No such call")
    return r
