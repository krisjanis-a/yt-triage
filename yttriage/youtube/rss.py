"""Channel upload feeds: https://www.youtube.com/feeds/videos.xml?channel_id=UC...
Free, no API quota, no login. Each feed holds the channel's ~15 latest uploads."""
import xml.etree.ElementTree as ET

import httpx

NS = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015",
      "media": "http://search.yahoo.com/mrss/"}
FEED = "https://www.youtube.com/feeds/videos.xml?channel_id={}"


def fetch_channel(client: httpx.Client, channel_id: str) -> tuple[str, list[dict]]:
    """Returns (channel title, entries). Raises httpx errors on failure."""
    r = client.get(FEED.format(channel_id), timeout=20)
    r.raise_for_status()
    root = ET.fromstring(r.content)
    title = root.findtext("a:title", "", NS)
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
    return title, [x for x in entries if x["id"]]
