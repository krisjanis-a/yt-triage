"""Watch Later curator and the YouTube write path, against a temporary DB and a fake YouTube client (no network)."""
import os

import pytest

from yttriage import core, curate, db
from yttriage.config import cookies_path
from yttriage.youtube import innertube

CFG = {"youtube": {"cookies_file": "unused"}}


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "t.db")
    c.execute("INSERT INTO playlists(id, title, url, item_count) VALUES('WL', 'Watch Later', 'x', 0)")
    c.execute("INSERT INTO playlists(id, title, url, item_count) VALUES('PLdraw', 'drawing', 'x', 0)")
    videos = [("a1", "Minecraft redstone TV", "skip", 1800), ("a2", "Gaming news recap", "summary", 600),
              ("a3", "Piano chords explained", "watch", 900), ("a4", "Woodworking bench", "watch", 2400),
              ("g1", "[Deleted video]", None, None), ("g2", "[Private video]", None, None)]
    for i, (vid, title, verdict, dur) in enumerate(videos):
        db.upsert_video(c, vid, source="WL", position=i, title=title, duration_s=dur, channel_title="Chan",
                        description="watch on minecraft.net" if vid == "a4" else "")
        if verdict:
            db.set_triage(c, vid, verdict, 50, "", ["music"] if vid == "a3" else [], "test")
    db.upsert_video(c, "x9", source="sub", title="Not in Watch Later")
    c.execute("UPDATE playlists SET item_count=6 WHERE id='WL'")
    c.commit()
    yield c
    c.close()


class FakeYouTube:
    def __init__(self, fail_add=(), fail_remove=(), sign_out_after=None, playlists=None):
        self.calls, self.n = [], 0
        self.fail_add, self.fail_remove = set(fail_add), set(fail_remove)
        self.sign_out_after, self.playlists = sign_out_after, playlists or {}

    def _tick(self):
        self.n += 1
        if self.sign_out_after is not None and self.n > self.sign_out_after:
            raise innertube.SignedOut("signed out")

    def my_playlists(self):
        return self.playlists

    def create_playlist(self, title):
        self._tick()
        self.calls.append(("create", title))
        return "PLnew"

    def add(self, pid, ids):
        self._tick()
        self.calls.append(("add", pid, tuple(ids)))
        return not set(ids) & self.fail_add

    def remove(self, pid, ids):
        self._tick()
        self.calls.append(("remove", pid, tuple(ids)))
        return not set(ids) & self.fail_remove


def f(**kw):
    return curate.clean_filters(kw)


def in_source(conn, vid, source):
    return conn.execute("SELECT 1 FROM video_sources WHERE video_id=? AND source=?", (vid, source)).fetchone() is not None


def status(conn, vid):
    return conn.execute("SELECT status, step FROM pending_changes WHERE video_id=? ORDER BY id DESC", (vid,)).fetchone()


# ── filters ──

def test_filters(conn):
    ids = lambda rows: [r["id"] for r in rows[0]]  # noqa: E731
    assert ids(curate.filter_wl(conn, CFG, f(unavailable=1))) == ["g1", "g2"]
    assert ids(curate.filter_wl(conn, CFG, f(kw="minecraft, piano"))) == ["a1", "a3"]
    assert ids(curate.filter_wl(conn, CFG, f(kw="minecraft", kw_desc=1))) == ["a1", "a4"]
    assert ids(curate.filter_wl(conn, CFG, f(verdict="watch", longer="20"))) == ["a4"]
    assert ids(curate.filter_wl(conn, CFG, f(topic="music"))) == ["a3"]
    assert not curate.active(f())


def test_duplicates_channel_and_overview(conn):
    db.upsert_video(conn, "d2", source="WL", position=9, title="piano CHORDS explained", channel_title="Other",
                    channel_id="UCother")
    conn.execute("UPDATE videos SET channel_id='UCchan' WHERE id LIKE 'a%'")
    conn.commit()
    rows, _ = curate.filter_wl(conn, CFG, f(dups=1))
    assert [r["id"] for r in rows] == ["a3", "d2"] and rows[0]["why"] == ["same title saved 2×"]
    assert [r["id"] for r in curate.filter_wl(conn, CFG, f(cid="UCother"))[0]] == ["d2"]
    ov = curate.overview(conn)
    assert ov["dups"] == 2 and ov["verdicts"]["watch"]["n"] == 2 and ov["verdicts"]["untriaged"]["n"] == 1
    assert ov["channels"][0] == {"channel_id": "UCchan", "title": "Chan", "n": 4, "hours": pytest.approx(5700 / 3600)}


def test_duplicates_need_same_channel_or_length_and_can_be_dismissed(conn):
    add = lambda vid, ch, dur: db.upsert_video(conn, vid, source="WL", position=20, title="Same title",  # noqa: E731
                                               channel_id=ch, channel_title=ch, duration_s=dur)
    add("s1", "UCa", 992)   # 16:32
    add("s2", "UCb", 715)   # 11:55, other channel: a different video
    conn.commit()
    assert curate.dup_groups(conn) == {}
    add("s3", "UCc", 1000)  # mirror of s1: within 10% of its length
    conn.commit()
    assert curate.dup_groups(conn) == {"s1": ["s1", "s3"], "s3": ["s1", "s3"]}
    assert [r["id"] for r in curate.filter_wl(conn, CFG, f(dups=1))[0]] == ["s1", "s3"]
    assert curate.mark_not_duplicates(conn, ["s3", "s1"]) == 1
    assert curate.dup_groups(conn) == {} and curate.overview(conn)["dups"] == 0


# ── proposals ──

def test_propose_validates_and_skips(conn):
    assert curate.propose(conn, ["a1", "x9", "nope"], "remove")["proposed"] == 1
    out = curate.propose(conn, ["a1"], "move", "yt-purgatory")
    assert out["proposed"] == 0 and out["skipped"][0]["why"] == "already has a pending change"
    with pytest.raises(ValueError):
        curate.propose(conn, ["a2"], "copy", "")
    with pytest.raises(ValueError):
        curate.propose(conn, ["a2"], "delete")
    assert curate.discard(conn) == 1


# ── applying ──

def test_apply_remove_move_copy(conn):
    curate.propose(conn, ["g1", "g2"], "remove")
    curate.propose(conn, ["a1", "a2"], "move", "yt-purgatory")
    curate.propose(conn, ["a3"], "copy", "drawing")
    curate.approve(conn)
    yt = FakeYouTube()
    out = core.apply_changes(conn, CFG, client=yt)
    assert out == {"applied": 5, "failed": 0, "created": ["yt-purgatory"], "remaining": 0}
    # moves add before they remove; the existing local playlist is used without creating one
    assert yt.calls.index(("add", "PLnew", ("a1", "a2"))) < yt.calls.index(("remove", "WL", ("g1", "g2", "a1", "a2")))
    assert ("add", "PLdraw", ("a3",)) in yt.calls
    assert not in_source(conn, "a1", "WL") and in_source(conn, "a1", "PLnew")
    assert in_source(conn, "a3", "WL") and in_source(conn, "a3", "PLdraw")
    assert db.video(conn, "g1") is None  # deleted video in no other source: purged
    assert conn.execute("SELECT item_count FROM playlists WHERE id='WL'").fetchone()[0] == 2


def test_existing_youtube_playlist_is_reused(conn):
    curate.propose(conn, ["a1"], "move", "Ideas")
    curate.approve(conn)
    yt = FakeYouTube(playlists={"ideas": "PLideas"})
    core.apply_changes(conn, CFG, client=yt)
    assert ("create", "Ideas") not in yt.calls and ("add", "PLideas", ("a1",)) in yt.calls


def test_failed_chunk_falls_back_per_video(conn):
    curate.propose(conn, ["a1", "a2"], "copy", "drawing")
    curate.approve(conn)
    out = core.apply_changes(conn, CFG, client=FakeYouTube(fail_add={"a2"}))
    assert (out["applied"], out["failed"]) == (1, 1)
    assert status(conn, "a1")["status"] == "done" and status(conn, "a2")["status"] == "failed"


def test_move_retry_never_adds_twice(conn):
    curate.propose(conn, ["a1"], "move", "drawing")
    curate.approve(conn)
    core.apply_changes(conn, CFG, client=FakeYouTube(fail_remove={"a1"}))
    assert tuple(status(conn, "a1")) == ("failed", "added")
    curate.approve(conn)
    yt = FakeYouTube()
    assert core.apply_changes(conn, CFG, client=yt)["applied"] == 1
    assert yt.calls == [("remove", "WL", ("a1",))]


def test_sign_out_keeps_the_rest_approved(conn):
    curate.propose(conn, ["a1", "a2"], "copy", "drawing")
    curate.propose(conn, ["g1"], "remove")
    curate.approve(conn)
    with pytest.raises(innertube.SignedOut):
        core.apply_changes(conn, CFG, client=FakeYouTube(sign_out_after=1))
    assert status(conn, "a1")["status"] == "done" and status(conn, "g1")["status"] == "approved"


def test_undo_move(conn):
    curate.propose(conn, ["a1"], "move", "drawing")
    curate.propose(conn, ["g1"], "remove")
    curate.approve(conn)
    core.apply_changes(conn, CFG, client=FakeYouTube())
    log = {r["video_id"]: r for r in curate.done_log(conn)}
    assert log["a1"]["can_undo"] and not log["g1"]["can_undo"]  # purged deleted video: nothing to put back
    assert curate.undo(conn, [log["a1"]["id"], log["g1"]["id"]]) == {"queued": 1, "skipped": 1}
    yt = FakeYouTube()
    assert core.apply_changes(conn, CFG, client=yt)["applied"] == 1
    assert yt.calls == [("add", "WL", ("a1",)), ("remove", "PLdraw", ("a1",))]
    assert in_source(conn, "a1", "WL") and not in_source(conn, "a1", "PLdraw")
    assert not {r["video_id"]: r for r in curate.done_log(conn)}["a1"]["can_undo"]


# ── YouTube client helpers ──

def test_parse_playlists_keeps_own_only():
    def card(pid, title, first):
        return {"lockupViewModel": {"contentId": pid, "metadata": {"lockupMetadataViewModel": {
            "title": {"content": title}, "metadata": {"contentMetadataViewModel": {"metadataRows": [
                {"metadataParts": [{"text": {"content": p}} for p in first]}]}}}}}}
    data = {"items": [card("PLa", "drawing", ["Private", "Playlist"]), card("PLb", "CS50", ["CS50", "Course"]),
                      card("YS", "Saved Shorts", ["Private", "Playlist"]), card("PLc", "talks", ["Public", "Playlist"])]}
    assert innertube.parse_playlists(data) == {"drawing": "PLa", "talks": "PLc"}


def test_auth_header_names_the_channel_session():
    c = innertube.Client.__new__(innertube.Client)
    c.jar, c.user_session = {"SAPISID": "s", "__Secure-3PAPISID": "s3"}, "12345"
    h = c._auth()
    assert h.startswith("SAPISIDHASH ") and "SAPISID3PHASH " in h and h.split()[1].endswith("_u")


def test_cookies_made_owner_only(tmp_path):
    p = tmp_path / "cookies.txt"
    p.write_text("# Netscape HTTP Cookie File\n")
    p.chmod(0o644)
    assert cookies_path({"youtube": {"cookies_file": str(p)}}) == p
    assert os.stat(p).st_mode & 0o777 == 0o600
