"""Optional Google sign-in (OAuth 2.0, read-only YouTube scope) used only to sync the subscription list.

The token lives in data/google_oauth.json (owner-only file permissions). Only core.py uses it; it is never passed to
the LLM, tools.py or the MCP server. Scope is youtube.readonly: it cannot change anything on the account."""
import base64
import hashlib
import json
import os
import secrets
import time
from pathlib import Path
from urllib.parse import urlencode

import httpx

from ..config import resolve

SCOPE = "https://www.googleapis.com/auth/youtube.readonly"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"


class OAuthError(RuntimeError):
    pass


def client() -> tuple[str, str]:
    return os.environ.get("GOOGLE_OAUTH_CLIENT_ID", "").strip(), os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()


def configured() -> bool:
    return all(client())


def redirect_uri(cfg: dict) -> str:
    return cfg["youtube"].get("oauth_redirect") or f"http://127.0.0.1:{cfg['general']['port']}/oauth/callback"


def token_path(cfg: dict) -> Path:
    return resolve(cfg["general"]["db_path"]).parent / "google_oauth.json"


def load(cfg: dict) -> dict | None:
    p = token_path(cfg)
    try:
        return json.loads(p.read_text()) if p.exists() else None
    except (OSError, ValueError):
        return None


def _save(cfg: dict, data: dict):
    p = token_path(cfg)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(p.with_suffix(".tmp"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.replace(p.with_suffix(".tmp"), p)
    os.chmod(p, 0o600)


def start(cfg: dict) -> tuple[str, str, str]:
    """(authorization URL, state, PKCE verifier). The caller keeps state -> verifier until the callback."""
    cid, _ = client()
    if not cid:
        raise OAuthError("GOOGLE_OAUTH_CLIENT_ID / GOOGLE_OAUTH_CLIENT_SECRET are not set in .env (see README)")
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    params = {"client_id": cid, "redirect_uri": redirect_uri(cfg), "response_type": "code", "scope": SCOPE,
              "access_type": "offline", "prompt": "consent", "state": state,
              "code_challenge": challenge, "code_challenge_method": "S256"}
    return f"{AUTH_URL}?{urlencode(params)}", state, verifier


def _token_request(data: dict) -> dict:
    try:
        r = httpx.post(TOKEN_URL, data=data, timeout=30)
    except httpx.HTTPError as e:
        raise OAuthError(f"Google sign-in unreachable: {e}") from e
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if r.status_code != 200:
        raise OAuthError(f"Google sign-in failed: {body.get('error_description') or body.get('error') or r.status_code}")
    return body


def finish(cfg: dict, code: str, verifier: str) -> dict:
    cid, secret = client()
    t = _token_request({"code": code, "client_id": cid, "client_secret": secret, "redirect_uri": redirect_uri(cfg),
                        "grant_type": "authorization_code", "code_verifier": verifier})
    if SCOPE not in t.get("scope", ""):
        raise OAuthError("YouTube read-only access was not granted (tick the YouTube checkbox on Google's screen)")
    if not t.get("refresh_token"):
        raise OAuthError("Google returned no refresh token; disconnect the app at myaccount.google.com and retry")
    data = {"refresh_token": t["refresh_token"], "access_token": t["access_token"],
            "expires_at": time.time() + int(t.get("expires_in", 3600)), "scope": t.get("scope", ""),
            "connected_at": time.time()}
    _save(cfg, data)
    return data


def access_token(cfg: dict, force: bool = False) -> str:
    """A valid access token, refreshed when needed (always with force: the sign-in check, which must reach Google).
    Raises OAuthError when not connected or the grant is gone."""
    data = load(cfg)
    if not data:
        raise OAuthError("YouTube account is not connected (Channels → Connect)")
    if not force and data.get("access_token") and data.get("expires_at", 0) > time.time() + 60:
        return data["access_token"]
    cid, secret = client()
    try:
        t = _token_request({"client_id": cid, "client_secret": secret, "refresh_token": data["refresh_token"],
                            "grant_type": "refresh_token"})
    except OAuthError as e:
        if "invalid_grant" in str(e) or "expired" in str(e).lower() or "revoked" in str(e).lower():
            data["error"] = "Google sign-in expired or was revoked; reconnect on the Channels page"
            _save(cfg, data)
            raise OAuthError(data["error"]) from e
        raise
    data.update(access_token=t["access_token"], expires_at=time.time() + int(t.get("expires_in", 3600)))
    data.pop("error", None)
    _save(cfg, data)
    return data["access_token"]


def verify(cfg: dict) -> str:
    """Ask Google whether the sign-in still works (a token refresh, no quota). '' = fine or not connected,
    otherwise the error, also stored so the Channels page shows Reconnect. Network trouble counts as fine."""
    if not load(cfg):
        return ""
    try:
        access_token(cfg, force=True)
    except OAuthError:
        return (load(cfg) or {}).get("error", "")
    return ""


def set_info(cfg: dict, **info):
    data = load(cfg)
    if data:
        data.update(info)
        _save(cfg, data)


def disconnect(cfg: dict):
    """Revoke at Google (best effort) and delete the local token."""
    data = load(cfg)
    if data:
        try:
            httpx.post(REVOKE_URL, data={"token": data.get("refresh_token", "")}, timeout=15)
        except httpx.HTTPError:
            pass
    token_path(cfg).unlink(missing_ok=True)


def status(cfg: dict) -> dict:
    data = load(cfg) or {}
    return {"configured": configured(), "connected": bool(data.get("refresh_token")),
            "channel_title": data.get("channel_title", ""), "error": data.get("error", ""),
            "redirect_uri": redirect_uri(cfg)}
