"""User help: yttriage/help/NN-topic.md. One file per topic: "# Title", an intro paragraph, then one "## Question"
per entry with a metadata comment "<!-- id: stable-id; pages: / /video/ -->" under it. `pages` lists the app routes
the entry belongs to ("/x/" matches every path under /x/, anything else matches exactly). The same files feed the
Help page, the per-page help panel and the help assistant."""
import re
from dataclasses import dataclass, field
from pathlib import Path

DIR = Path(__file__).parent / "help"
_META = re.compile(r"^\s*<!--(.*?)-->\s*$", re.M)
_cache: dict = {"key": None, "topics": []}


@dataclass
class Entry:
    id: str
    question: str
    markdown: str
    pages: list[str] = field(default_factory=list)


@dataclass
class Topic:
    slug: str
    title: str
    intro: str
    entries: list[Entry]


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def _meta(text: str) -> tuple[dict, str]:
    """The first metadata comment as a dict, and the text without it."""
    m = _META.search(text)
    if not m:
        return {}, text
    meta = {}
    for part in m.group(1).split(";"):
        k, _, v = part.partition(":")
        if k.strip():
            meta[k.strip()] = v.strip()
    return meta, text[:m.start()] + text[m.end():]


def parse(path: Path) -> Topic:
    parts = re.split(r"^## +", path.read_text(encoding="utf-8"), flags=re.M)
    head = parts[0].strip().splitlines()
    title = head[0].lstrip("# ").strip() if head else path.stem
    intro = "\n".join(head[1:]).strip()
    entries = []
    for part in parts[1:]:
        question, _, body = part.partition("\n")
        meta, body = _meta(body)
        entries.append(Entry(id=meta.get("id") or _slug(question), question=question.strip(),
                             markdown=body.strip(), pages=meta.get("pages", "").split()))
    return Topic(slug=re.sub(r"^\d+-", "", path.stem), title=title, intro=intro, entries=entries)


def topics() -> list[Topic]:
    """All topics in file order; re-read when a file changes (cheap: a handful of small files)."""
    files = sorted(DIR.glob("*.md"))
    key = tuple((f.name, f.stat().st_mtime_ns) for f in files)
    if _cache["key"] != key:
        _cache["topics"], _cache["key"] = [parse(f) for f in files], key
    return _cache["topics"]


def entries() -> list[Entry]:
    return [e for t in topics() for e in t.entries]


def matches(pattern: str, path: str) -> bool:
    return path.startswith(pattern) if pattern.endswith("/") and pattern != "/" else path == pattern


def for_page(path: str) -> list[Entry]:
    path = path.split("?")[0].split("#")[0] or "/"
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")
    return [e for e in entries() if any(matches(p, path) for p in e.pages)]


def search(query: str, limit: int = 8) -> list[Entry]:
    """Keyword search: every word counts, a hit in the question counts triple."""
    words = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 2]
    if not words:
        return []
    scored = []
    for e in entries():
        q, body = e.question.lower(), e.markdown.lower()
        s = sum(3 * q.count(w) + body.count(w) for w in words)
        if s:
            scored.append((s, e))
    scored.sort(key=lambda x: -x[0])
    return [e for _, e in scored[:limit]]


def corpus() -> str:
    """Every entry as one Markdown document, each tagged with its link, for the help assistant's system prompt."""
    out = []
    for t in topics():
        out.append(f"# {t.title}\n{t.intro}")
        for e in t.entries:
            out.append(f"## {e.question}\nlink: /help#{e.id}\n{e.markdown}")
    return "\n\n".join(out)
