#!/usr/bin/env python3
"""Daily Atlas data updater.

Collects news from public RSS feeds, groups the same story across sources,
and builds podcast lists from Apple's public charts and each show's RSS feed
(original audio). Standard library only. Writes data/news.json and
data/podcasts.json. Any feed that fails is skipped.
"""
import json, re, html, time, os, sys, concurrent.futures as cf
import datetime as _dt
import urllib.request, urllib.parse
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone

UA = "Mozilla/5.0 (compatible; DailyAtlas/1.0; +https://github.com/KarimHaidari2/daily-atlas)"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data")
NOW = time.time()

# ---------------------------------------------------------------- helpers
def get(url, timeout=20, limit=3_000_000):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(limit)

def get_json(url):
    return json.loads(get(url).decode("utf-8", "replace"))

def clean(s, n=None):
    s = html.unescape(re.sub(r"<[^>]+>", " ", s or ""))
    s = re.sub(r"\s+", " ", s).strip()
    if n and len(s) > n:
        s = s[:n].rsplit(" ", 1)[0] + "…"
    return s

def ts_of(s):
    if not s:
        return None
    try:
        return parsedate_to_datetime(s).timestamp()
    except Exception:
        pass
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except Exception:
        return None

def local(tag):
    return tag.rsplit("}", 1)[-1]

def _item(el):
    d = {"title": "", "link": "", "ts": None, "summary": "", "image": "", "audio": "", "duration": ""}
    for c in el:
        ct = local(c.tag)
        if ct == "title":
            d["title"] = clean(c.text)
        elif ct == "link":
            d["link"] = (c.attrib.get("href") or c.text or "").strip() or d["link"]
        elif ct in ("pubDate", "published", "updated", "date") and not d["ts"]:
            d["ts"] = ts_of((c.text or "").strip())
        elif ct in ("description", "summary", "encoded") and not d["summary"]:
            raw_html = c.text or ""
            m = re.search(r'<img[^>]+src="([^"]+)"', raw_html)
            if m and not d["image"]:
                d["image"] = m.group(1)
            d["summary"] = clean(raw_html, 260)
        elif ct in ("content", "thumbnail") and c.attrib.get("url"):
            u = c.attrib["url"]; typ = c.attrib.get("type", "")
            if typ.startswith("audio"):
                d["audio"] = d["audio"] or u
            elif not d["image"] and (typ.startswith("image") or ct == "thumbnail" or re.search(r"\.(jpe?g|png|webp)", u, re.I)):
                d["image"] = u
        elif ct == "enclosure":
            u = c.attrib.get("url", ""); typ = c.attrib.get("type", "")
            if typ.startswith("audio") or re.search(r"\.(mp3|m4a|aac)(\?|$)", u, re.I):
                d["audio"] = d["audio"] or u
            elif typ.startswith("image") and not d["image"]:
                d["image"] = u
        elif ct == "duration":
            d["duration"] = (c.text or "").strip()
        elif ct == "group":
            for g in c:
                if local(g.tag) in ("content", "thumbnail") and g.attrib.get("url") and not d["image"]:
                    if g.attrib.get("medium") == "image" or local(g.tag) == "thumbnail" or "image" in g.attrib.get("type", ""):
                        d["image"] = g.attrib["url"]
    return d

def read_feed(url, max_items=40, timeout=20):
    """Stream an RSS/Atom feed and stop once max_items are parsed (big podcast feeds are many MB)."""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    parser = ET.XMLPullParser(events=("end",))
    items = []
    with urllib.request.urlopen(req, timeout=timeout) as r:
        while len(items) < max_items:
            chunk = r.read(65536)
            if not chunk:
                break
            parser.feed(chunk)
            for _, el in parser.read_events():
                if local(el.tag) in ("item", "entry"):
                    d = _item(el)
                    if d["title"]:
                        items.append(d)
                    el.clear()
                    if len(items) >= max_items:
                        break
    return items

# ---------------------------------------------------------------- news
FEEDS = {
    "world": [
        ("BBC", "https://feeds.bbci.co.uk/news/world/rss.xml"),
        ("Al Jazeera", "https://www.aljazeera.com/xml/rss/all.xml"),
        ("The Guardian", "https://www.theguardian.com/world/rss"),
        ("NPR", "https://feeds.npr.org/1004/rss.xml"),
        ("DW", "https://rss.dw.com/rdf/rss-en-world"),
        ("France 24", "https://www.france24.com/en/rss"),
    ],
    "us": [
        ("NPR", "https://feeds.npr.org/1014/rss.xml"),
        ("BBC", "https://feeds.bbci.co.uk/news/world/us_and_canada/rss.xml"),
        ("Politico", "https://rss.politico.com/politics-news.xml"),
        ("The Hill", "https://thehill.com/news/feed/"),
    ],
    "business": [
        ("CNBC", "https://www.cnbc.com/id/100003114/device/rss/rss.html"),
        ("CNBC Markets", "https://www.cnbc.com/id/15839069/device/rss/rss.html"),
        ("MarketWatch", "https://feeds.content.dowjones.io/public/rss/mw_topstories"),
        ("Yahoo Finance", "https://finance.yahoo.com/news/rssindex"),
        ("BBC", "https://feeds.bbci.co.uk/news/business/rss.xml"),
    ],
    "crypto": [
        ("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss/"),
        ("Cointelegraph", "https://cointelegraph.com/rss"),
    ],
    "tech": [
        ("TechCrunch", "https://techcrunch.com/feed/"),
        ("The Verge", "https://www.theverge.com/rss/index.xml"),
        ("Ars Technica", "https://feeds.arstechnica.com/arstechnica/index"),
        ("MIT Tech Review", "https://www.technologyreview.com/feed/"),
        ("Wired", "https://www.wired.com/feed/rss"),
    ],
    "cyber": [
        ("The Hacker News", "https://feeds.feedburner.com/TheHackersNews"),
        ("BleepingComputer", "https://www.bleepingcomputer.com/feed/"),
        ("Krebs on Security", "https://krebsonsecurity.com/feed/"),
        ("Dark Reading", "https://www.darkreading.com/rss.xml"),
        ("SecurityWeek", "https://feeds.feedburner.com/securityweek"),
        ("CISA", "https://www.cisa.gov/cybersecurity-advisories/all.xml"),
    ],
    "science": [
        ("BBC", "https://feeds.bbci.co.uk/news/science_and_environment/rss.xml"),
        ("ScienceDaily", "https://www.sciencedaily.com/rss/top.xml"),
        ("NASA", "https://www.nasa.gov/feed/"),
        ("BBC Health", "https://feeds.bbci.co.uk/news/health/rss.xml"),
    ],
    "sports": [
        ("ESPN", "https://www.espn.com/espn/rss/news"),
        ("BBC Sport", "https://feeds.bbci.co.uk/sport/rss.xml"),
    ],
    "asia": [
        ("BBC Asia", "https://feeds.bbci.co.uk/news/world/asia/rss.xml"),
        ("BBC Middle East", "https://feeds.bbci.co.uk/news/world/middle_east/rss.xml"),
        ("BBC Africa", "https://feeds.bbci.co.uk/news/world/africa/rss.xml"),
        ("BBC Latin America", "https://feeds.bbci.co.uk/news/world/latin_america/rss.xml"),
    ],
}
CAT_NAMES = {"world": "World", "us": "US politics", "business": "Business & markets", "crypto": "Crypto",
             "tech": "AI & tech", "cyber": "Cybersecurity", "science": "Science & health",
             "sports": "Sports", "asia": "Asia, Middle East & Africa"}

STOP = set("""a an the and or but of to in on at for from by with as is are was were be been it its this that these those
after before over under into about amid against new says say said will would could can may might not no more most than
up down out off how why what who when where which you your we our they their he she his her him them us i me my
year years day days week weeks month first last two three one report reports live latest update updates news video watch""".split())

def words(t):
    return {w for w in re.findall(r"[a-z0-9']+", t.lower()) if len(w) > 2 and w not in STOP}

def fetch_feed(cat, src, url):
    try:
        items = read_feed(url)
    except Exception as e:
        print(f"  ! {src} ({cat}): {e}", file=sys.stderr)
        return []
    out = []
    for it in items[:25]:
        ts = it["ts"] or NOW
        if NOW - ts > 3 * 86400:  # keep last 3 days
            continue
        out.append({"cat": cat, "src": src, "title": it["title"], "link": it["link"], "ts": int(ts),
                    "summary": it["summary"], "image": it["image"] if it["image"].startswith("https://") else ""})
    return out

def build_news():
    jobs = [(c, s, u) for c, lst in FEEDS.items() for s, u in lst]
    items = []
    with cf.ThreadPoolExecutor(12) as ex:
        for r in ex.map(lambda j: fetch_feed(*j), jobs):
            items.extend(r)
    # de-duplicate exact titles
    seen, uniq = set(), []
    for it in sorted(items, key=lambda x: -x["ts"]):
        k = it["title"].lower()
        if k in seen:
            continue
        seen.add(k)
        uniq.append(it)
    # group the same story across sources (shared keywords)
    for it in uniq:
        it["_w"] = words(it["title"])
        it["_x"] = it["_w"] | words(it["summary"][:160])
    clusters = []
    for it in uniq:
        if NOW - it["ts"] > 36 * 3600:
            continue
        best, score = None, 0
        for c in clusters:
            seed = c["items"][0]
            t = len(it["_w"] & seed["_w"])
            if t < 2:
                continue
            sc = t * 2 + len(it["_x"] & seed["_x"])
            if sc > score:
                best, score = c, sc
        if best and score >= 7 and it["src"] not in {x["src"] for x in best["items"]}:
            best["items"].append(it)
        else:
            clusters.append({"items": [it]})
    hot = []
    for c in clusters:
        n = len(c["items"])
        if n < 2:
            continue
        lead = next((x for x in c["items"] if x["image"]), c["items"][0])
        hot.append({"title": c["items"][0]["title"], "summary": lead["summary"] or c["items"][0]["summary"],
                    "image": lead["image"], "cat": c["items"][0]["cat"], "sources": n,
                    "ts": max(x["ts"] for x in c["items"]),
                    "items": [{k: x[k] for k in ("src", "title", "link", "ts")} for x in c["items"]]})
    hot.sort(key=lambda h: (-h["sources"], -h["ts"]))
    by_cat = {}
    for it in uniq:
        it.pop("_w", None); it.pop("_x", None)
        by_cat.setdefault(it["cat"], [])
        if len(by_cat[it["cat"]]) < 30:
            by_cat[it["cat"]].append(it)
    return {"updated": int(NOW), "cats": [{"id": k, "name": CAT_NAMES[k]} for k in FEEDS if by_cat.get(k)],
            "hot": hot[:20], "items": by_cat}

# ---------------------------------------------------------------- podcasts
COUNTRIES = [("us", "United States"), ("gb", "United Kingdom"), ("ca", "Canada"), ("au", "Australia"),
             ("in", "India"), ("de", "Germany"), ("fr", "France"), ("es", "Spain"), ("it", "Italy"),
             ("nl", "Netherlands"), ("se", "Sweden"), ("br", "Brazil"), ("mx", "Mexico"), ("jp", "Japan"),
             ("kr", "South Korea"), ("ae", "UAE"), ("sa", "Saudi Arabia"), ("tr", "Türkiye"),
             ("za", "South Africa"), ("ng", "Nigeria"), ("sg", "Singapore"), ("il", "Israel")]
GENRES = [(1321, "Business"), (1318, "Technology"), (1489, "News"), (1304, "Education"), (1533, "Science"),
          (1512, "Health & fitness"), (1324, "Society & culture"), (1487, "History"), (1545, "Sports"),
          (1303, "Comedy"), (1488, "True crime"), (1301, "Arts")]
# Curated: what founders, investors and big thinkers listen to. Matched by Apple Podcasts search.
CURATED = {
    "Billionaires & investors": ["Invest Like the Best", "Acquired", "All-In with Chamath Jason Sacks Friedberg",
        "Founders David Senra", "We Study Billionaires", "The Knowledge Project Shane Parrish", "In Good Company Nicolai Tangen",
        "Masters of Scale", "How I Built This", "My First Million", "The Tim Ferriss Show", "People by WTF Nikhil Kamath",
        "Good Bad Billionaire", "BG2Pod Brad Gerstner"],
    "Markets & trading": ["Odd Lots", "Bloomberg Surveillance", "Motley Fool Money", "Macro Voices",
        "Chat With Traders", "Top Traders Unplugged", "The Compound and Friends", "Animal Spirits Podcast",
        "Prof G Markets", "Unchained crypto Laura Shin", "Money Stuff The Podcast", "Planet Money"],
    "Leaders & world affairs": ["The Rest Is Politics", "The Rest Is Politics Leading", "The Interview BBC",
        "The Ezra Klein Show", "Pod Save America", "The Megyn Kelly Show", "Foreign Affairs Interview",
        "GZERO World with Ian Bremmer", "IMO with Michelle Obama", "Renegades Born in the USA", "Unholy Two Jews on the News",
        "The Rachman Review"],
    "Daily world news": ["The Daily New York Times", "Global News Podcast BBC", "The Intelligence Economist",
        "FT News Briefing", "Up First NPR", "Today Explained", "The Journal WSJ", "Reuters World News"],
    "Big thinkers": ["Lex Fridman Podcast", "Huberman Lab", "The Diary Of A CEO", "Making Sense Sam Harris",
        "Modern Wisdom", "Freakonomics Radio", "TED Talks Daily", "Hidden Brain", "The Rest Is History", "Dwarkesh Podcast"],
    "AI & tech": ["Hard Fork", "Lenny's Podcast", "No Priors", "a16z Podcast", "Decoder with Nilay Patel",
        "The AI Daily Brief", "Latent Space", "Big Technology Podcast"],
    "Cybersecurity": ["Darknet Diaries", "CyberWire Daily", "Risky Business", "Security Now", "Smashing Security",
        "SANS Internet Stormcast", "Cyber Security Headlines", "Hacking Humans", "Malicious Life", "Click Here Recorded Future"],
}

def chart(cc, n=20):
    for attempt in range(3):
        try:
            d = get_json(f"https://rss.marketingtools.apple.com/api/v2/{cc}/podcasts/top/{n}/podcasts.json")
            return [r["id"] for r in d["feed"]["results"]]
        except Exception as e:
            print(f"  ! chart {cc} (try {attempt + 1}): {e}", file=sys.stderr)
            time.sleep(4)
    return []

def genre_chart(gid, n=15):
    try:
        d = get_json(f"https://itunes.apple.com/us/rss/toppodcasts/limit={n}/genre={gid}/json")
        return [e["id"]["attributes"]["im:id"] for e in d["feed"].get("entry", [])]
    except Exception as e:
        print(f"  ! genre {gid}: {e}", file=sys.stderr)
        return []

def search_one(term):
    try:
        q = urllib.parse.urlencode({"term": term, "media": "podcast", "entity": "podcast", "limit": 1, "country": "us"})
        r = get_json("https://itunes.apple.com/search?" + q)["results"]
        return str(r[0]["collectionId"]) if r else None
    except Exception as e:
        print(f"  ! search {term}: {e}", file=sys.stderr)
        return None

def lookup(ids):
    out = {}
    ids = list(ids)
    for i in range(0, len(ids), 150):
        try:
            d = get_json("https://itunes.apple.com/lookup?id=" + ",".join(ids[i:i + 150]))
            for r in d["results"]:
                if r.get("kind") == "podcast" or r.get("wrapperType") == "track":
                    out[str(r["collectionId"])] = {
                        "id": str(r["collectionId"]), "name": r.get("collectionName", ""),
                        "author": r.get("artistName", ""), "art": r.get("artworkUrl600") or r.get("artworkUrl100", ""),
                        "genre": r.get("primaryGenreName", ""), "feed": r.get("feedUrl", ""),
                        "apple": r.get("collectionViewUrl", "").split("?")[0], "eps": []}
        except Exception as e:
            print(f"  ! lookup: {e}", file=sys.stderr)
        time.sleep(1)
    return out

def dur(s):
    if not s:
        return 0
    try:
        if ":" in s:
            p = [int(float(x)) for x in s.split(":")]
            while len(p) < 3:
                p.insert(0, 0)
            return p[0] * 3600 + p[1] * 60 + p[2]
        return int(float(s))
    except Exception:
        return 0

def episodes(show):
    if not show["feed"]:
        return show
    try:
        items = read_feed(show["feed"], max_items=6, timeout=25)
    except Exception as e:
        print(f"  ! feed {show['name']}: {e}", file=sys.stderr)
        return show
    for it in items:  # the app is served over https, so audio must be https too
        if it["audio"].startswith("http://"):
            it["audio"] = "https://" + it["audio"][7:]
    show["eps"] = [{"t": it["title"], "ts": int(it["ts"] or 0), "a": it["audio"], "d": dur(it["duration"]),
                    "s": clean(it["summary"], 180)} for it in items if it["audio"].startswith("http")][:4]
    return show

def build_podcasts():
    countries, genres, curated, all_ids = [], [], [], set()
    for cc, name in COUNTRIES:
        ids = chart(cc)
        if ids:
            countries.append({"cc": cc, "name": name, "ids": ids})
            all_ids.update(ids)
    for gid, name in GENRES:
        ids = genre_chart(gid)
        if ids:
            genres.append({"id": gid, "name": name, "ids": ids})
            all_ids.update(ids)
    cache_p = os.path.join(OUT, "curated_ids.json")
    cache = json.load(open(cache_p)) if os.path.exists(cache_p) else {}
    for group, terms in CURATED.items():
        ids = []
        for term in terms:
            if not cache.get(term):
                cache[term] = search_one(term)
                time.sleep(3)  # Apple's search API allows ~20 calls/minute
            if cache[term] and cache[term] not in ids:
                ids.append(cache[term])
        curated.append({"name": group, "ids": ids})
        all_ids.update(ids)
    json.dump({k: v for k, v in cache.items() if v}, open(cache_p, "w"), indent=1)
    shows = lookup(sorted(all_ids))
    with cf.ThreadPoolExecutor(16) as ex:
        list(ex.map(episodes, shows.values()))
    for s in shows.values():
        s.pop("feed", None)
    keep = lambda ids: [i for i in ids if i in shows]
    return {"updated": int(NOW),
            "countries": [dict(c, ids=keep(c["ids"])) for c in countries],
            "genres": [dict(g, ids=keep(g["ids"])) for g in genres],
            "curated": [dict(c, ids=keep(c["ids"])) for c in curated],
            "shows": shows}

SPORT_FEEDS = {
    "boxing": [("BBC Sport", "https://feeds.bbci.co.uk/sport/boxing/rss.xml")],
    "cricket": [("BBC Sport", "https://feeds.bbci.co.uk/sport/cricket/rss.xml")],
    "rugby": [("BBC Sport", "https://feeds.bbci.co.uk/sport/rugby-union/rss.xml")],
}

def build_sports():
    out = {}
    for k, lst in SPORT_FEEDS.items():
        items = []
        for src, u in lst:
            items += fetch_feed(k, src, u)
        items.sort(key=lambda x: -x["ts"])
        out[k] = [{kk: it[kk] for kk in ("src", "title", "link", "ts", "summary", "image")} for it in items[:15]]
    out["updated"] = int(time.time())
    return out

# ---------------------------------------------------------------------------
# Backup daily report: if Claude's morning report hasn't arrived by 8 AM
# Central, build a simpler one automatically from the news, ESPN and podcasts.
# ---------------------------------------------------------------------------
try:
    from zoneinfo import ZoneInfo
    CT = ZoneInfo("America/Chicago")
except Exception:  # pragma: no cover
    CT = None

def _first_sentence(t, n=230):
    t = re.sub(r"\s+", " ", t or "").strip()
    m = re.match(r"^(.{40,%d}?[a-z0-9)%%'\"’”][.!?])(?=\s+[A-Z\"'“]|$)" % n, t)
    t = m.group(1) if m else t
    return t if len(t) <= n else t[: n - 1].rsplit(" ", 1)[0] + "…"

ESPN = "https://site.api.espn.com/apis/site/v2/sports/"
AUTO_SPORTS = [("Champions League", "soccer/uefa.champions"), ("Premier League", "soccer/eng.1"),
               ("NFL", "football/nfl"), ("NBA", "basketball/nba"), ("College football", "football/college-football"),
               ("College basketball", "basketball/mens-college-basketball"), ("NHL", "hockey/nhl"), ("UFC", "mma/ufc")]

def _espn(path, what="scoreboard"):
    try:
        return get_json(ESPN + path + "/" + what) or {}
    except Exception:
        return {}

def _ct(iso):
    try:
        d = _dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(CT)
        return d
    except Exception:
        return None

def build_auto_report(now_ct):
    n = json.load(open(os.path.join(OUT, "news.json")))
    try:
        pods = json.load(open(os.path.join(OUT, "podcasts.json")))
    except Exception:
        pods = {"shows": {}}
    shows = pods["shows"].values() if isinstance(pods.get("shows"), dict) else pods.get("shows", [])
    byname = {s.get("name"): s for s in shows}
    used = set()
    hot = sorted(n.get("hot", []), key=lambda h: -h.get("sources", 0))
    top, cats = [], {}
    for h in hot:
        if len(top) >= 5:
            break
        if cats.get(h["cat"], 0) >= 2 or h["cat"] == "sports":
            continue
        w = set(x for x in re.findall(r"[a-z0-9$]{3,}", h["title"].lower()) if x not in ("the", "and", "for", "with", "says", "after", "over"))
        if any(len(w & t["_w"]) >= 2 for t in top):
            continue
        cats[h["cat"]] = cats.get(h["cat"], 0) + 1
        link = h["items"][0]["link"]
        used.add(link)
        top.append({"cat": h["cat"], "t": h["title"], "sources": h.get("sources"),
                    "what": _first_sentence(h.get("summary")), "link": link, "_w": w})
    for t in top:
        t.pop("_w", None)
    def pick(cat, k):
        out = []
        for it in n.get("items", {}).get(cat, []):
            if it["link"] in used or not it.get("link", "").startswith("https"):
                continue
            used.add(it["link"])
            out.append({"t": it["title"], "s": _first_sentence(it.get("summary")), "link": it["link"]})
            if len(out) >= k:
                break
        return out
    world = [dict(x, region="World") for x in pick("world", 4)] + [dict(x, region="Asia") for x in pick("asia", 2)]
    rep = {"date": now_ct.strftime("%Y-%m-%d"), "dateLabel": now_ct.strftime("%a, %b ") + str(now_ct.day),
           "version": 2, "auto": True, "top": top, "world": world,
           "business": pick("business", 3) + pick("crypto", 1), "tech": pick("tech", 3),
           "cyber": pick("cyber", 5), "science": pick("science", 2)}
    # sports: last results + news, and the calendar from upcoming games
    sports, cal = [], []
    for name, path in AUTO_SPORTS:
        sb = _espn(path)
        for e in sb.get("events", []):
            st = e.get("status", {}).get("type", {})
            d = _ct(e.get("date", ""))
            c = (e.get("competitions") or [{}])[0]
            comp = c.get("competitors") or []
            link = next((l.get("href") for l in e.get("links", []) if l.get("href", "").startswith("https")), "https://www.espn.com/")
            if st.get("state") == "post" and d and (now_ct - d).total_seconds() < 36 * 3600 and len(comp) == 2 and comp[0].get("team"):
                a, b = sorted(comp, key=lambda x: x.get("homeAway") != "away")
                score = f'{a["team"].get("shortDisplayName")} {a.get("score")}, {b["team"].get("shortDisplayName")} {b.get("score")}'
                if len([x for x in sports if x["sport"] == name]) < 2:
                    sports.append({"sport": name, "t": score, "s": "Final score.", "link": link})
            elif st.get("state") == "pre" and d and 0 < (d - now_ct).total_seconds() < 4 * 86400:
                if len([x for x in cal if x.get("_s") == name]) < 1:
                    cal.append({"_s": name, "_d": d, "when": d.strftime("%a ") + d.strftime("%I:%M %p").lstrip("0"),
                                "t": f'{name}: {e.get("name")}'})
        if name in ("NFL", "NBA", "Premier League"):
            for a in _espn(path, "news").get("articles", [])[:1]:
                href = ((a.get("links") or {}).get("web") or {}).get("href", "")
                if href.startswith("https"):
                    sports.append({"sport": name, "t": a.get("headline", ""), "s": _first_sentence(a.get("description", "")), "link": href})
    rep["sports"] = sports[:8]
    cal.sort(key=lambda x: x["_d"])
    rep["calendar"] = [{"when": x["when"], "t": x["t"]} for x in cal[:7]]
    # listening plan from the freshest episodes of well-known shows
    def ep(names, time_, title, detail):
        for nm in names:
            s = byname.get(nm)
            if s and s.get("eps") and s["eps"][0].get("a", "").startswith("https"):
                e = s["eps"][0]
                return {"time": time_, "title": title, "detail": detail, "audio": e["a"], "epTitle": e.get("t", ""),
                        "show": s["name"], "art": s.get("art", "")}
    lunch = (rep["cyber"] or rep["tech"] or [{}])[0]
    plan = [ep(["Up First from NPR", "The Daily", "Global News Podcast"], "7:00", "Morning news", "A short daily news show"),
            ep(["SANS Internet Stormcenter Daily Cyber Security Podcast (Stormcast)", "CyberWire Daily"], "7:20", "Cyber briefing", "Today's threats in a few minutes"),
            ep(["The Intelligence from The Economist", "Global News Podcast"], "8:00", "Commute: world in depth", "Three stories explained"),
            {"time": "12:30", "title": "Lunch read", "detail": lunch.get("t", ""), "link": lunch.get("link", "")} if lunch.get("link") else None,
            ep(["All-In with Chamath, Jason, Sacks & Friedberg", "Odd Lots", "Hard Fork"], "5:30", "Afternoon: markets & tech", "What investors are talking about"),
            ep(["Invest Like the Best with Patrick O'Shaughnessy", "Acquired", "Founders"], "Evening", "Think like a top investor", "A show top founders listen to")]
    rep["plan"] = [x for x in plan if x]
    heads = [t["t"] for t in top[:3]]
    rep["intro"] = ("Good morning. This is today's quick automatic report. Top stories: " + "; ".join(heads) + ".") if heads else "Good morning."
    rep["market"] = ""
    words = len(re.findall(r"[A-Za-z']+", json.dumps(rep)))
    rep["readMin"] = max(3, round(words / 260))
    rep.pop("market")
    return rep

def maybe_backup_report():
    if CT is None:
        return
    now_ct = _dt.datetime.now(CT)
    today = now_ct.strftime("%Y-%m-%d")
    rp = os.path.join(OUT, "report.json")
    try:
        cur = json.load(open(rp))
    except Exception:
        cur = {}
    if cur.get("date") == today or now_ct.hour < 8:
        return
    rep = build_auto_report(now_ct)
    if len(rep.get("top", [])) < 3:
        return
    os.makedirs(os.path.join(OUT, "reports"), exist_ok=True)
    write("report.json", rep)
    write(os.path.join("reports", today + ".json"), rep)
    ip = os.path.join(OUT, "reports", "index.json")
    try:
        idx = json.load(open(ip))
    except Exception:
        idx = []
    idx = [x for x in idx if x.get("date") != today]
    idx.insert(0, {"date": today, "label": rep["dateLabel"], "intro": rep["intro"]})
    write(os.path.join("reports", "index.json"), idx[:60])
    print("wrote backup report for", today)


def write(name, obj):
    p = os.path.join(OUT, name)
    tmp = p + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, p)
    print(f"wrote {name}: {os.path.getsize(p)//1024} KB")

if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    what = sys.argv[1:] or ["news", "podcasts"]
    if "news" in what:
        n = build_news()
        if sum(len(v) for v in n["items"].values()) > 20:
            write("news.json", n)
        else:
            print("too few news items; keeping old file", file=sys.stderr)
        sp = build_sports()
        if any(sp.get(k) for k in SPORT_FEEDS):
            write("sports.json", sp)
        try:
            maybe_backup_report()
        except Exception as ex:
            print("backup report skipped:", ex)
    if "podcasts" in what:
        p = build_podcasts()
        if len(p["shows"]) > 50:
            write("podcasts.json", p)
        else:
            print("too few shows; keeping old file", file=sys.stderr)
