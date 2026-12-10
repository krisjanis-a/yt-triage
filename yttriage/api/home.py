"""Home dashboard: your watching over a period, facts about your trends, and rotating picks from the Feed.

Everything is computed from the library (no model requests). `seed` decides which picks and facts are shown: the
client sends one that changes every few hours (or on Shuffle), so the page rotates without jumping on every reload."""
import random
from collections import Counter
from datetime import datetime, timedelta, timezone
from statistics import median

from fastapi import APIRouter

from .. import core, db
from ..config import load_config
from .deps import AVATAR_SQL, conn, json_list, rows
from .history import H_AT
from .videos import LIST_COLS

router = APIRouter(tags=["home"])

PERIODS = {"week": 7, "month": 30}
PICKS = 5
FACTS = 4
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _iso(d: datetime) -> str:
    return d.astimezone(timezone.utc).isoformat(timespec="seconds")


def _watches(c, secs: str, start: str, end: str) -> list[dict]:
    """History entries in [start, end): exact Takeout times, or the sync time for yt-dlp entries."""
    return rows(c.execute(
        f"""SELECT h.video_id, h.title, {H_AT} AS at, h.watched_at<>'' AS exact, h.channel_id, h.channel_title,
                   {secs} AS s, coalesce(v.duration_s, hm.duration_s) AS dur, v.verdict, v.topics
            FROM watch_history h LEFT JOIN history_meta hm ON hm.video_id=h.video_id
                 LEFT JOIN videos v ON v.id=h.video_id LEFT JOIN history_progress hp ON hp.video_id=h.video_id
            WHERE {core.HISTORY_AVAILABLE_SQL}
              AND ((h.watched_at>=? AND h.watched_at<?) OR (h.watched_at='' AND h.imported_at>=? AND h.imported_at<?))""",
        (start, end, start, end)))


def _totals(ws: list[dict]) -> dict:
    return {"videos": len(ws), "hours": round(sum(w["s"] or 0 for w in ws) / 3600, 1),
            "channels": len({w["channel_id"] for w in ws if w["channel_id"]})}


def _pct(a: float, b: float) -> int | None:
    return round((a - b) / b * 100) if b else None


def _facts(c, cur, prev, local, label: str, start: str, new_ch: dict, lib: dict) -> list[dict]:
    """Every fact the numbers support; the caller shows a rotating few. Each: {id, text, to?}."""
    out: list[dict] = []
    add = lambda fid, text, to=None: out.append({"id": fid, "text": text, "to": to})  # noqa: E731
    t, p = _totals(cur), _totals(prev)
    if t["hours"] and p["hours"]:
        d = _pct(t["hours"], p["hours"]) or 0
        rel = "about the same as" if abs(d) < 10 else f"{abs(d)}% {'more' if d > 0 else 'less'} than"
        add("trend", f"You watched {t['hours']:g} h this {label}, {rel} the {label} before.")

    chans = Counter((w["channel_id"], w["channel_title"]) for w in cur if w["channel_id"])
    if chans and len(cur) >= 5:
        (cid, name), n = chans.most_common(1)[0]
        if n >= 3:
            add("top-channel", f"{name} led your {label} with {n} videos ({round(n / len(cur) * 100)}% of everything).",
                f"/history?channel={cid}")
    if new_ch:
        cid, (name, n) = max(new_ch.items(), key=lambda kv: kv[1][1])
        more = f", one of {len(new_ch)} channels new to you" if len(new_ch) > 1 else ""
        add("new-channel", f"New to you: {name}, {n} video{'s' if n != 1 else ''} this {label}{more}.",
            f"/history?channel={cid}")

    exact = [local(w["at"]) for w in cur if w["exact"]]
    if len(exact) >= 10:
        h, n = Counter(d.hour for d in exact).most_common(1)[0]
        add("peak-hour", f"You watch most between {h:02d}:00 and {(h + 1) % 24:02d}:00.")
        late = sum(d.hour < 5 for d in exact) / len(exact)
        if late >= .15:
            add("late", f"{round(late * 100)}% of your watching this {label} happened after midnight.")
    if len(exact) >= 20 and label == "month":
        wd, _ = Counter(d.weekday() for d in exact).most_common(1)[0]
        add("weekday", f"{WEEKDAYS[wd]}s are your busiest days this month.")

    by_day: dict[str, list[float]] = {}
    for w in cur:
        by_day.setdefault(local(w["at"]).strftime("%a %-d %b"), []).append(w["s"] or 0)
    if len(by_day) >= 2:
        day, ss = max(by_day.items(), key=lambda kv: sum(kv[1]))
        if sum(ss) >= 1800:
            add("big-day", f"Your biggest day was {day}: {sum(ss) / 3600:.1f} h across {len(ss)} videos.")

    durs = [w["dur"] for w in cur if w["dur"]]
    pdurs = [w["dur"] for w in prev if w["dur"]]
    if len(durs) >= 5 and len(pdurs) >= 5:
        m, pm = median(durs) / 60, median(pdurs) / 60
        if pm and abs(m - pm) / pm >= .2:
            add("length", f"Your typical video ran {m:.0f} min, {'longer' if m > pm else 'shorter'} than the {label} "
                          f"before ({pm:.0f} min).")
    if len(durs) >= 10:
        shorts = sum(d <= 60 for d in durs) / len(durs)
        if shorts >= .1:
            add("shorts", f"Shorts were {round(shorts * 100)}% of what you watched.")

    ids = list({w["video_id"] for w in cur})
    if ids:
        before = {r[0] for r in c.execute(
            f"""SELECT DISTINCT video_id FROM watch_history WHERE video_id IN ({','.join('?' * len(ids))})
                AND CASE WHEN watched_at<>'' THEN watched_at ELSE imported_at END < ?""", [*ids, start])}
        again = Counter(w["video_id"] for w in cur)
        re_ids = {v for v, n in again.items() if n > 1} | before
        if len(re_ids) >= 2:
            top = max(re_ids, key=lambda v: again[v])
            title = next(w["title"] for w in cur if w["video_id"] == top)
            add("rewatch", f"You rewatched {len(re_ids)} videos, among them “{title}”.")

    skipped = sum(w["verdict"] == "skip" for w in cur)
    if skipped >= 2:
        add("skip-watched", f"You watched {skipped} videos the AI marked Skip: your interest profile may need a tweak.",
            "/settings/profile")
    topics = Counter(t.lower() for w in cur for t in json_list(w["topics"]))
    if topics and topics.most_common(1)[0][1] >= 3:
        name, n = topics.most_common(1)[0]
        add("topic", f"Most-watched topic in your library: {name} ({n} videos).")
    if lib["arrived"]:
        add("backlog", f"{lib['arrived']} new videos got a Watch verdict this {label}; {lib['watch']} are waiting "
                       f"({lib['watch_h']:g} h).", "/feed")
    return out


def _pool(c, where: str, args: list, limit: int) -> list[dict]:
    return rows(c.execute(
        f"""SELECT {LIST_COLS}, {AVATAR_SQL} AS channel_thumb FROM videos v
            WHERE {db.OPEN_SQL} AND v.verdict='watch' AND {where}
            ORDER BY v.score IS NULL, v.score DESC, v.published_at DESC, v.id LIMIT ?""", [*args, limit]))


def _sample(rng: random.Random, pool: list[dict], used: set[str]) -> list[dict]:
    """Up to PICKS videos, drawn with weight score²: the best come up often, the rest now and then."""
    pool = [r for r in pool if r["id"] not in used]
    out = []
    while pool and len(out) < PICKS:
        i = rng.choices(range(len(pool)), [max(r["score"] or 40, 5) ** 2 for r in pool])[0]
        out.append(pool.pop(i))
    used.update(r["id"] for r in out)
    for r in out:
        r["topics"] = json_list(r["topics"])
    return out


def _picks(c, rng: random.Random, now: datetime) -> list[dict]:
    used: set[str] = set()
    secs: list[dict] = []

    def section(key, title, hint, pool, to):
        if found := _sample(rng, pool, used):
            secs.append({"key": key, "title": title, "hint": hint, "rows": found, "to": to})

    section("best", "Top picks", "Your highest-scored Watch videos, a different mix every few hours.",
            _pool(c, "1=1", [], 40), "/feed")
    section("quick", "Under 15 min", "Short enough for a break.",
            _pool(c, "v.duration_s <= 900 AND v.is_short=0", [], 30), "/feed?max_min=10")
    section("fresh", "This week", "Published in the last 7 days.",
            _pool(c, "v.published_at >= ?", [_iso(now - timedelta(days=7))], 20), "/feed?order=newest")
    loved = _pool(c, "v.channel_id IN (SELECT channel_id FROM channel_ratings WHERE rating >= 8)", [], 30)
    if len(loved) >= 3:
        section("loved", "Channels you love", "From channels you rated 8 or higher.", loved, "/feed")
    topics = c.execute(f"""SELECT lower(j.value) AS t, count(*) AS n FROM videos v, json_each(v.topics) j
                           WHERE {db.OPEN_SQL} AND v.verdict='watch' GROUP BY t HAVING n >= 4
                           ORDER BY n DESC LIMIT 12""").fetchall()
    chosen: list[str] = []
    pool_t = [(t, n) for t, n in topics]
    while pool_t and len(chosen) < 2:
        i = rng.choices(range(len(pool_t)), [n for _, n in pool_t])[0]
        chosen.append(pool_t.pop(i)[0])
    for t in chosen:
        section(f"topic:{t}", t[:1].upper() + t[1:], f"Watch videos tagged “{t}”.",
                _pool(c, "EXISTS (SELECT 1 FROM json_each(v.topics) j WHERE lower(j.value)=?)", [t], 30),
                f"/feed?q={t}")
    return secs


@router.get("/home")
def home(period: str = "week", seed: int = 0, tz: int = 0):
    """tz: the browser's offset from UTC in minutes (days and hours are counted in your local time)."""
    days = PERIODS.get(period, 7)
    label = "week" if days == 7 else "month"
    tzinfo = timezone(timedelta(minutes=max(-840, min(840, tz))))
    now = datetime.now(timezone.utc)
    today = now.astimezone(tzinfo).replace(hour=0, minute=0, second=0, microsecond=0)
    start_d = today - timedelta(days=days - 1)
    prev_d = start_d - timedelta(days=days)
    start, prev_start, end = _iso(start_d), _iso(prev_d), _iso(now + timedelta(minutes=1))
    local = lambda at: datetime.fromisoformat(at.replace("Z", "+00:00")).astimezone(tzinfo)  # noqa: E731
    rng = random.Random(seed)
    cfg = load_config()

    with conn() as c:
        secs = core.watch_secs_sql(cfg, core.assume_info(c, cfg)["pct"])
        cur = _watches(c, secs, start, end)
        prev = _watches(c, secs, prev_start, _iso(now - timedelta(days=days)))  # same time of day: a fair compare

        # channels whose first watch ever falls in this period
        cids = list({w["channel_id"] for w in cur if w["channel_id"]})
        new_ch: dict[str, tuple[str, int]] = {}
        if cids:
            first = c.execute(f"""SELECT channel_id, min(CASE WHEN watched_at<>'' THEN watched_at ELSE imported_at END)
                                  FROM watch_history WHERE channel_id IN ({','.join('?' * len(cids))})
                                  GROUP BY channel_id""", cids).fetchall()
            fresh = {cid for cid, at in first if at >= start}
            for w in cur:
                if w["channel_id"] in fresh:
                    name, n = new_ch.get(w["channel_id"], (w["channel_title"], 0))
                    new_ch[w["channel_id"]] = (name, n + 1)

        q = c.execute(f"""SELECT count(*), coalesce(sum(duration_s), 0) FROM videos v
                          WHERE {db.OPEN_SQL} AND verdict='watch'""").fetchone()
        lib = {"watch": q[0], "watch_h": round(q[1] / 3600, 1),
               "summary": c.execute(f"SELECT count(*) FROM videos v WHERE {db.OPEN_SQL} AND verdict='summary'").fetchone()[0],
               "untriaged": c.execute(f"SELECT count(*) FROM videos v WHERE {db.OPEN_SQL} AND verdict IS NULL").fetchone()[0],
               "arrived": c.execute("SELECT count(*) FROM videos WHERE verdict='watch' AND first_seen >= ?",
                                    (start,)).fetchone()[0]}
        facts = _facts(c, cur, prev, local, label, start, new_ch, lib)
        picks = _picks(c, rng, now)

    # one bar per local day, zeros included
    daily = {(start_d + timedelta(days=i)).date().isoformat(): [0, 0.0] for i in range(days)}
    for w in cur:
        if (k := local(w["at"]).date().isoformat()) in daily:
            daily[k][0] += 1
            daily[k][1] += (w["s"] or 0) / 3600
    top = Counter((w["channel_id"], w["channel_title"]) for w in cur if w["channel_id"]).most_common(5)
    t, p = _totals(cur), _totals(prev)
    rng.shuffle(facts)
    return {
        "period": label, "days": days, "start": start_d.date().isoformat(), "end": today.date().isoformat(),
        "totals": {**t, "new_channels": len(new_ch)},
        "prev": {**p},
        "daily": [{"d": k, "n": n, "h": round(h, 2)} for k, (n, h) in daily.items()],
        "top_channels": [{"id": cid, "title": name, "n": n} for (cid, name), n in top],
        "library": lib,
        "facts": facts[:FACTS],
        "picks": picks,
    }
