"""Pull links and chapter timestamps out of a video description."""
import re
from urllib.parse import urlparse

URL_RE = re.compile(r"https?://[^\s<>()\"']+[^\s<>()\"'.,;:!?]")
TS_RE = re.compile(r"^\s*(?:\(?)((?:\d{1,2}:)?\d{1,2}:\d{2})(?:\)?)\s*[-–—:|]?\s*(.+)$")

SOCIAL = ("instagram.com", "twitter.com", "x.com", "facebook.com", "tiktok.com", "discord.gg", "discord.com",
          "threads.net", "linkedin.com", "twitch.tv", "bsky.app", "reddit.com")
SUPPORT = ("patreon.com", "ko-fi.com", "buymeacoffee.com", "paypal.me", "paypal.com", "teespring", "merch",
           "streamlabs.com", "youtube.com/channel/", "/join")
AFFILIATE = ("amzn.to", "amazon.", "geni.us", "bit.ly", "tidd.ly", "go.skimresources", "shareasale", "aff",
             "ref=", "?tag=", "utm_", "promo", "coupon")
YOUTUBE = ("youtube.com", "youtu.be")


def categorize(url: str, line: str) -> str:
    u, l = url.lower(), line.lower()
    if any(s in u for s in YOUTUBE) and "/join" not in u:
        return "youtube"
    if any(s in u for s in SOCIAL):
        return "social"
    if any(s in u for s in SUPPORT):
        return "support"
    if any(s in u for s in AFFILIATE) or re.search(r"sponsor|affiliate|discount|% off|use code|promo", l):
        return "sponsor/affiliate"
    return "resource"


def extract(description: str) -> dict:
    """{'links': [{url, host, label, category}], 'chapters': [{ts, title}]}"""
    links, seen, chapters = [], set(), []
    for line in (description or "").splitlines():
        m = TS_RE.match(line)
        if m and not URL_RE.search(m.group(2)):
            chapters.append({"ts": m.group(1), "title": m.group(2).strip()})
        for url in URL_RE.findall(line):
            if url in seen:
                continue
            seen.add(url)
            label = URL_RE.sub("", line).strip(" -–—:|•*>\t")
            links.append({"url": url, "host": urlparse(url).netloc.removeprefix("www."), "label": label[:120],
                          "category": categorize(url, line)})
    if len(chapters) < 2:  # a single timestamp is not a chapter list
        chapters = []
    return {"links": links, "chapters": chapters}
