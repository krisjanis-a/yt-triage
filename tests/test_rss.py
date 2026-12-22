"""Channel feeds: with skip_shorts the poller reads the channel's videos-only feed (UULF…), so Shorts can't push
real videos out of the ~15 entries a feed holds."""
import httpx

from yttriage.youtube import rss

CID = "UCt16NSYjauKclK67LCXvQyA"


def _feed(title: str, entries: list[tuple[str, str, bool]]) -> bytes:
    items = "".join(f"""<entry><yt:videoId>{vid}</yt:videoId><yt:channelId>{CID}</yt:channelId>
        <title>{t}</title><link rel="alternate" href="https://www.youtube.com/{'shorts/' + vid if short else 'watch?v=' + vid}"/>
        <author><name>ThrasherMagazine</name></author><published>2026-12-20T10:00:00+00:00</published>
        <media:group><media:description>d</media:description></media:group></entry>"""
                    for vid, t, short in entries)
    return f"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"
        xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns:media="http://search.yahoo.com/mrss/">
        <title>{title}</title>{items}</feed>""".encode()


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_long_only_reads_the_videos_feed_and_keeps_the_channel_title():
    seen = []

    def handler(req: httpx.Request):
        seen.append(str(req.url))
        return httpx.Response(200, content=_feed("Videos", [("p1", "Mark Suciu's Part", False)]))

    title, entries = rss.fetch_channel(_client(handler), CID, long_only=True)
    assert seen == [f"https://www.youtube.com/feeds/videos.xml?playlist_id=UULF{CID[2:]}"]
    assert title == "ThrasherMagazine"  # the playlist feed is titled "Videos"; the author is the channel
    assert [(e["id"], e["is_short"]) for e in entries] == [("p1", 0)]


def test_long_only_falls_back_to_the_channel_feed_when_there_is_no_videos_feed():
    def handler(req: httpx.Request):
        if "playlist_id" in str(req.url):
            return httpx.Response(404)
        return httpx.Response(200, content=_feed("ThrasherMagazine", [("s1", "clip", True), ("p1", "part", False)]))

    title, entries = rss.fetch_channel(_client(handler), CID, long_only=True)
    assert title == "ThrasherMagazine"
    assert [(e["id"], e["is_short"]) for e in entries] == [("s1", 1), ("p1", 0)]


def test_default_reads_the_channel_feed():
    seen = []

    def handler(req: httpx.Request):
        seen.append(str(req.url))
        return httpx.Response(200, content=_feed("ThrasherMagazine", [("s1", "clip", True)]))

    rss.fetch_channel(_client(handler), CID)
    assert seen == [f"https://www.youtube.com/feeds/videos.xml?channel_id={CID}"]
