"""Playlist writes through youtube.com's own internal API (InnerTube), signed in with the cookies.txt file.

Not an official API: YouTube can change it without notice. The official Data API cannot change Watch Later and
allows only ~200 playlist inserts a day, which is why this exists. Writes come only from core.apply_changes, for
changes the user approved in the UI; the playlist browser reads the playlist list. Cookies stay in this module:
never passed to the LLM, tools.py or MCP.

Callers update the local DB from the write responses instead of re-scanning Watch Later (a full listing takes about
a minute)."""
import hashlib
import json
import logging
import re
import time
from pathlib import Path

import httpx

log = logging.getLogger(__name__)

ORIGIN = "https://www.youtube.com"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0.0.0 Safari/537.36")
FALLBACK_VERSION = "2.20261201.00.00"
PAUSE_S = 1.0          # between write requests, to stay well clear of rate limits
CHUNK = 25             # videos per edit_playlist request


class InnertubeError(RuntimeError):
    pass


class SignedOut(InnertubeError):
    pass


def _load_cookies(path: Path) -> dict[str, str]:
    jar = {}
    for line in path.read_text(errors="replace").splitlines():
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_"):]
        if not line.strip() or line.startswith("#"):
            continue
        p = line.split("\t")
        if len(p) >= 7 and p[0].endswith("youtube.com"):
            jar[p[5]] = p[6].strip()
    return jar


def _text(t) -> str:
    if isinstance(t, str):
        return t
    if isinstance(t, dict):
        return t.get("content") or t.get("simpleText") or "".join(r.get("text", "") for r in t.get("runs", []))
    return ""


PRIVACY = ("Private", "Public", "Unlisted")  # first metadata line of your own playlists (requests use hl=en)


def parse_playlists(data) -> dict[str, str]:
    """{title: id} of the account's OWN playlists from a playlist-list browse response. Saved playlists of other
    channels show the owner's name instead of a privacy label and can't be added to; special lists (Watch Later,
    Liked, Saved Shorts, legacy Favorites) don't have PL ids. Older gridPlaylistRenderer / playlistRenderer cards
    carry no privacy label, so they are kept when their id is a PL id."""
    out: dict[str, str] = {}

    def own_lockup(lv) -> bool:
        md = lv.get("metadata", {}).get("lockupMetadataViewModel", {})
        rows = md.get("metadata", {}).get("contentMetadataViewModel", {}).get("metadataRows", [])
        first = [_text(p.get("text")) for p in (rows[0].get("metadataParts", []) if rows else [])]
        return bool(first) and first[0] in PRIVACY

    def walk(o):
        if isinstance(o, dict):
            if (lv := o.get("lockupViewModel")) and str(lv.get("contentId", "")).startswith("PL") and own_lockup(lv):
                title = _text(lv.get("metadata", {}).get("lockupMetadataViewModel", {}).get("title"))
                if title:
                    out.setdefault(title, lv["contentId"])
            for key in ("gridPlaylistRenderer", "playlistRenderer"):
                if (pr := o.get(key)) and str(pr.get("playlistId", "")).startswith("PL"):
                    title = _text(pr.get("title"))
                    if title:
                        out.setdefault(title, pr["playlistId"])
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(data)
    return out


SPECIAL = {"WL": "watch_later", "LL": "liked"}   # special lists the playlist browser offers for import
_COUNT_RE = re.compile(r"([\d,.]+)\s+videos?", re.I)


def parse_library(data) -> list[dict]:
    """Every playlist card of a playlist-list browse response, for the playlist browser:
    {id, title, thumb, count, kind: watch_later|liked|own|saved, privacy (own lists), owner (saved lists)}.
    Saved Shorts (YS) is left out: it has no regular playlist page to import from."""
    out: dict[str, dict] = {}

    def card(lv: dict):
        pid = str(lv.get("contentId", ""))
        if pid in out or not (pid in SPECIAL or pid.startswith(("PL", "FL"))):
            return
        md = lv.get("metadata", {}).get("lockupMetadataViewModel", {})
        title = _text(md.get("title"))
        if not title:
            return
        rows = md.get("metadata", {}).get("contentMetadataViewModel", {}).get("metadataRows", [])
        first = [_text(p.get("text")) for p in (rows[0].get("metadataParts", []) if rows else [])]
        label = first[0] if first else ""
        thumb, count = "", None
        prim = (lv.get("contentImage", {}).get("collectionThumbnailViewModel", {})
                .get("primaryThumbnail", {}).get("thumbnailViewModel", {}))
        if srcs := prim.get("image", {}).get("sources"):
            thumb = srcs[0].get("url", "")
        for ov in prim.get("overlays", []):
            for b in ov.get("thumbnailOverlayBadgeViewModel", {}).get("thumbnailBadges", []):
                txt = _text(b.get("thumbnailBadgeViewModel", {}).get("text"))
                if m := _COUNT_RE.search(txt):
                    count = int(re.sub(r"[,.]", "", m.group(1)))
                elif txt.lower().startswith("no video"):
                    count = 0
        own = label in PRIVACY
        out[pid] = {"id": pid, "title": title, "thumb": thumb, "count": count,
                    "kind": SPECIAL.get(pid) or ("own" if own else "saved"),
                    "privacy": label if own else "", "owner": "" if own else label}

    def walk(o):
        if isinstance(o, dict):
            if (lv := o.get("lockupViewModel")) and isinstance(lv, dict):
                card(lv)
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(data)
    return list(out.values())


class Client:
    def __init__(self, cookies: Path | None, pause_s: float = PAUSE_S):
        if not cookies or not Path(cookies).exists():
            raise SignedOut("No cookies file: export cookies.txt from a browser signed in to YouTube (see README)")
        self.jar = _load_cookies(Path(cookies))
        if not (self.jar.get("SAPISID") or self.jar.get("__Secure-3PAPISID")):
            raise SignedOut("cookies.txt has no YouTube sign-in cookies (SAPISID); export it again while signed in")
        self.pause_s = pause_s
        self._last = 0.0
        self.http = httpx.Client(base_url=ORIGIN, cookies=self.jar, timeout=30, headers={
            "User-Agent": UA, "Origin": ORIGIN, "X-Origin": ORIGIN,
            "Content-Type": "application/json"})
        self._session()

    def close(self):
        self.http.close()

    def _session(self):
        """Read the page config (ytcfg) the browser would get. It names the channel the cookies have selected:
        on a secondary (brand) channel every request must carry its ids, or YouTube silently acts on the account's
        default channel instead (writes "succeed" on the wrong Watch Later)."""
        html = self.http.get("/").text
        cfg: dict = {}
        for m in re.finditer(r"ytcfg\.set\s*\(\s*(\{.+?\})\s*\)\s*;", html):
            try:
                cfg.update(json.loads(m.group(1)))
            except ValueError:
                continue
        if cfg.get("LOGGED_IN") is False or '"LOGGED_IN":false' in html:
            raise SignedOut("YouTube says the cookies are signed out: export cookies.txt again from your browser")
        if not cfg.get("LOGGED_IN"):
            raise InnertubeError("Could not read YouTube's page config; the page layout may have changed")
        delegated, _, user = (cfg.get("DATASYNC_ID") or "").partition("||")
        if not user:  # primary channel: "USER_SESSION_ID||"
            delegated, user = "", delegated
        self.delegated = cfg.get("DELEGATED_SESSION_ID") or delegated
        self.user_session = cfg.get("USER_SESSION_ID") or user
        version = cfg.get("INNERTUBE_CLIENT_VERSION") or FALLBACK_VERSION
        self.context = cfg.get("INNERTUBE_CONTEXT") or {"client": {"clientName": "WEB", "clientVersion": version}}
        self.context.setdefault("client", {})["hl"] = "en"
        h = {"X-YouTube-Client-Name": str(cfg.get("INNERTUBE_CONTEXT_CLIENT_NAME", 1)),
             "X-YouTube-Client-Version": version, "X-Youtube-Bootstrap-Logged-In": "true",
             "X-Goog-AuthUser": str(cfg.get("SESSION_INDEX", 0))}
        if visitor := cfg.get("VISITOR_DATA") or self.context.get("client", {}).get("visitorData"):
            h["X-Goog-Visitor-Id"] = visitor
        if self.delegated:
            h["X-Goog-PageId"] = self.delegated
        self.http.headers.update(h)

    def _auth(self) -> str:
        ts = str(int(time.time()))
        pre, suffix = (f"{self.user_session} ", "_u") if self.user_session else ("", "")
        parts = []
        for name, key in (("SAPISIDHASH", "SAPISID"), ("SAPISID1PHASH", "__Secure-1PAPISID"),
                          ("SAPISID3PHASH", "__Secure-3PAPISID")):
            if sid := self.jar.get(key) or (self.jar.get("__Secure-3PAPISID") if key == "SAPISID" else None):
                digest = hashlib.sha1(f"{pre}{ts} {sid} {ORIGIN}".encode()).hexdigest()
                parts.append(f"{name} {ts}_{digest}{suffix}")
        return " ".join(parts)

    def call(self, endpoint: str, body: dict, write: bool = False) -> dict:
        if write:
            wait = self._last + self.pause_s - time.time()
            if wait > 0:
                time.sleep(wait)
            self._last = time.time()
        try:
            r = self.http.post(f"/youtubei/v1/{endpoint}?prettyPrint=false", headers={"Authorization": self._auth()},
                               content=json.dumps({"context": self.context, **body}))
        except httpx.HTTPError as e:
            raise InnertubeError(f"YouTube unreachable: {e}") from e
        data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if r.status_code in (401, 403):
            raise SignedOut(f"YouTube refused the sign-in ({r.status_code}): export cookies.txt again")
        if r.status_code >= 400:
            msg = (data.get("error") or {}).get("message") or r.text[:200]
            raise InnertubeError(f"YouTube error {r.status_code} on {endpoint}: {msg}")
        return data

    # ── reads ──

    def _playlist_pages(self):
        """The account's playlist-list browse response, then its "load more" pages (if it has that many)."""
        data = self.call("browse", {"browseId": "FEplaylist_aggregation"})
        yield data
        for _ in range(20):
            tok = re.findall(r'"continuationCommand":\{"token":"([^"]+)"', json.dumps(data))
            if not tok:
                break
            data = self.call("browse", {"continuation": tok[-1]})
            yield data

    def my_playlists(self) -> dict[str, str]:
        """{title: playlist id} of the account's own playlists (Watch Later and Liked excluded)."""
        out: dict[str, str] = {}
        for data in self._playlist_pages():
            out = {**parse_playlists(data), **out}
        return out

    def library_playlists(self) -> list[dict]:
        """Every playlist in the account's library (own, saved from other channels, Watch Later, Liked):
        see parse_library."""
        seen: dict[str, dict] = {}
        for data in self._playlist_pages():
            for p in parse_library(data):
                seen.setdefault(p["id"], p)
        return list(seen.values())

    # ── writes ──

    def create_playlist(self, title: str, video_ids: list[str] | None = None, privacy: str = "PRIVATE") -> str:
        data = self.call("playlist/create", {"title": title, "privacyStatus": privacy,
                                             "videoIds": list(video_ids or [])}, write=True)
        pid = data.get("playlistId")
        if not pid:
            raise InnertubeError(f"YouTube did not create playlist {title!r}")
        return pid

    def delete_playlist(self, playlist_id: str):
        self.call("playlist/delete", {"playlistId": playlist_id}, write=True)

    def _edit(self, playlist_id: str, actions: list[dict]) -> bool:
        data = self.call("browse/edit_playlist", {"playlistId": playlist_id, "actions": actions}, write=True)
        return data.get("status") == "STATUS_SUCCEEDED"

    def add(self, playlist_id: str, video_ids: list[str]) -> bool:
        return self._edit(playlist_id, [{"action": "ACTION_ADD_VIDEO", "addedVideoId": v} for v in video_ids])

    def remove(self, playlist_id: str, video_ids: list[str]) -> bool:
        return self._edit(playlist_id, [{"action": "ACTION_REMOVE_VIDEO_BY_VIDEO_ID", "removedVideoId": v}
                                        for v in video_ids])
