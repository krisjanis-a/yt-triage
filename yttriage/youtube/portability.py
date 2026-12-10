"""Daily watch-history export via Google's Data Portability API (resource group myactivity.youtube).

The API is Takeout as an API, for accounts in the EEA: start an export for a time window, wait (about 10 minutes for a
day), download the zips from signed URLs (valid 6 h). Its MyActivity.json has the same entries as Takeout's
watch-history.json, exact watch times included, plus searches/subscriptions that the importer skips.

Its own Google sign-in, apart from the subscription one (oauth.py): Google does not mix this grant with youtube.readonly,
and it is time-based (the user picks 30 or 180 days on Google's screen, then reconnects). Token, pending export and the
end of the last imported window live in data/google_portability.json (owner-only). Network calls never hold the DB.
"""
import base64
import hashlib
import json
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

import httpx

from ..config import resolve
from . import oauth

SCOPE = "https://www.googleapis.com/auth/dataportability.myactivity.youtube"
API = "https://dataportability.googleapis.com/v1"
RESOURCE = "myactivity.youtube"
OVERLAP = timedelta(hours=1)  # each window starts a bit before the last one ended; duplicates are ignored on import
EXPORT_HOURS = 24             # how often an export starts
CHECK_MINUTES = 5             # how often a running export is checked (Google suggests 5-60 min)
RETRY_MINUTES = 60            # wait after a start attempt before the next one
ACCESS_DAYS = 180             # grant length assumed for the end-of-access warning
WARN_DAYS = 7                 # warn this long before it
GIVE_UP_HOURS = 24            # an export still running after this is dropped and started again


class PortabilityError(RuntimeError):
    pass


def path(cfg: dict) -> Path:
    return resolve(cfg["general"]["db_path"]).parent / "google_portability.json"


def load(cfg: dict) -> dict:
    p = path(cfg)
    try:
        return json.loads(p.read_text()) if p.exists() else {}
    except (OSError, ValueError):
        return {}


def save(cfg: dict, data: dict):
    p = path(cfg)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(p.with_suffix(".tmp"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.replace(p.with_suffix(".tmp"), p)
    os.chmod(p, 0o600)


def update(cfg: dict, **fields):
    """Set fields (None removes one) in the state file."""
    data = load(cfg)
    for k, v in fields.items():
        if v is None:
            data.pop(k, None)
        else:
            data[k] = v
    save(cfg, data)


# ── sign-in (same Google client and redirect URI as the subscription sign-in) ──

def start(cfg: dict) -> tuple[str, str, str]:
    """(authorization URL, state, PKCE verifier)."""
    cid, _ = oauth.client()
    if not cid:
        raise oauth.OAuthError("GOOGLE_OAUTH_CLIENT_ID / GOOGLE_OAUTH_CLIENT_SECRET are not set in .env (see README)")
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    params = {"client_id": cid, "redirect_uri": oauth.redirect_uri(cfg), "response_type": "code", "scope": SCOPE,
              "access_type": "offline", "prompt": "consent", "state": state,
              "code_challenge": challenge, "code_challenge_method": "S256"}
    return f"{oauth.AUTH_URL}?{urlencode(params)}", state, verifier


def finish(cfg: dict, code: str, verifier: str):
    cid, secret = oauth.client()
    t = oauth._token_request({"code": code, "client_id": cid, "client_secret": secret,
                              "redirect_uri": oauth.redirect_uri(cfg), "grant_type": "authorization_code",
                              "code_verifier": verifier})
    if SCOPE not in t.get("scope", ""):
        raise oauth.OAuthError("YouTube activity access was not granted (tick it on Google's screen)")
    if not t.get("refresh_token"):
        raise oauth.OAuthError("Google returned no refresh token; disconnect the app at myaccount.google.com and retry")
    # a new grant keeps the import position (last_end) but drops a pending export of the old grant
    update(cfg, refresh_token=t["refresh_token"], access_token=t["access_token"],
           expires_at=time.time() + int(t.get("expires_in", 3600)), connected_at=time.time(),
           error=None, pending=None)


def _token(cfg: dict, force: bool = False) -> str:
    data = load(cfg)
    if not data.get("refresh_token"):
        raise PortabilityError("Google history export is not connected (History → Sources → Connect)")
    if not force and data.get("access_token") and data.get("expires_at", 0) > time.time() + 60:
        return data["access_token"]
    cid, secret = oauth.client()
    try:
        t = oauth._token_request({"client_id": cid, "client_secret": secret, "refresh_token": data["refresh_token"],
                                  "grant_type": "refresh_token"})
    except oauth.OAuthError as e:
        if "invalid_grant" in str(e) or "expired" in str(e).lower() or "revoked" in str(e).lower():
            msg = "Google access for the history export ended (it lasts 30 or 180 days); reconnect it"
            update(cfg, error=msg, access_token=None, pending=None)
            raise PortabilityError(msg) from e
        raise PortabilityError(str(e)) from e
    update(cfg, access_token=t["access_token"], expires_at=time.time() + int(t.get("expires_in", 3600)), error=None)
    return t["access_token"]


def verify(cfg: dict) -> str:
    """Ask Google whether the grant still works (a token refresh, no quota). '' = fine or not connected,
    otherwise the error, which is also stored so the History page shows Reconnect. Network trouble counts as fine."""
    if not load(cfg).get("refresh_token"):
        return ""
    try:
        _token(cfg, force=True)
    except PortabilityError:
        return load(cfg).get("error", "")
    return ""


def ends_at(cfg: dict) -> float | None:
    """When the grant runs out, assuming the 180 days the help recommends: Google does not tell the app which length
    was picked. With 30 days the sign-in check notices the end on the day it happens."""
    c = load(cfg).get("connected_at")
    return c + ACCESS_DAYS * 86400 if c else None


def reset_if_active(cfg: dict):
    """Before asking for the export scope again: end a grant that still works, because Google refuses to grant a
    Data Portability scope that is already granted ("Incremental auth is not allowed"). An ended grant needs nothing."""
    d = load(cfg)
    if d.get("refresh_token") and not d.get("error"):
        try:
            _call(cfg, "POST", "authorization:reset")
        except (PortabilityError, oauth.OAuthError):
            pass


def disconnect(cfg: dict):
    """End the grant at Google (best effort) and forget the sign-in; the import position is kept for a reconnect.
    Uses the API's own reset, which drops only the Data Portability scopes: revoking the token at the OAuth revoke
    endpoint would end the whole app grant, the subscription sync's youtube.readonly included."""
    data = load(cfg)
    if data.get("refresh_token"):
        try:
            _call(cfg, "POST", "authorization:reset")  # empty body, as the API requires
        except (PortabilityError, oauth.OAuthError):
            pass
    keep = {k: data[k] for k in ("last_end", "last_import") if k in data}
    if keep:
        save(cfg, keep)
    else:
        path(cfg).unlink(missing_ok=True)


def status(cfg: dict) -> dict:
    d = load(cfg)
    p = d.get("pending") or {}
    end = ends_at(cfg) if d.get("refresh_token") else None
    return {"configured": oauth.configured(), "connected": bool(d.get("refresh_token")), "error": d.get("error", ""),
            "ends_at": datetime.fromtimestamp(end, timezone.utc).isoformat(timespec="seconds") if end else "",
            "ends_soon": bool(end and end - time.time() < WARN_DAYS * 86400),
            "last_end": d.get("last_end", ""), "last_import": d.get("last_import") or {},
            "pending_since": p.get("started", ""), "every_hours": EXPORT_HOURS}


# ── API calls ──

def _call(cfg: dict, method: str, endpoint: str, **kw) -> dict:
    try:
        r = httpx.request(method, f"{API}/{endpoint}", headers={"Authorization": f"Bearer {_token(cfg)}"},
                          timeout=60, **kw)
    except httpx.HTTPError as e:
        raise PortabilityError(f"Google Data Portability API unreachable: {e}") from e
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if r.status_code != 200:
        err = (body.get("error") or {}) if isinstance(body, dict) else {}
        msg = err.get("message") or r.text[:200] or str(r.status_code)
        if r.status_code == 403 and "has not been used" in msg:
            msg = "Enable the Data Portability API in your Google Cloud project (see README)"
        raise PortabilityError(f"Google export: {msg}")
    return body


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def initiate(cfg: dict) -> dict:
    """Start an export from shortly before the last imported window's end (whole history the first time) to now."""
    d = load(cfg)
    end = datetime.now(timezone.utc)
    body = {"resources": [RESOURCE], "endTime": _iso(end)}
    if d.get("last_end"):
        body["startTime"] = _iso(datetime.fromisoformat(d["last_end"]) - OVERLAP)
    job = _call(cfg, "POST", "portabilityArchive:initiate", json=body)["archiveJobId"]
    pending = {"job": job, "start": body.get("startTime", ""), "end": end.isoformat(timespec="seconds"),
               "started": datetime.now(timezone.utc).isoformat(timespec="seconds"), "checked": time.time()}
    update(cfg, pending=pending)
    return pending


def check(cfg: dict) -> dict:
    """The pending export's state: {state: IN_PROGRESS|COMPLETE|FAILED|CANCELLED, urls: [...]}."""
    p = load(cfg).get("pending")
    if not p:
        raise PortabilityError("No export is running")
    update(cfg, pending={**p, "checked": time.time()})  # before the call, so a failing check also waits
    s = _call(cfg, "GET", f"archiveJobs/{p['job']}/portabilityArchiveState")
    return {"state": s.get("state", ""), "urls": s.get("urls") or []}


def overdue(cfg: dict) -> bool:
    """The pending export has run longer than GIVE_UP_HOURS."""
    p = load(cfg).get("pending") or {}
    return bool(p) and datetime.fromisoformat(p["started"]) < datetime.now(timezone.utc) - timedelta(hours=GIVE_UP_HOURS)


def download(urls: list[str]) -> list[bytes]:
    """The archive's zips (signed URLs, no sign-in needed)."""
    out = []
    try:
        for u in urls:
            r = httpx.get(u, timeout=600, follow_redirects=True)
            r.raise_for_status()
            out.append(r.content)
    except httpx.HTTPError as e:
        raise PortabilityError(f"Downloading the Google export failed: {e}") from e
    return out


def due(cfg: dict) -> str:
    """What the scheduler should do now: '' | 'start' | 'check'."""
    d = load(cfg)
    if not d.get("refresh_token") or d.get("error"):
        return ""
    p = d.get("pending")
    if p:
        return "check" if time.time() - p.get("checked", 0) >= CHECK_MINUTES * 60 else ""
    if time.time() - d.get("attempted", 0) < RETRY_MINUTES * 60:  # a failed start is retried later, not every minute
        return ""
    last = d.get("last_end")
    if not last or datetime.fromisoformat(last) < datetime.now(timezone.utc) - timedelta(hours=EXPORT_HOURS):
        return "start"
    return ""
