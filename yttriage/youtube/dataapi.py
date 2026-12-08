"""YouTube Data API v3: public data with an API key, plus the signed-in subscription list (OAuth, read-only).
Quota: videos.list = 1 unit per call of up to 50 ids, commentThreads.list = 1 unit, channels.list = 1 unit.
Default quota is 10,000 units/day."""
import re

import httpx

BASE = "https://www.googleapis.com/youtube/v3/"


class QuotaError(RuntimeError):
    pass


def _get(client: httpx.Client, key: str, endpoint: str, **params) -> dict:
    r = client.get(BASE + endpoint, params={**params, "key": key}, timeout=20)
    if r.status_code == 403:
        reason = ""
        try:
            reason = r.json()["error"]["errors"][0]["reason"]
        except (ValueError, KeyError, IndexError):
            pass
        if reason in ("quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded"):
            raise QuotaError(reason)
        if reason == "commentsDisabled":
            return {"items": [], "_comments_disabled": True}
    r.raise_for_status()
    return r.json()


def parse_duration(iso: str) -> int | None:
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    if not m:
        return None
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s


def videos(client: httpx.Client, key: str, ids: list[str]) -> list[dict]:
    out = []
    for i in range(0, len(ids), 50):
        data = _get(client, key, "videos", part="snippet,contentDetails,statistics", id=",".join(ids[i:i + 50]),
                    maxResults=50)
        for it in data.get("items", []):
            sn, cd, st = it.get("snippet", {}), it.get("contentDetails", {}), it.get("statistics", {})
            out.append({
                "id": it["id"],
                "channel_id": sn.get("channelId", ""),
                "channel_title": sn.get("channelTitle", ""),
                "title": sn.get("title", ""),
                "description": sn.get("description", ""),
                "published_at": sn.get("publishedAt", ""),
                "duration_s": parse_duration(cd.get("duration", "")),
                "is_live": int(sn.get("liveBroadcastContent", "none") != "none"),
                "view_count": int(st["viewCount"]) if "viewCount" in st else None,
                "like_count": int(st["likeCount"]) if "likeCount" in st else None,
                "comment_count": int(st["commentCount"]) if "commentCount" in st else None,
                "tags": sn.get("tags", []),
                "category_id": sn.get("categoryId", ""),
            })
    return out


def top_comments(client: httpx.Client, key: str, video_id: str, n: int) -> list[dict] | None:
    """Top-level comments ordered by relevance. None if comments are disabled."""
    data = _get(client, key, "commentThreads", part="snippet", videoId=video_id, order="relevance",
                maxResults=max(1, min(n, 100)), textFormat="plainText")
    if data.get("_comments_disabled"):
        return None
    out = []
    for i, it in enumerate(data.get("items", [])):
        sn = it["snippet"]["topLevelComment"]["snippet"]
        out.append({"comment_id": it["id"], "author": sn.get("authorDisplayName", ""),
                    "text": sn.get("textDisplay", ""), "likes": sn.get("likeCount", 0),
                    "replies": it["snippet"].get("totalReplyCount", 0), "published_at": sn.get("publishedAt", ""),
                    "rank": i})
    return out


def _thumb(snippet: dict) -> str:
    t = snippet.get("thumbnails") or {}
    return (t.get("default") or t.get("medium") or {}).get("url", "")


def channel_thumbs(client: httpx.Client, key: str, ids: list[str]) -> dict[str, str]:
    """{channel id: avatar URL}. 1 quota unit per 50 channels."""
    out = {}
    for i in range(0, len(ids), 50):
        data = _get(client, key, "channels", part="snippet", id=",".join(ids[i:i + 50]), maxResults=50)
        for it in data.get("items", []):
            out[it["id"]] = _thumb(it.get("snippet", {}))
    return out


def channel_by_handle(client: httpx.Client, key: str, handle: str) -> tuple[str, str] | None:
    data = _get(client, key, "channels", part="snippet", forHandle=handle.lstrip("@"))
    items = data.get("items", [])
    return (items[0]["id"], items[0]["snippet"]["title"]) if items else None


# ── signed-in calls (OAuth bearer token, youtube.readonly) ──

def _get_oauth(client: httpx.Client, token: str, endpoint: str, **params) -> dict:
    r = client.get(BASE + endpoint, params=params, headers={"Authorization": f"Bearer {token}"}, timeout=20)
    if r.status_code in (401, 403):
        try:
            err = r.json()["error"]
            reason = (err.get("errors") or [{}])[0].get("reason", "") or err.get("status", "")
            msg = err.get("message", "")
        except (ValueError, KeyError):
            reason, msg = "", r.text[:200]
        if reason in ("quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded"):
            raise QuotaError(reason)
        raise RuntimeError(f"YouTube API refused the request ({r.status_code} {reason}): {msg}")
    r.raise_for_status()
    return r.json()


def my_channel(client: httpx.Client, token: str) -> tuple[str, str] | None:
    """(channel id, title) of the signed-in account, or None if it has no channel."""
    items = _get_oauth(client, token, "channels", part="snippet", mine="true").get("items", [])
    return (items[0]["id"], items[0]["snippet"]["title"]) if items else None


def my_subscriptions(client: httpx.Client, token: str) -> list[tuple[str, str, str]]:
    """All channels the signed-in account subscribes to: [(channel id, title, avatar URL)]. 1 quota unit per 50."""
    out, page = [], None
    while True:
        params = {"part": "snippet", "mine": "true", "maxResults": 50}
        if page:
            params["pageToken"] = page
        data = _get_oauth(client, token, "subscriptions", **params)
        for it in data.get("items", []):
            rid = it["snippet"].get("resourceId", {})
            if rid.get("channelId"):
                out.append((rid["channelId"], it["snippet"].get("title", ""), _thumb(it["snippet"])))
        page = data.get("nextPageToken")
        if not page:
            return out
