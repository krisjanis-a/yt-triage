"""Channel upload feeds: https://www.youtube.com/feeds/videos.xml?channel_id=UC...
Free, no API quota, no login. Each feed holds the channel's ~15 latest uploads.
Channels that post many Shorts fill those 15 with Shorts, so long_only reads the channel's videos-only playlist feed
(UULF + the id without "UC": what the channel page's Videos tab shows, no Shorts or live streams) instead."""
import xml.etree.ElementTree as ET

import httpx

NS = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015",
      "media": "http://search.yahoo.com/mrss/"}
FEED = "https://www.youtube.com/feeds/videos.xml?channel_id={}"
VIDEOS_FEED = "https://www.youtube.com/feeds/videos.xml?playlist_id=UULF{}"


def fetch_channel(client: httpx.Client, channel_id: str, long_only: bool = False) -> tuple[str, list[dict]]:
    """Returns (channel title, entries). Raises httpx errors on failure.
    long_only: the videos-only feed; falls back to the full feed when the channel has none (404: no long videos)."""
    if long_only and channel_id.startswith("UC"):
        r = client.get(VIDEOS_FEED.format(channel_id[2:]), timeout=20)
        if r.status_code == 404:
            return fetch_channel(client, channel_id)
        r.raise_for_status()
        root = ET.fromstring(r.content)
        title = root.findtext("a:entry/a:author/a:name", "", NS)  # the playlist feed itself is titled "Videos"
        return title, _entries(root, channel_id, title)
    r = client.get(FEED.format(channel_id), timeout=20)
    r.raise_for_status()
    root = ET.fromstring(r.content)
    title = root.findtext("a:title", "", NS)
    return title, _entries(root, channel_id, title)


def _entries(root: ET.Element, channel_id: str, title: str) -> list[dict]:
    entries = []
    for e in root.findall("a:entry", NS):
        link = e.find("a:link[@rel='alternate']", NS)
        href = link.get("href", "") if link is not None else ""
        stats = e.find("media:group/media:community/media:statistics", NS)
        entries.append({
            "id": e.findtext("yt:videoId", "", NS),
            "channel_id": e.findtext("yt:channelId", channel_id, NS),
            "channel_title": e.findtext("a:author/a:name", title, NS),
            "title": e.findtext("a:title", "", NS),
            "published_at": e.findtext("a:published", "", NS),
            "description": e.findtext("media:group/media:description", "", NS),
            "view_count": int(stats.get("views")) if stats is not None and stats.get("views", "").isdigit() else None,
            "is_short": int("/shorts/" in href),
        })
    return [x for x in entries if x["id"]]
