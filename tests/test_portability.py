"""Daily Google export (Data Portability API): MyActivity.json import and the start → check → import cycle."""
import io
import json
import time
import zipfile

import pytest

from yttriage import core, db
from yttriage.youtube import portability as pt

CH = "UC" + "a" * 22


def _entry(title, vid=None, controls=("YouTube watch history",), when="2026-12-09T10:00:00.000Z"):
    e = {"header": "YouTube", "title": title, "time": when, "products": ["YouTube"]}
    if vid:
        e["titleUrl"] = f"https://www.youtube.com/watch?v={vid}"
        e["subtitles"] = [{"name": "Chan", "url": f"https://www.youtube.com/channel/{CH}"}]
    if controls:
        e["activityControls"] = list(controls)
    return e


def _zip(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, json.dumps(data))
    return buf.getvalue()


ACTIVITY = [
    _entry("Watched A video", "aaaaaaaaaaa"),
    _entry("Searched for boats", controls=("YouTube search history",)),
    _entry("Dismissed A suggestion", "bbbbbbbbbbb"),
    _entry("Subscribed to Chan", controls=()),
    _entry("Noskatījās Latvian title", "ccccccccccc", when="2026-12-09T11:00:00.000Z"),  # other UI language
]
EXPORT_ZIP = _zip({"Portability/My Activity/YouTube/MyActivity.json": ACTIVITY})
INDEX_ZIP = _zip({"Portability/archive_browser.json": {"serviceStatus": []}})


def test_myactivity_keeps_only_watches():
    rows = core._parse_takeout(EXPORT_ZIP)
    assert [r["video_id"] for r in rows] == ["aaaaaaaaaaa", "ccccccccccc"]
    assert rows[0]["title"] == "A video" and rows[0]["channel_id"] == CH
    assert rows[0]["watched_at"] == "2026-12-09T10:00:00+00:00"


@pytest.fixture
def env(tmp_path, monkeypatch):
    cfg = {"general": {"db_path": str(tmp_path / "t.db"), "port": 8792}, "youtube": {}}
    calls = []
    states = iter([{"state": "IN_PROGRESS"}, {"state": "COMPLETE", "urls": ["u0", "u1"]}])

    def fake_call(cfg_, method, endpoint, **kw):
        calls.append((method, endpoint, kw.get("json")))
        if endpoint == "portabilityArchive:initiate":
            return {"archiveJobId": f"job{len(calls)}"}
        return next(states)

    monkeypatch.setattr(pt, "_call", fake_call)
    monkeypatch.setattr(pt, "download", lambda urls: [INDEX_ZIP, EXPORT_ZIP])
    pt.save(cfg, {"refresh_token": "r"})
    c = db.connect(tmp_path / "t.db")
    yield cfg, c, calls
    c.close()


def test_export_cycle_starts_waits_imports_then_continues_from_last_end(env):
    cfg, c, calls = env
    assert pt.due(cfg) == "start"
    r = core.export_history(c, cfg, lambda m: None)
    assert r == {"export_started": True, "full": True}
    assert "startTime" not in calls[0][2]  # first export: whole history
    assert pt.due(cfg) == ""  # just checked
    assert core.export_history(c, cfg, lambda m: None)["export_waiting"] == 0
    r = core.export_history(c, cfg, lambda m: None)
    assert (r["history"], r["new"]) == (2, 2)
    assert c.execute("SELECT count(*) FROM watch_history WHERE origin='takeout'").fetchone()[0] == 2
    st = pt.load(cfg)
    assert "pending" not in st and st["last_end"] and st["last_import"]["new"] == 2
    st.pop("attempted")
    pt.save(cfg, st)
    core.export_history(c, cfg, lambda m: None)  # next export starts an hour before the last window ended
    start = calls[-1][2]["startTime"]
    assert start < st["last_end"].replace("+00:00", "Z")


def test_due(env):
    cfg, _, _ = env
    pt.save(cfg, {})
    assert pt.due(cfg) == ""  # not connected
    pt.save(cfg, {"refresh_token": "r", "attempted": time.time()})
    assert pt.due(cfg) == ""  # a failed start waits an hour
    pt.save(cfg, {"refresh_token": "r", "error": "expired"})
    assert pt.due(cfg) == ""
    pending = {"job": "j", "start": "", "end": "2026-12-10T00:00:00+00:00", "started": "2020-01-01T00:00:00+00:00"}
    pt.save(cfg, {"refresh_token": "r", "pending": {**pending, "checked": time.time() - 600}})
    assert pt.due(cfg) == "check"
    assert pt.overdue(cfg)


def test_disconnect_keeps_import_position(env, monkeypatch):
    cfg, _, _ = env
    cfg_, _, calls = env
    pt.save(cfg, {"refresh_token": "r", "last_end": "2026-12-10T00:00:00+00:00"})
    pt.disconnect(cfg)
    assert pt.load(cfg) == {"last_end": "2026-12-10T00:00:00+00:00"}
    assert calls[-1][:2] == ("POST", "authorization:reset")  # not the OAuth revoke: that ends the subscription grant too
    assert pt.status(cfg)["connected"] is False


def test_signin_routes_by_kind(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from yttriage import web
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "cid")
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET", "sec")
    cfg = {"general": {"db_path": str(tmp_path / "t.db"), "port": 8792}, "youtube": {}}
    monkeypatch.setattr(web, "load_config", lambda: cfg)
    finished = []
    monkeypatch.setattr(pt, "finish", lambda cfg_, code, verifier: finished.append(code))
    monkeypatch.setattr(web.runner, "start", lambda *a: True)
    tc = TestClient(web.app)
    r = tc.get("/oauth/start?for=history", follow_redirects=False)
    assert "dataportability.myactivity.youtube" in r.headers["location"]
    state = r.headers["location"].split("state=")[1].split("&")[0]
    r = tc.get(f"/oauth/callback?state={state}&code=abc", follow_redirects=False)
    assert r.headers["location"] == "/history?google_connected=1" and finished == ["abc"]
    r = tc.get("/oauth/callback?state=unknown&code=abc", follow_redirects=False)
    assert r.headers["location"].startswith("/channels?google_error=")


def test_reconnect_resets_only_a_working_grant(env):
    cfg, _, calls = env
    pt.reset_if_active(cfg)  # working grant: reset first (Google refuses to grant a still-granted export scope)
    assert calls[-1][:2] == ("POST", "authorization:reset")
    n = len(calls)
    pt.update(cfg, error="expired")
    pt.reset_if_active(cfg)  # ended grant: nothing to reset
    assert len(calls) == n


def test_ends_at_warns_a_week_ahead(env):
    cfg, _, _ = env
    pt.update(cfg, connected_at=time.time() - 170 * 86400)
    assert pt.status(cfg)["ends_soon"] is False
    pt.update(cfg, connected_at=time.time() - 175 * 86400)
    st = pt.status(cfg)
    assert st["ends_soon"] is True and st["ends_at"]


def test_check_google_marks_dead_signins_and_alerts_once(env, monkeypatch):
    from yttriage import runner
    from yttriage.youtube import oauth
    cfg, _, _ = env
    monkeypatch.setattr(oauth, "verify", lambda cfg_: "Google sign-in expired or was revoked")
    monkeypatch.setattr(pt, "verify", lambda cfg_: "")
    started = []
    monkeypatch.setattr(runner, "start", lambda key, label, fn, *a: started.append(fn(None, cfg, None)))
    monkeypatch.setattr(runner, "_google", {"checked": 0.0, "alerted": set()})
    runner.check_google(cfg)
    assert "YouTube account" in started[0]["google_warn"]
    assert runner._summary(started[0])[1]  # shown as a warning in the activity panel
    runner.check_google(cfg)  # same problem: not shown again
    assert len(started) == 1


def test_verify_stores_the_error_on_a_dead_grant(env, monkeypatch):
    from yttriage.youtube import oauth
    cfg, _, _ = env
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "cid")
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET", "sec")

    def dead(data):
        raise oauth.OAuthError("Google sign-in failed: invalid_grant")
    monkeypatch.setattr(oauth, "_token_request", dead)
    pt.update(cfg, access_token="still-cached", expires_at=time.time() + 3000)  # cache must not hide it
    assert "reconnect" in pt.verify(cfg)
    assert pt.status(cfg)["error"]
