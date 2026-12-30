#!/usr/bin/env python3
"""
lms-tools — small local HTTP service exposing LMS (favourites, music library, podcasts, YouTube)
as short JSON answers for the Home Assistant voice assistant tools.

No dependencies: Python 3 standard library only (Debian 12: python3.11).
Listens by default on 127.0.0.1:8765 (the Pi itself only).

Routes (GET, query-string parameters) — assistant-facing, intent-level:
  /play?what=&player=&episode=      play anything: station, album, podcast/YouTube episode, or an
                                     immediate YouTube search/link if nothing else matches
  /find?query=&scope=&kind=&show=   search/browse. scope = auto|stations|music|followed|internet.
                                     kind (scope=music only) = albums|artists|composers|genres.
                                     show (scope=followed only) = restrict to one followed show.
  /my_library?what=&kind=           what = followed|new|unheard ; kind = all|podcast|youtube
  /follow?what=&kind=&source=       subscribe to a podcast or YouTube entry
  /unfollow?what=&kind=&confirm=    unsubscribe ; call again with confirm=true to actually remove
  /play?history_id=&player=         replay one exact entry returned by /recent
  /recent?when=&kind=&show=&player=&limit=&resume=   what was played, where, when.
                                     resume=true: play it again straight away (or ask which one). when = French words
                                     (« avant-hier », « hier soir », « lundi matin »...) or YYYY-MM-DD
  /transport?line=&mode=&destination=&day=&depart_after=&arrive_by=&in_minutes=
                                     next trams and buses at the household's stop. Times are HH:MM and
                                     day is today|tomorrow|monday..sunday: the model does the French.

Infrastructure routes (not assistant tools):
  /health, /players
  /yt/menu                          adds the LMS "YouTube" favourite (one-time setup)
  /yt/menu.opml /yt/show.opml /yt/audio   menus and audio for the players (reachable from the LAN)
"""
import datetime
import difflib
import email.utils
import html
import json
import os
import re
import socket
import subprocess
import sys
import time
import threading
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape as xesc
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from zoneinfo import ZoneInfo

# ---------------------------------------------------------------- configuration
LMS_URL = os.environ.get("LMS_URL", "http://127.0.0.1:9000/jsonrpc.js")
LISTEN = os.environ.get("LISTEN", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8765"))
DEFAULT_PLAYER = os.environ.get("DEFAULT_PLAYER", "Radio")
STATE_DIR = os.environ.get("STATE_DIRECTORY") or os.path.expanduser("~/.local/state/lms-tools")
LMS_PODCAST_PREFS = os.environ.get(
    "LMS_PODCAST_PREFS", "/var/lib/squeezeboxserver/prefs/plugin/podcast.prefs")
COUNTRY = os.environ.get("PODCAST_COUNTRY", "FR")
# Relay for episode URLs LMS can't read directly (e.g. Radio France, 426 error).
# Template with {url} (raw) or {url_q} (encoded). Empty = no relay.
PODRELAY_TEMPLATE = os.environ.get("PODRELAY_TEMPLATE", "")
# Radio France feeds read through podrelay (which rewrites episodes for LMS). Empty = disabled.
PODRELAY_FEED = os.environ.get("PODRELAY_FEED", "http://127.0.0.1:9080/feed?url={url}")
PODRELAY_HOSTS = [h.strip() for h in os.environ.get("PODRELAY_HOSTS", "radiofrance").split(",") if h.strip()]
UA = "lms-tools/1.0"
# Address under which players reach this service (YouTube episodes). LISTEN=0.0.0.0 for the LAN.
PUBLIC_HOST = os.environ.get("PUBLIC_HOST", "127.0.0.1")
YTDLP = os.environ.get("YTDLP", "yt-dlp")
FFMPEG = os.environ.get("FFMPEG", "ffmpeg")
YT_SHOWS = os.path.join(STATE_DIR, "youtube.json")
YT_DEFAULT = [{"name": "Énigmes et aventures", "source": "Enigmes et aventures pièces policières",
               "filter": "Enigmes et aventures"}]
OWN_PODCASTS = os.path.join(STATE_DIR, "podcasts.json")
HISTORY_FILE = os.path.join(STATE_DIR, "history.json")
HISTORY_DAYS = 90
LMS_CLI_PORT = int(os.environ.get("LMS_CLI_PORT", "9090"))  # LMS playback notifications
PING_SEC = 30          # how often the position of what's playing is read
SAVE_SEC = 60          # how often it is written to disk (SD card)
FALSE_START_SEC = 120  # shorter plays are ignored in answers
RESUME_BACK_SEC = 15   # a podcast resumes a little before the saved position
NEARLY_DONE_SEC = 120  # less than this left: finished, start again from the beginning
SEEN_FILE = os.path.join(STATE_DIR, "seen.json")
HEARD_FILE = os.path.join(STATE_DIR, "heard.json")
TRANSPORT_SETTINGS = os.path.join(STATE_DIR, "transport.json")  # private: the household's stop and lines
TIMETABLE_FILE = os.path.join(STATE_DIR, "timetable.json")
TIMETABLE_CHECK_SEC = 3600
# STIB live waiting times, address published for use without an account (100 requests a day)
LIVE_URL = os.environ.get("STIB_API", "https://api-management-discovery-production.azure-api.net/api") \
    + "/datasets/stibmivb/rt/WaitingTimes"
LIVE_KEEP_SEC = 30
BRUSSELS = ZoneInfo("Europe/Brussels")
NIGHT_END = 4  # a STIB day ends around here, not at midnight
TRANSPORT_DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
TRANSPORT_MODES = {"tram": "tram", "bus": "bus", "metro": "métro"}
LMS_PODCAST_PAGE = LMS_URL.rsplit("/", 1)[0] + "/settings/server/plugins/Podcast/settings/basic.html"

_lock = threading.Lock()
_live_cache = {}  # {platforms: (when, rows)}
_last_search = []  # unified /find(scope=internet) results: [{"n","kind","name",...}]


class UserError(Exception):
    """Error to return as-is to the assistant (French message, spoken to the household)."""


# ---------------------------------------------------------------- utilities
def http_get(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def lms(cmd, player=""):
    body = json.dumps({"id": 1, "method": "slim.request", "params": [player, cmd]}).encode()
    req = urllib.request.Request(LMS_URL, data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r).get("result") or {}
    except OSError as e:
        raise UserError(f"LMS ne répond pas ({e}).")


def norm(s):
    s = unicodedata.normalize("NFKD", str(s or ""))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def find(query, items, key="name"):
    """Closest item in one list (tolerates accents, case, transcription mistakes)."""
    q = norm(query)
    if not q or not items:
        return None
    names = [norm(i.get(key)) for i in items]
    for item, n in zip(items, names):
        if n == q:
            return item
    hits = [item for item, n in zip(items, names) if n and (q in n or n in q)]
    if hits:
        return min(hits, key=lambda i: len(str(i.get(key))))
    best = difflib.get_close_matches(q, names, n=1, cutoff=0.6)
    return items[names.index(best[0])] if best else None


def closest(query, items, key="name"):
    """Best fuzzy match within one list, with a 0..1 score (1.0 = exact, accent/case-insensitive)."""
    q = norm(query)
    if not q or not items:
        return None, 0.0
    best_item, best_score = None, 0.0
    for item in items:
        n = norm(item.get(key))
        if not n:
            continue
        if n == q:
            return item, 1.0
        score = difflib.SequenceMatcher(None, q, n).ratio()
        if q in n or n in q:
            score = max(score, 0.85)
        if score > best_score:
            best_item, best_score = item, score
    return best_item, best_score


def resolve(query, sources):
    """Cross-source resolver: sources = [(source_name, items, key), ...], tried in the given order.
    Returns {"match": {"source","name","item","score"} or None, "alternatives": [...], "confidence":
    "exact"|"fuzzy"|"none"}. An exact match found in exactly one source wins outright; a fuzzy match
    only wins outright if it's clearly ahead of the runner-up, otherwise both surface as alternatives
    so the caller can ask one clarifying question instead of guessing."""
    candidates = []
    for source_name, items, key in sources:
        item, score = closest(query, items, key)
        if item and score > 0:
            candidates.append({"source": source_name, "name": item.get(key), "item": item, "score": score})
    if not candidates:
        return {"match": None, "alternatives": [], "confidence": "none"}
    candidates.sort(key=lambda c: c["score"], reverse=True)
    top = candidates[0]
    if top["score"] >= 0.999:
        exact = [c for c in candidates if c["score"] >= 0.999]
        if len(exact) == 1:
            return {"match": top, "alternatives": [], "confidence": "exact"}
        return {"match": None, "alternatives": exact[:3], "confidence": "none"}
    if top["score"] < 0.55:
        return {"match": None, "alternatives": [], "confidence": "none"}
    runner_up = candidates[1] if len(candidates) > 1 else None
    if runner_up and top["score"] - runner_up["score"] < 0.12:
        return {"match": top, "alternatives": candidates[1:3], "confidence": "fuzzy"}
    return {"match": top, "alternatives": [], "confidence": "fuzzy"}


def text(s, limit=300):
    """Short plain text (no HTML) for voice answers."""
    s = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", str(s or "")))).strip()
    return s if len(s) <= limit else s[:limit].rsplit(" ", 1)[0] + "…"


def names_list(items, key="name", limit=15):
    return ", ".join(str(i.get(key)) for i in items[:limit])


def _load_json(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def _save_json(path, obj):
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _say_playing(name, player):
    if norm(player) == norm(DEFAULT_PLAYER):
        return f"Je mets {name}."
    return f"Je mets {name} sur {player}."


def _now():
    """Local time (replaced in tests)."""
    return datetime.datetime.now()


def _history_locked():
    """Full history, oldest first; call with _lock held. Entries from before IDs existed get one."""
    hist = _load_json(HISTORY_FILE, [])
    if any("id" not in h for h in hist):
        last = max((h.get("id", 0) for h in hist), default=0)
        for h in hist:
            if "id" not in h:
                last += 1
                h["id"] = last
        _save_json(HISTORY_FILE, hist)
    return hist


def _history():
    with _lock:
        return _history_locked()


def _log_play(kind, name, player, show=None, url=None, origin="assistant"):
    now = _now().timestamp()
    with _lock:
        hist = _history_locked()
        # The newest ID is always in the file (the new entry is never pruned), so IDs aren't reused.
        entry = {"id": max((h["id"] for h in hist), default=0) + 1, "at": now, "kind": kind,
                 "name": name, "show": show, "url": url, "player": player, "origin": origin}
        hist.append(entry)
        _save_json(HISTORY_FILE, [h for h in hist if h["at"] >= now - HISTORY_DAYS * 86400])
    return entry


def _update_entry(entry_id, **fields):
    with _lock:
        hist = _history_locked()
        for h in hist:
            if h["id"] == entry_id:
                h.update(fields)
                _save_json(HISTORY_FILE, hist)
                return


def _media_key(url):
    """Same key for the same item, however it was started (Radio menu, podrelay, YouTube link)."""
    u = re.sub(r"^podcast://", "", url or "")
    m = re.search(r"/yt/audio\?id=([\w-]{11})", u)
    vid = m.group(1) if m else video_id(u) if "youtu" in u else None
    if vid:
        return f"yt:{vid}"
    m = re.match(r"https?://[^/]+/audio\?url=(.+)$", u)
    return urllib.parse.unquote(m.group(1)) if m else u


def _mark_heard(kind, show, episode_id):
    if not episode_id:
        return
    with _lock:
        heard = _load_json(HEARD_FILE, {})
        key = f"{kind}:{slug(show)}"
        ids = list(dict.fromkeys(heard.get(key, []) + [episode_id]))
        heard[key] = ids[-200:]
        _save_json(HEARD_FILE, heard)


# ---------------------------------------------------------------- players
def players():
    res = lms(["players", 0, 50])
    return [{"name": p.get("name"), "id": p.get("playerid"), "connected": bool(int(p.get("connected", 0) or 0))}
            for p in res.get("players_loop", [])]


def get_player(name, wake=True):
    ps = players()
    p = find(name or DEFAULT_PLAYER, ps)
    if not p:
        raise UserError(f"Lecteur « {name or DEFAULT_PLAYER} » inconnu. Lecteurs : {names_list(ps)}.")
    if not p["connected"]:
        raise UserError(f"Le lecteur {p['name']} n'est pas connecté à LMS (appareil éteint ou hors réseau).")
    if wake:
        lms(["power", 1], p["id"])
    return p


# ---------------------------------------------------------------- stations (presets + favourites)
def favorites(item_id=None, depth=0):
    cmd = ["favorites", "items", 0, 200, "want_url:1"]
    if item_id:
        cmd.append(f"item_id:{item_id}")
    out = []
    for it in lms(cmd).get("loop_loop", []):
        if f":{PORT}/yt/" in str(it.get("url") or ""):
            continue  # the "YouTube" favourite is a menu, not a station
        audio = bool(int(it.get("isaudio", 0) or 0))
        folder = bool(int(it.get("hasitems", 0) or 0))
        if folder and not audio and depth < 2:
            out += favorites(it.get("id"), depth + 1)
        elif audio or it.get("url"):
            out.append({"name": it.get("name"), "id": it.get("id")})
    return out


def clean_name(s):
    return re.sub(r"\s*\((aac|mp3|hifi|hd|flac|lo|midfi)\)\s*$", "", str(s or ""), flags=re.I).strip()


def presets():
    """Player presets (buttons 1-6), e.g. on the Squeezebox Radio. Stored in player preferences."""
    out, seen = [], set()
    for pl in players():
        arr = lms(["playerpref", "presets", "?"], pl["id"]).get("_p2") or []
        for i, x in enumerate(arr if isinstance(arr, list) else [], 1):
            url = (x or {}).get("URL")
            if url and url not in seen:
                seen.add(url)
                out.append({"name": clean_name(x.get("text")) or url, "url": url, "preset": i})
    return out


def stations():
    """Player presets + LMS favourites, deduplicated by name."""
    out = presets()
    names = {norm(s["name"]) for s in out}
    for f in favorites():
        if norm(f["name"]) not in names:
            out.append(f)
    return out


def _play_station(f, player_name):
    pl = get_player(player_name)
    if f.get("url"):
        lms(["playlist", "play", f["url"], f["name"]], pl["id"])
    else:
        lms(["favorites", "playlist", "play", f"item_id:{f['id']}"], pl["id"])
    _log_play("station", f["name"], pl["name"], url=f.get("url"))
    return {"say": _say_playing(f["name"], pl["name"]), "playing": f["name"], "player": pl["name"], "source": "station"}


def _find_stations(query):
    st = stations()
    if query:
        hit, score = closest(query, st)
        st = [hit] if hit and score >= 0.55 else []
    names = [s["name"] for s in st]
    say = f"Tes stations : {', '.join(names[:15])}." if names else "Je ne trouve pas de station correspondante."
    return {"say": say, "results": [{"name": n} for n in names], "count": len(names)}


# ---------------------------------------------------------------- music
def lookup(kind, name, extra=()):
    """kind = artists | genres -> closest {'name','id'}."""
    key = "artist" if kind == "artists" else "genre"

    def fetch(cmd):
        return [{"name": x.get(key), "id": x.get("id")} for x in lms(cmd).get(f"{kind}_loop", [])]

    items = fetch([kind, 0, 50, f"search:{name}", *extra])
    hit = find(name, items) or (items[0] if len(items) == 1 else None)
    if not hit:
        all_items = fetch([kind, 0, 1000, *extra])
        hit = find(name, all_items)
    if not hit:
        label = "Artiste" if kind == "artists" else "Genre"
        raise UserError(f"{label} « {name} » introuvable dans la bibliothèque.")
    return hit


def albums(artist=None, composer=None, genre=None, q=None):
    cmd = ["albums", 0, 1000, "tags:laySj", "sort:artistalbum"]
    if composer:
        c = lookup("artists", composer, ["role_id:COMPOSER"])
        cmd += [f"artist_id:{c['id']}", "role_id:COMPOSER"]
    elif artist:
        a = lookup("artists", artist)
        cmd.append(f"artist_id:{a['id']}")
    if genre:
        g = lookup("genres", genre)
        cmd.append(f"genre_id:{g['id']}")
    if q:
        cmd.append(f"search:{q}")
    out = []
    for a in lms(cmd).get("albums_loop", []):
        year = a.get("year")
        out.append({"album": a.get("album"), "artist": a.get("artist"),
                    "year": year if year not in (None, "", 0, "0") else None, "id": a.get("id")})
    return out


def _album_candidates():
    return [{**a, "_label": f"{a['album']} {a['artist']}"} for a in albums()]


def _play_album(a, player_name):
    pl = get_player(player_name)
    lms(["playlistcontrol", "cmd:load", f"album_id:{a['id']}"], pl["id"])
    _log_play("music", a["album"], pl["name"], show=a["artist"], url=f"album:{a['id']}")
    return {"say": _say_playing(a["album"], pl["name"]), "playing": a["album"], "artist": a["artist"],
            "player": pl["name"], "source": "music"}


def _find_music(query, kind):
    if kind in ("artists", "composers"):
        cmd = ["artists", 0, 1000]
        if kind == "composers":
            cmd.append("role_id:COMPOSER")
        names = [x.get("artist") for x in lms(cmd).get("artists_loop", [])]
        if query:
            names = [n for n in names if norm(query) in norm(n)]
        label = "compositeurs" if kind == "composers" else "artistes"
        say = f"Tes {label} : {', '.join(names[:15])}." if names else f"Aucun·e {label[:-1]} trouvé·e."
        return {"say": say, "results": [{"name": n} for n in names], "count": len(names)}
    if kind == "genres":
        names = [x.get("genre") for x in lms(["genres", 0, 500]).get("genres_loop", [])]
        if query:
            names = [n for n in names if norm(query) in norm(n)]
        say = f"Tes genres : {', '.join(names[:15])}." if names else "Aucun genre trouvé."
        return {"say": say, "results": [{"name": n} for n in names], "count": len(names)}
    al = albums(q=query) if query else albums()
    if query and not al:
        for kw in ("artist", "genre", "composer"):
            try:
                al = albums(**{kw: query})
            except UserError:
                continue
            if al:
                break
    say = (f"{len(al)} album(s) trouvé(s) : {', '.join(a['album'] for a in al[:10])}."
           if al else "Aucun album trouvé.")
    return {"say": say, "results": al, "count": len(al)}


# ---------------------------------------------------------------- podcasts
def lms_feeds():
    """Subscriptions of the LMS Podcasts plugin (read-only, from the preferences file)."""
    try:
        with open(LMS_PODCAST_PREFS, encoding="utf-8") as fh:
            txt = fh.read()
    except OSError:
        return []
    m = re.search(r"^feeds:[ \t]*\n((?:[ \t-].*(?:\n|$))*)", txt, re.M)
    if not m:
        return []
    feeds, cur = [], {}
    for line in m.group(1).splitlines():
        s = line.strip()
        if s.startswith("-"):
            if cur.get("feed"):
                feeds.append(cur)
            cur, s = {}, s[1:].strip()
            if not s:
                continue
        k, _, v = s.partition(":")
        v = v.strip()
        if len(v) > 1 and v[0] == v[-1] and v[0] in "'\"":
            v = v[1:-1].replace("''", "'")
        if k.strip() == "name":
            cur["name"] = v
        elif k.strip() == "value":
            cur["feed"] = v
    if cur.get("feed"):
        feeds.append(cur)
    return feeds


class _FormFields(HTMLParser):
    """Collects the fields (and current values) of the LMS settings form."""

    def __init__(self):
        super().__init__()
        self.fields, self._select, self._options, self._in_form = [], None, [], False
        self.deletes, self._row = [], []   # (value, row text) of the "delete" checkboxes

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "tr":
            self._row = []
        for k in ("href", "value", "title"):
            if a.get(k) and tag in ("a", "input"):
                self._row.append(a[k])
        if tag == "input" and a.get("name") == "delete":
            self.deletes.append([a.get("value", ""), self._row])
        if tag == "form" and a.get("id") == "settingsForm":
            self._in_form = True
        if not self._in_form or not a.get("name"):
            if tag == "option" and self._select is not None:
                self._options.append((a.get("value", ""), "selected" in a))
            return
        if tag == "input":
            t = (a.get("type") or "text").lower()
            if t in ("submit", "button", "image", "reset", "file"):
                return
            if t in ("checkbox", "radio") and "checked" not in a:
                return
            self.fields.append((a["name"], a.get("value") or ""))
        elif tag == "select":
            self._select, self._options = a["name"], []
        elif tag == "textarea":
            self.fields.append((a["name"], ""))

    def handle_data(self, data):
        if data.strip():
            self._row.append(data.strip())

    def handle_endtag(self, tag):
        if tag == "select" and self._select is not None:
            chosen = [v for v, sel in self._options if sel] or [v for v, _ in self._options[:1]]
            self.fields += [(self._select, v) for v in chosen]
            self._select = None
        elif tag == "form":
            self._in_form = False


def lms_add_feed(feed):
    """Adds a feed to the LMS Podcasts plugin, like its settings-page form would (resubmitting all
    current settings as-is). Radio France goes through podrelay."""
    url = feed_url(feed)
    try:
        page = http_get(LMS_PODCAST_PAGE).decode("utf-8", "replace")
        form = _FormFields()
        form.feed(page)
        fields = [(k, v) for k, v in form.fields if k not in ("newfeed", "delete", "saveSettings")]
        fields += [("newfeed", url), ("saveSettings", "1")]
        req = urllib.request.Request(LMS_PODCAST_PAGE, data=urllib.parse.urlencode(fields).encode(),
                                     headers={"User-Agent": UA,
                                              "Content-Type": "application/x-www-form-urlencoded"})
        with urllib.request.urlopen(req, timeout=60):
            pass
        check = html.unescape(http_get(LMS_PODCAST_PAGE).decode("utf-8", "replace"))
    except OSError as e:
        raise UserError(f"LMS n'a pas accepté le podcast ({e}).")
    if url not in check and feed not in check:
        raise UserError("LMS n'a pas enregistré le podcast (flux refusé par LMS ?).")
    return url


def lms_remove_feed(feed, name):
    """Removes a feed from the LMS Podcasts plugin by checking ITS "delete" box (identified by its
    row text: address or name). Refuses on the slightest ambiguity."""
    page = http_get(LMS_PODCAST_PAGE).decode("utf-8", "replace")
    form = _FormFields()
    form.feed(page)
    rows = [(v, norm(" ".join(r))) for v, r in form.deletes]
    by_url = [v for v, txt in rows if norm(feed) in txt or norm(feed_url(feed)) in txt]
    hits = by_url or [v for v, txt in rows if norm(name) and norm(name) in txt]
    if len(hits) != 1:
        raise UserError("Je ne parviens pas à repérer ce podcast sans ambiguïté dans LMS ; "
                        "retirez-le depuis Paramètres > Avancé > Podcasts.")
    fields = [(k, v) for k, v in form.fields if k not in ("newfeed", "delete", "saveSettings")]
    fields += [("delete", hits[0]), ("saveSettings", "1")]
    req = urllib.request.Request(LMS_PODCAST_PAGE, data=urllib.parse.urlencode(fields).encode(),
                                 headers={"User-Agent": UA, "Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=60):
        pass
    check = html.unescape(http_get(LMS_PODCAST_PAGE).decode("utf-8", "replace"))
    if feed in check or feed_url(feed) in check:
        raise UserError("LMS n'a pas retiré le podcast.")


def migrate_own_feeds():
    """Moves podcasts added by an older version (local list) into LMS."""
    own = own_feeds()
    if not own:
        return
    in_lms = {unrelay(f["feed"]) for f in lms_feeds()}
    left = []
    for f in own:
        try:
            if unrelay(f["feed"]) not in in_lms:
                lms_add_feed(f["feed"])
            print(f"migrated to LMS: {f.get('name')}", flush=True)
        except (UserError, OSError) as e:
            print(f"migration failed for {f.get('name')}: {e}", flush=True)
            left.append(f)
    save_own(left)


def own_feeds():
    try:
        with open(OWN_PODCASTS, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return []


def save_own(feeds):
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = OWN_PODCASTS + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(feeds, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, OWN_PODCASTS)


def all_podcasts():
    seen, out = set(), []
    for f in lms_feeds() + own_feeds():
        u = unrelay(f.get("feed"))
        if u and u not in seen:
            seen.add(u)
            out.append({"name": f.get("name") or urllib.parse.urlparse(u).netloc, "feed": u})
    return out


def parse_feed(feed):
    try:
        root = ET.fromstring(http_get(feed_url(feed)))
    except (OSError, ET.ParseError) as e:
        raise UserError(f"Flux du podcast illisible ({e}).")
    ch = root.find("channel")
    if ch is None:
        raise UserError("Ce flux n'est pas un flux RSS de podcast.")
    ns = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"
    eps = []
    for it in ch.findall("item"):
        enc = it.find("enclosure")
        url = enc.get("url") if enc is not None else None
        if not url:
            continue
        raw = it.findtext("pubDate") or ""
        try:
            dt = email.utils.parsedate_to_datetime(raw)
        except (TypeError, ValueError):
            dt = None
        eps.append({"title": (it.findtext("title") or "").strip(), "dt": dt, "url": url,
                    "id": it.findtext("guid") or url,
                    "desc": text(it.findtext("description") or it.findtext(ns + "summary"))})
    eps.sort(key=lambda e: e["dt"].timestamp() if e["dt"] else 0, reverse=True)
    for i, e in enumerate(eps, 1):
        e["n"] = i
        e["date"] = e["dt"].strftime("%Y-%m-%d") if e["dt"] else None
    return (ch.findtext("title") or "").strip(), eps


def feed_info(feed):
    ns = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"
    root = ET.fromstring(http_get(feed_url(feed)))
    ch = root.find("channel")
    return {"author": text(ch.findtext(ns + "author")) if ch is not None else None,
            "description": text((ch.findtext("description") or ch.findtext(ns + "summary")) if ch is not None else "", 600)}


def get_podcast(name):
    pods = all_podcasts()
    if not pods:
        raise UserError("Aucun podcast suivi pour l'instant.")
    pod = find(name, pods)
    if not pod:
        raise UserError(f"Podcast « {name} » introuvable. Podcasts suivis : {names_list(pods)}.")
    return pod


def feed_url(feed):
    """URL to actually read a feed from: through podrelay for Radio France, as-is otherwise."""
    if PODRELAY_FEED and any(h in urllib.parse.urlparse(feed).netloc for h in PODRELAY_HOSTS):
        return PODRELAY_FEED.format(url=feed, url_q=urllib.parse.quote(feed, safe=""))
    return feed


def unrelay(feed):
    """Original feed address, even when stored in its podrelay form."""
    m = re.match(r"https?://(?:127\.0\.0\.1|localhost)(?::\d+)?/feed\?url=(.+)$", feed or "")
    return urllib.parse.unquote(m.group(1)) if m else feed


def relay(url):
    if PODRELAY_TEMPLATE and any(h in urllib.parse.urlparse(url).netloc for h in PODRELAY_HOSTS):
        return PODRELAY_TEMPLATE.format(url=url, url_q=urllib.parse.quote(url, safe=""))
    return url


def _play_podcast_episode(pod, episode_sel, player_name):
    _, eps = parse_feed(pod["feed"])
    if not eps:
        raise UserError(f"Aucun épisode trouvé pour {pod['name']}.")
    sel = (episode_sel or "1").strip()
    ep = (eps[int(sel) - 1] if sel.isdigit() and 1 <= int(sel) <= len(eps)
          else (None if sel.isdigit() else find(sel, eps, key="title")))
    if not ep:
        raise UserError(f"Épisode « {sel} » introuvable pour {pod['name']}.")
    pl = get_player(player_name)
    _jumps.pop(pl["id"], None)
    lms(["playlist", "play", relay(ep["url"]), ep["title"]], pl["id"])
    _mark_heard("podcast", pod["name"], ep["id"])
    _log_play("podcast", ep["title"], pl["name"], show=pod["name"], url=ep["url"])
    return {"say": _say_playing(ep["title"], pl["name"]), "playing": ep["title"], "date": ep["date"],
            "show": pod["name"], "player": pl["name"], "source": "podcast"}


def fyyd_search(title):
    """fyyd.de directory: provides the RSS feed address (sometimes missing from the Apple directory)."""
    url = "https://api.fyyd.de/0.2/search/podcast?" + urllib.parse.urlencode({"title": title, "count": 10})
    try:
        data = json.loads(http_get(url)).get("data") or []
    except (OSError, ValueError):
        return []
    return [{"name": d.get("title"), "author": d.get("author"), "feed": d.get("xmlURL")}
            for d in data if d.get("title") and d.get("xmlURL")]


def _podcast_search_raw(q):
    url = "https://itunes.apple.com/search?" + urllib.parse.urlencode(
        {"media": "podcast", "entity": "podcast", "country": COUNTRY, "limit": 8, "term": q})
    try:
        data = json.loads(http_get(url))
    except (OSError, ValueError) as e:
        raise UserError(f"Recherche impossible ({e}).")
    # Apple doesn't always provide the feed address (e.g. Radio France); resolved lazily when followed.
    res = [{"name": r.get("collectionName"), "author": r.get("artistName"), "feed": r.get("feedUrl")}
           for r in data.get("results", []) if r.get("collectionName")]
    if not res:
        res = [{"name": f["name"], "author": f.get("author"), "feed": f["feed"]} for f in fyyd_search(q)[:8]]
    return res


RF_STATIONS = {"france culture": "franceculture", "france inter": "franceinter",
               "france musique": "francemusique", "fip": "fip", "franceinfo": "franceinfo",
               "france info": "franceinfo", "mouv": "mouv"}


def radiofrance_feed(name, author):
    """Feed of a Radio France podcast, read from its radiofrance.fr/<station>/podcasts/<name> page."""
    a = norm(author)
    rf_stations = [v for k, v in RF_STATIONS.items() if k in a]
    if not rf_stations and "radio france" in a:
        rf_stations = list(dict.fromkeys(RF_STATIONS.values()))
    slug_ = norm(name).replace(" ", "-")
    for st in rf_stations:
        url = f"https://www.radiofrance.fr/{st}/podcasts/{slug_}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=20) as r:
                page = r.read().decode("utf-8", "replace")
        except OSError:
            continue
        m = re.search(r"https://radiofrance-podcast\.net/[^\"<>\s]+\.xml", page)
        if m:
            return m.group(0)
    return None


def resolve_feed(hit):
    """RSS feed address: Apple, else the fyyd directory, else the Radio France page."""
    if hit.get("feed"):
        return hit["feed"]
    f = find(hit["name"], fyyd_search(hit["name"]))
    feed = f["feed"] if f else radiofrance_feed(hit["name"], hit.get("author"))
    if not feed:
        raise UserError(f"Impossible de trouver le flux RSS de « {hit['name']} ». "
                        "Donnez-moi l'adresse du flux pour l'ajouter directement.")
    hit["feed"] = feed
    return feed


def _find_followed(query, show):
    q = norm(query)
    shows = []
    if show:
        pod, yts = find(show, all_podcasts()), find(show, yt_shows())
        if pod:
            shows.append(("podcast", pod))
        if yts:
            shows.append(("youtube", yts))
        if not shows:
            raise UserError(f"« {show} » n'est pas une émission suivie (ni podcast, ni YouTube).")
    else:
        shows = [("podcast", s) for s in all_podcasts()] + [("youtube", s) for s in yt_shows()]
    results = []
    for kind, sh in shows:
        try:
            eps = _episodes_for(kind, sh, 30)
        except UserError:
            continue
        for e in eps:
            haystack = norm(e["title"]) + " " + norm(e.get("desc") or "")
            if not q or q in haystack:
                results.append({"show": sh["name"], "kind": kind, "n": e["n"], "title": e["title"], "date": e["date"]})
    detail = {}
    if show and shows and shows[0][0] == "podcast":
        try:
            detail = feed_info(shows[0][1]["feed"])
        except (UserError, ET.ParseError):
            pass
    if not results:
        return {"say": "Je ne trouve rien dans ce que tu suis.", "results": [], "count": 0, **detail}
    names = ", ".join(f"{r['title']} ({r['show']})" for r in results[:5])
    return {"say": f"J'ai trouvé : {names}.", "results": results, "count": len(results), **detail}


def _episodes_for(kind, sh, limit):
    if kind == "podcast":
        _, eps = parse_feed(sh["feed"])
        return eps[:limit]
    eps = yt_episodes(sh)
    return [{"n": e["n"], "title": e["title"], "date": None, "desc": None, "id": e["id"]} for e in eps[:limit]]


def r_my_library(p):
    what = (p.get("what") or "followed").strip().lower()
    kind = (p.get("kind") or "all").strip().lower()
    if what == "followed":
        return _my_library_followed(kind)
    if what == "new":
        return _my_library_new(kind)
    if what == "unheard":
        return _my_library_unheard(kind)
    raise UserError("« what » doit être followed, new ou unheard.")


def _my_library_followed(kind):
    names = ([] if kind == "youtube" else [p["name"] for p in all_podcasts()]) + \
            ([] if kind == "podcast" else [s["name"] for s in yt_shows()])
    say = f"Tu suis {len(names)} émission(s) : {', '.join(names[:15])}." if names else "Tu ne suis rien pour l'instant."
    return {"say": say, "followed": names, "count": len(names)}


def _my_library_new(kind):
    seen = _load_json(SEEN_FILE, {})
    new_items = []
    for pod in ([] if kind == "youtube" else all_podcasts()):
        key = f"podcast:{slug(pod['name'])}"
        try:
            _, eps = parse_feed(pod["feed"])
        except UserError:
            continue
        known = set(seen.get(key, []))
        new_items += [{"show": pod["name"], "title": e["title"], "date": e["date"]}
                      for e in eps[:10] if e["id"] not in known]
        seen[key] = [e["id"] for e in eps[:30]]
    for sh in ([] if kind == "podcast" else yt_shows()):
        key = f"youtube:{slug(sh['name'])}"
        try:
            eps = yt_episodes(sh)
        except UserError:
            continue
        known = set(seen.get(key, []))
        new_items += [{"show": sh["name"], "title": e["title"], "date": None}
                      for e in eps[:10] if e["id"] not in known]
        seen[key] = [e["id"] for e in eps[:30]]
    with _lock:
        _save_json(SEEN_FILE, seen)
    if not new_items:
        return {"say": "Rien de nouveau depuis la dernière fois.", "new": []}
    names = ", ".join(f"{i['title']} ({i['show']})" for i in new_items[:5])
    return {"say": f"Il y a du nouveau : {names}.", "new": new_items}


def _my_library_unheard(kind):
    heard = _load_json(HEARD_FILE, {})
    items = []
    for pod in ([] if kind == "youtube" else all_podcasts()):
        known = set(heard.get(f"podcast:{slug(pod['name'])}", []))
        try:
            _, eps = parse_feed(pod["feed"])
        except UserError:
            continue
        items += [{"show": pod["name"], "title": e["title"], "date": e["date"]}
                  for e in eps[:10] if e["id"] not in known]
    for sh in ([] if kind == "podcast" else yt_shows()):
        known = set(heard.get(f"youtube:{slug(sh['name'])}", []))
        try:
            eps = yt_episodes(sh)
        except UserError:
            continue
        items += [{"show": sh["name"], "title": e["title"], "date": None}
                  for e in eps[:10] if e["id"] not in known]
    if not items:
        return {"say": "Tu as tout écouté.", "unheard": []}
    names = ", ".join(f"{i['title']} ({i['show']})" for i in items[:5])
    return {"say": f"Pas encore écouté : {names}.", "unheard": items}


# ---------------------------------------------------------------- listening history
# A day runs from 2:00 to 2:00, so listening after midnight belongs to the evening before.
DAY_START = 2
# Parts of the day overlap on purpose: 13:00 is both morning and afternoon (docs/history-design.md).
DAY_PARTS = {"matin": (5, 14), "matinee": (5, 14), "apres midi": (12, 20), "soir": (18, 26), "soiree": (18, 26)}
WEEKDAYS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre",
          "octobre", "novembre", "décembre"]
NUMBERS = ["zéro", "un", "deux", "trois", "quatre", "cinq", "six", "sept", "huit", "neuf", "dix"]
KINDS = {"podcast": "podcast", "podcasts": "podcast", "music": "music", "musique": "music", "album": "music",
         "albums": "music", "station": "station", "stations": "station", "radio": "station", "youtube": "youtube"}


def _listening_day(dt):
    return (dt - datetime.timedelta(hours=DAY_START)).date()


def _parse_when(when, now):
    """« avant-hier », « lundi matin », « 2026-12-28 soir »... -> ([days], part or None); None if unclear."""
    w = norm(when)
    m = re.search(r"\b(matin|matinee|apres midi|soir|soiree)\b", w)
    part = m.group(1) if m else None
    if m:
        w = w[:m.start()] + " " + w[m.end():]
    w = " ".join(x for x in w.split() if x not in ("le", "la", "l", "au", "dans", "en", "du", "de", "dernier", "passe"))
    today = _listening_day(now)

    def ago(n):
        return [today - datetime.timedelta(days=n)], part

    if w in ("aujourd hui", "ce jour", "tout a heure") or (part and w in ("", "ce", "cet", "cette")):
        return ago(0)
    if w == "hier":
        return ago(1)
    if w == "avant hier":
        return ago(2)
    m = re.fullmatch(r"il y a (\w+) jours?", w)
    if m:
        words = [norm(n) for n in NUMBERS]
        n = int(m.group(1)) if m.group(1).isdigit() else words.index(m.group(1)) if m.group(1) in words else None
        return ago(n) if n is not None and n <= 3650 else None
    if w in WEEKDAYS:
        return ago((today.weekday() - WEEKDAYS.index(w)) % 7 or 7)
    monday = today - datetime.timedelta(days=today.weekday())
    if w == "cette semaine":
        return [monday + datetime.timedelta(days=i) for i in range(today.weekday() + 1)], part
    if w in ("semaine derniere", "semaine passee"):
        return [monday + datetime.timedelta(days=i - 7) for i in range(7)], part
    m = re.fullmatch(r"(\d{4}) (\d{1,2}) (\d{1,2})", w)
    if m:
        try:
            return [datetime.date(*map(int, m.groups()))], part
        except ValueError:
            return None
    return None


def _in_period(at, days, part):
    """Compares wall-clock times, so days with a clock change need no special case."""
    dt = datetime.datetime.fromtimestamp(at)
    day = _listening_day(dt)
    if day not in days:
        return False
    if not part:
        return True
    hour = dt.hour + (24 if dt.date() > day else 0)
    start, end = DAY_PARTS[part]
    return start <= hour < end


def _day_part(dt):
    if dt.hour < DAY_START or dt.hour >= 20:
        return "soir"
    if dt.hour < 5:
        return "nuit"
    if dt.hour < 12:
        return "matin"
    if 14 <= dt.hour < 18:
        return "après-midi"
    return "vers midi" if dt.hour == 12 else f"vers {dt.hour} heures"  # overlap between two parts


def _moment(at, now, with_day):
    """Spoken moment: « le matin », « vers 13 heures »; with the day: « hier soir », « lundi vers midi »."""
    dt = datetime.datetime.fromtimestamp(at)
    part, day = _day_part(dt), _listening_day(dt)
    if not with_day:
        return {"nuit": "dans la nuit", "après-midi": "l'après-midi"}.get(
            part, part if part.startswith("vers") else f"le {part}")
    ago = (_listening_day(now) - day).days
    if ago == 0 and part in ("matin", "après-midi", "soir"):
        return {"après-midi": "cet après-midi"}.get(part, f"ce {part}")
    if ago < 7:
        name = {0: "aujourd'hui", 1: "hier", 2: "avant-hier"}.get(ago, WEEKDAYS[day.weekday()])
        return f"{name} dans la nuit" if part == "nuit" else f"{name} {part}"
    return f"le {'1er' if day.day == 1 else day.day} {MONTHS[day.month - 1]}"


def _matches_show(h, query):
    """Every significant word of the query is in the show name or the title, or the show name is close."""
    hay = norm(f"{h.get('show') or ''} {h['name']}")
    words = [w for w in norm(query).split() if len(w) > 2]
    if words and all(w in hay for w in words):
        return True
    return bool(h.get("show")) and closest(query, [{"name": h["show"]}])[1] >= 0.7


def _spoken_entry(h, moment):
    out = f"« {h['name']} »"
    if h.get("show"):
        link = "de l'émission" if h["kind"] in ("podcast", "youtube") else "de"
        out += f", {link} {h['show']}"
    if norm(h["player"]) != norm(DEFAULT_PLAYER):
        out += f", sur {h['player']}"
    return f"{out}, {moment}"


def r_recent(p):
    limit = max(1, min(int(float(p.get("limit") or 10)), 50))
    now = _now()
    when, player, show = ((p.get(k) or "").strip() for k in ("when", "player", "show"))
    # "Resume the podcast from two days ago" in one call: the model often stopped after the first of
    # two (find, then play). The player is then where to play, not a filter.
    resume = norm(p.get("resume")) in ("true", "1", "yes", "on")
    kind = norm(p.get("kind"))
    if kind and kind != "all" and kind not in KINDS:
        return {"say": "Tu parles de podcasts, de musique ou de radio ?", "ask": True, "recent": []}
    hist = [h for h in _history() if h["at"] >= now.timestamp() - HISTORY_DAYS * 86400]
    days = part = None
    if when:
        parsed = _parse_when(when, now)
        if not parsed:
            return {"say": "Tu parles de quel jour ?", "ask": True, "recent": []}
        days, part = parsed
        hist = [h for h in hist if _in_period(h["at"], days, part)]
    if kind in KINDS:
        hist = [h for h in hist if h["kind"] == KINDS[kind]]
    # Listening time is unknown for older entries and until playback has really started: kept.
    hist = [h for h in hist if h.get("listened") is None or h["listened"] >= FALSE_START_SEC]
    if player and not resume:
        hist = [h for h in hist if norm(player) in norm(h.get("player"))]
    if resume and not kind:
        hist = [h for h in hist if h["kind"] != "station"]
    if show:
        hist = [h for h in hist if _matches_show(h, show)]
    latest = {}
    for h in hist:  # oldest first: the latest play of an item replaces the earlier ones
        key = (h["kind"], _media_key(h.get("url")) or norm(h["name"]))
        latest.pop(key, None)
        latest[key] = h
    items = list(latest.values())
    if resume and items and (len(items) == 1 or not (when or show)):
        return _replay(items[-1]["id"], player)  # nothing specified: the last one
    items = items[-(10 if resume else limit):]
    if not when:
        items.reverse()  # "what did I listen to lately": newest first; a given period: in order
    if not items:
        speakable = when and not re.search(r"\d{4}|il y a", when.lower())
        period = f" pour {when}" if speakable else " pour cette période" if when else ""
        return {"say": f"Je n'ai rien noté{period}.", "recent": []}

    spoken = [_spoken_entry(h, _moment(h["at"], now, with_day=not days or len(days) > 1)) for h in items[:3]]
    n = len(items)
    count = NUMBERS[n].capitalize() if n < len(NUMBERS) else str(n)
    if n == 1:
        say = spoken[0]
    elif n <= 3:
        say = f"{count} : {' ; '.join(spoken[:-1])} ; et {spoken[-1]}"
    else:
        say = f"{count}, dont : {' ; '.join(spoken)}"
    say += "."
    if resume:
        say += " Lequel veux-tu ?"
    elif any(h["kind"] != "station" for h in items):
        say += " Tu veux le reprendre ?" if n == 1 else " Tu veux en reprendre un ?"
    return {"say": say, **({"ask": True} if resume else {}), "recent": [
        {"id": h["id"], "name": h["name"], "show": h.get("show"), "kind": h["kind"], "player": h["player"],
         "when": _moment(h["at"], now, with_day=True),
         "time": datetime.datetime.fromtimestamp(h["at"]).strftime("%Y-%m-%d %H:%M")} for h in items]}


def _find_played_episode(h):
    """Address of an entry recorded before addresses were kept: exact title in the followed shows."""
    for sh in all_podcasts() if h["kind"] == "podcast" else yt_shows():
        try:
            eps = parse_feed(sh["feed"])[1] if h["kind"] == "podcast" else yt_episodes(sh)
        except UserError:
            continue
        for e in eps:
            if norm(e["title"]) == norm(h["name"]):
                return sh["name"], e["url"] if h["kind"] == "podcast" else yt_link(e["id"])
    return None, None


def _replay(history_id, player_name):
    """Plays one exact history entry again. Never guesses and never searches YouTube."""
    try:
        wanted = int(float(history_id))
    except (ValueError, OverflowError):
        wanted = None
    h = next((x for x in _history() if x["id"] == wanted), None)
    if not h:
        raise UserError("Je ne retrouve pas ce que tu écoutais.")
    gone = UserError(f"Je ne retrouve plus « {h['name']} ».")
    kind, url, show = h["kind"], h.get("url"), h.get("show")
    if kind == "station":
        st = {"name": h["name"], "url": url} if url else next(
            (s for s in stations() if norm(s["name"]) == norm(h["name"])), None)
        if not st:
            raise gone
        return _play_station(st, player_name)
    if kind == "music":  # by name: LMS album IDs can change when the library is rescanned
        a = next((a for a in albums() if norm(a["album"]) == norm(h["name"])
                  and (not show or norm(a["artist"]) == norm(show))), None)
        if not a:
            raise gone
        return _play_album(a, player_name)
    if not url:
        show, url = _find_played_episode(h)
    if not url:
        raise gone
    position = _saved_position(url) if kind == "podcast" else None
    if kind == "youtube":
        pl = yt_play(video_id(url), h["name"], player_name)
    else:
        pl = get_player(player_name)
        _jumps.pop(pl["id"], None)
        lms(["playlist", "play", relay(url), h["name"]], pl["id"])
    _log_play(kind, h["name"], pl["name"], show=show, url=url)
    say = _say_playing(f"« {h['name']} »", pl["name"])
    if position:  # said at once: the jump itself has to wait for playback, about 8 s
        _jump_later(pl, _media_key(url), position)
        say = say[:-1].replace("Je mets", "Je reprends", 1) + ", là où tu en étais."
    return {"say": say, "playing": h["name"], "show": show, "player": pl["name"], "source": kind,
            "resumed": bool(position)}


def _saved_position(url):
    """Where to resume a podcast episode, in seconds; None = from the beginning."""
    key = _media_key(url)
    for h in reversed(_history()):
        if h.get("position") is not None and _media_key(h.get("url")) == key \
                and (h.get("listened") or 0) >= FALSE_START_SEC:
            if h.get("duration") and h["duration"] - h["position"] < NEARLY_DONE_SEC:
                return None
            return max(0, int(h["position"]) - RESUME_BACK_SEC) or None
    return None


_jumps = {}  # player ID -> the jump it is waiting for; starting another episode cancels it


def _jump_later(pl, key, target):
    """In the background, so that the answer doesn't wait."""
    token = _jumps[pl["id"]] = object()

    def jump():
        try:
            done = _jump_when_playing(pl, key, target, lambda: _jumps.get(pl["id"]) is token)
            if not done:
                print(f"resume: {pl['name']} didn't jump to {target} s", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"resume: jump failed on {pl['name']}: {e!r}", flush=True)

    _in_background(jump)


def _in_background(work):  # replaced in tests
    threading.Thread(target=work, daemon=True).start()


def _jump_when_playing(pl, key, target, wanted):
    """LMS silently ignores a jump sent before the episode is really playing, and for a moment shows
    the new episode with the previous item's time. So: wait, jump, check, and retry if ignored."""
    waited = 0.0
    while waited < 30:
        _sleep(0.3)
        waited += 0.3
        if not wanted():
            return False
        st = _item_status(pl["id"])
        if _item_key(st) != key or st.get("mode") != "play" or not st.get("can_seek") or not st.get("duration") \
                or not 0 < float(st.get("time") or 0) < waited + 2:
            continue
        lms(["time", target], pl["id"])
        _sleep(1)
        waited += 1
        st = _item_status(pl["id"])
        if _item_key(st) == key and abs(float(st.get("time") or 0) - target) < 10:
            return True
    return False


# ---------------------------------------------------------------- LMS listener
_sleep = time.sleep  # replaced in tests


def _item_status(player_id):
    return lms(["status", "-", 1, "tags:uleda"], player_id)


def _item(st):
    return (st.get("playlist_loop") or [{}])[0]


def _item_key(st):
    item = _item(st)
    if item.get("album_id") and not int(st.get("remote") or 0):
        return f"album:{item['album_id']}"
    return _media_key(item.get("url"))


def _identify(st):
    """What a play started on the device is -> (kind, name, show, url)."""
    item, key = _item(st), _item_key(st)
    raw = item.get("url") or ""
    url = re.sub(r"^podcast://", "", raw)
    title = item.get("title") or st.get("current_title") or url
    if key.startswith("yt:"):
        vid = key[3:]
        show = next((sh["name"] for sh in yt_shows()
                     if any(e["id"] == vid for e in _yt_eps.get(slug(sh["name"]), ([], 0))[0])), None)
        return "youtube", _without_duration(title), show, yt_link(vid)
    if key.startswith("album:"):
        a = next((a for a in albums() if f"album:{a['id']}" == key), {})
        return "music", a.get("album") or item.get("album") or title, a.get("artist") or item.get("artist"), key
    if not int(st.get("remote") or 0):
        return "music", title, item.get("artist"), url
    if raw.startswith("podcast://") or key != url:
        return "podcast", title, None, url
    station = next((s for s in stations() if s.get("url") and _media_key(s["url"]) == key), None)
    if station:
        return "station", station["name"], None, url
    return "unknown", title, None, url


def _without_duration(title):
    """The Radio's YouTube menu shows « title (56 min) »."""
    return re.sub(r" \((?:\d+h\d\d|\d+ min)\)$", "", title)


def _find_show(entry_id, key):
    """Looks an episode up in the followed feeds to complete its history entry (slow: network)."""
    for pod in all_podcasts():
        try:
            _, eps = parse_feed(pod["feed"])
        except UserError:
            continue
        for e in eps:
            if _media_key(e["url"]) == key:
                _update_entry(entry_id, kind="podcast", show=pod["name"], name=e["title"])
                return


def _find_show_later(entry_id, key):
    threading.Thread(target=_find_show, args=(entry_id, key), daemon=True).start()


class Listener:
    """Follows playback in LMS to complete the history: plays started on the device itself,
    listening time, and position in podcasts. See docs/history-design.md for what LMS sends."""
    ADOPT_SEC = 120      # an assistant play can take a while to start (YouTube)
    CONTINUE_SEC = 1800  # same item again within this time: same entry

    def __init__(self):
        self.current = {}  # player id -> entry being played

    def run(self):
        while True:
            try:
                self._session()
            except Exception as e:  # noqa: BLE001 - the history must never stop for good
                print(f"listener: {e!r}, reconnecting", flush=True)
            _sleep(10)

    def _session(self):
        host = urllib.parse.urlsplit(LMS_URL).hostname
        with socket.create_connection((host, LMS_CLI_PORT), timeout=10) as conn:
            conn.sendall(b"subscribe playlist,pause,mode,stop,power\n")
            conn.settimeout(5)
            print("listener: connected to LMS", flush=True)
            for p in players():
                if p["connected"]:
                    self.observe(p["id"], attach=True)
            buf = b""
            while True:
                try:
                    data = conn.recv(4096)
                    if not data:
                        raise OSError("connection closed by LMS")
                    buf += data
                except socket.timeout:
                    pass
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    self.on_event([urllib.parse.unquote(x) for x in line.decode("utf-8", "replace").split(" ")])
                self.ping()

    def on_event(self, fields):
        if len(fields) < 2 or fields[0] == "subscribe":
            return
        if fields[1:3] == ["playlist", "newsong"]:
            self.observe(fields[0], started=True)
        elif fields[1] in ("pause", "mode", "stop", "power"):
            self.observe(fields[0])

    def ping(self):
        now = _now().timestamp()
        for pid, cur in list(self.current.items()):
            if cur["active"] and now - cur["seen"] >= PING_SEC:
                self.observe(pid)

    def observe(self, pid, started=False, attach=False):
        """started: LMS says a new item has really begun (« newsong »), the only reliable moment: just
        before it, LMS shows the new item with the previous one's time."""
        st, now = _item_status(pid), _now().timestamp()
        key, pos, mode = _item_key(st), float(st.get("time") or 0), st.get("mode")
        # When the Radio is switched off LMS sends nothing and keeps saying "play", time frozen.
        on = bool(int(st.get("player_connected") or 0) and int(st.get("power") or 0))
        playing = on and mode == "play"
        if key and on and (started or (attach and playing)):
            self._start(pid, st, key, pos, now)
        cur = self.current.get(pid)
        if not cur or cur["key"] != key:
            return
        if cur["playing"] and abs(pos - cur["time"]) > 0.5:
            cur["listened"] += min(max(0, now - cur["seen"]), 2 * PING_SEC)
        if on and pos > 0 and cur["kind"] in ("podcast", "unknown"):
            cur["position"] = pos
            cur["duration"] = float(st.get("duration") or 0) or None
        cur.update(time=pos, seen=now, playing=playing, active=mode == "play", paused=mode == "pause")
        if not playing or now - cur["saved"] >= SAVE_SEC:
            self._save(cur, now)

    def _start(self, pid, st, key, pos, now):
        cur, player = self.current.get(pid), st.get("player_name") or ""
        last = next((h for h in reversed(_history()) if norm(h["player"]) == norm(player)), None)
        entry = None
        if last and last.get("origin") == "assistant" and "listened" not in last \
                and now - last["at"] < self.ADOPT_SEC \
                and (_media_key(last.get("url")) == key or (last["kind"] == "station" and not last.get("url"))):
            entry = last  # started by the assistant: complete its entry
        elif cur and cur["key"] == key and (cur["paused"] or now - cur["seen"] < self.CONTINUE_SEC):
            # Resume after a pause, next track of the album, next programme on the station.
            cur.update(time=pos, seen=now)
            return
        elif not cur and last and _media_key(last.get("url")) == key \
                and now - last["at"] - (last.get("listened") or 0) < self.CONTINUE_SEC:
            entry = last  # lms-tools was restarted during playback
        if cur:
            self._save(cur, now)
        if not entry:
            kind, name, show, url = _identify(st)
            entry = _log_play(kind, name, player, show=show, url=url, origin="device")
            if kind in ("podcast", "unknown"):
                _find_show_later(entry["id"], key)
        cur = self.current[pid] = {
            "id": entry["id"], "key": key, "kind": entry["kind"], "listened": entry.get("listened") or 0,
            "position": entry.get("position"), "duration": entry.get("duration"), "time": pos, "seen": now,
            "playing": True, "active": True, "paused": False, "saved": now}
        self._save(cur, now)

    @staticmethod
    def _save(cur, now):
        fields = {"listened": round(cur["listened"])}
        if cur["position"] is not None:
            fields.update(position=round(cur["position"]), duration=cur["duration"] and round(cur["duration"]))
        if fields != cur.get("written"):
            _update_entry(cur["id"], **fields)
            cur["written"] = fields
        cur["saved"] = now


# ---------------------------------------------------------------- follow / unfollow
def _guess_follow_kind(what, source):
    probe = source or what
    if re.match(r"https?://", probe, re.I) and ("youtube.com" in probe.lower() or "youtu.be" in probe.lower()):
        return "youtube"
    with _lock:
        last = list(_last_search)
    sel = what.strip()
    hit = last[int(sel) - 1] if sel.isdigit() and 1 <= int(sel) <= len(last) else find(sel, last)
    if hit and hit.get("kind") == "youtube":
        return "youtube"
    return "podcast"


def _follow_podcast(what):
    if re.match(r"https?://", what, re.I):
        feed, name = what.strip(), None
    else:
        with _lock:
            last = list(_last_search)
        sel = what.strip()
        hit = last[int(sel) - 1] if sel.isdigit() and 1 <= int(sel) <= len(last) else \
            find(sel, [r for r in last if r.get("kind") == "podcast"])
        if not hit or hit.get("kind") != "podcast":
            raise UserError(f"« {what} » ne correspond à aucun résultat de podcast de la dernière recherche.")
        feed, name = resolve_feed(hit), hit["name"]
    title, eps = parse_feed(feed)  # also checks the feed is readable
    name = name or title or feed
    if any(x["feed"] == feed for x in all_podcasts()):
        return {"say": f"Tu suis déjà {name}.", "already_followed": name}
    with _lock:
        lms_add_feed(feed)
    return {"say": f"C'est fait, je te mets {name} dans tes podcasts.",
            "followed": name, "episodes_available": len(eps)}


def _follow_youtube(name, source=None):
    name = (name or "").strip()
    if not name:
        raise UserError("Quel nom donner à cette entrée ?")
    source = (source or name).strip()
    flt = "" if source.lower().startswith("http") else name
    show = {"name": name, "source": source, "filter": flt}
    _yt_eps.pop(slug(name), None)
    n = len(yt_episodes(show))
    if not n:
        raise UserError(f"Aucun épisode trouvé sur YouTube pour « {source} ».")
    save_yt_shows([s for s in yt_shows() if slug(s["name"]) != slug(name)] + [show])
    return {"say": f"C'est ajouté, {name} est maintenant dans tes émissions YouTube.",
            "followed": name, "episodes": n}


def r_follow(p):
    what = (p.get("what") or "").strip()
    if not what:
        raise UserError("Qu'est-ce qu'il faut suivre ?")
    kind = (p.get("kind") or "auto").strip().lower()
    if kind not in ("auto", "podcast", "youtube"):
        kind = "auto"
    if kind == "auto":
        kind = _guess_follow_kind(what, p.get("source"))
    if kind == "youtube":
        return _follow_youtube(what, p.get("source"))
    return _follow_podcast(what)


def r_unfollow(p):
    what = (p.get("what") or "").strip()
    if not what:
        raise UserError("Qu'est-ce qu'il faut ne plus suivre ?")
    kind = (p.get("kind") or "auto").strip().lower()
    confirm = str(p.get("confirm") or "").strip().lower() in ("1", "true", "oui", "yes")
    pod = yts = None
    if kind in ("auto", "podcast"):
        try:
            pod = get_podcast(what)
        except UserError:
            pod = None
    if kind in ("auto", "youtube") and not pod:
        try:
            yts = get_show(what)
        except UserError:
            yts = None
    target, target_kind = (pod, "podcast") if pod else (yts, "youtube")
    if not target:
        raise UserError(f"« {what} » n'est pas suivi (ni podcast, ni YouTube).")
    name = target["name"]
    if not confirm:
        return {"say": f"Tu veux vraiment ne plus suivre {name} ?", "ask": True, "pending_unfollow": name}
    if target_kind == "podcast":
        lms_remove_feed(target["feed"], target["name"])
        with _lock:
            save_own([f for f in own_feeds() if unrelay(f["feed"]) != target["feed"]])
    else:
        save_yt_shows([s for s in yt_shows() if slug(s["name"]) != slug(name)])
    return {"say": f"C'est fait, je ne suis plus {name}.", "removed": name, "kind": target_kind}


# ---------------------------------------------------------------- YouTube (separate space)
# YouTube entries = shows defined by a search, a playlist, or a channel.
# On the Radio: LMS favourite "YouTube" -> OPML menu served here (entries -> episodes -> playback).
_yt_urls = {}       # video id -> (audio url, timestamp)
_yt_eps = {}        # slug -> (episodes, timestamp)


def ytdlp(args, timeout=120):
    cache = os.path.join(STATE_DIR, "cache")
    os.makedirs(cache, exist_ok=True)
    env = dict(os.environ, XDG_CACHE_HOME=cache, HOME=STATE_DIR,
               PATH=os.environ.get("PATH", "") + ":/usr/local/bin")
    try:
        r = subprocess.run([YTDLP, "--no-warnings", "-q", *args], capture_output=True, text=True,
                           timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        raise UserError("YouTube met trop de temps à répondre.")
    if r.returncode != 0:
        raise UserError(f"yt-dlp a échoué : {(r.stderr or '').strip()[-300:]}")
    return r.stdout


def yt_shows():
    try:
        with open(YT_SHOWS, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return list(YT_DEFAULT)


def save_yt_shows(shows):
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(YT_SHOWS + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(shows, fh, ensure_ascii=False, indent=1)
    os.replace(YT_SHOWS + ".tmp", YT_SHOWS)
    _yt_eps.clear()


def slug(name):
    return norm(name).replace(" ", "-")


def episode_title(t):
    m = re.search(r"[«\"“]\s*(.+?)\s*[»\"”]", t or "")
    return m.group(1).strip() if m else (t or "").strip()


def yt_source(src):
    """Search -> ytsearch ; channel address -> its videos ; playlist -> as-is."""
    src = src.strip()
    if not src.lower().startswith("http"):
        return f"ytsearch50:{src}"
    if re.search(r"youtube\.com/(@[^/?#]+|channel/[^/?#]+|c/[^/?#]+|user/[^/?#]+)/?$", src):
        return src.rstrip("/") + "/videos"
    return src


def yt_episodes(show):
    key = slug(show["name"])
    hit = _yt_eps.get(key)
    if hit and time.time() - hit[1] < 6 * 3600:
        return hit[0]
    data = json.loads(ytdlp(["--flat-playlist", "-J", "--playlist-end", "200", yt_source(show["source"])]))
    want = norm(show.get("filter") or "")
    seen, eps = set(), []
    for e in data.get("entries") or []:
        title, vid = e.get("title") or "", e.get("id")
        ep = episode_title(title) if want else title.strip()
        if not vid or (want and want not in norm(title)) or norm(ep) in seen or title in ("[Private video]", "[Deleted video]"):
            continue
        seen.add(norm(ep))
        eps.append({"n": len(eps) + 1, "id": vid, "title": ep, "duration_sec": e.get("duration")})
    _yt_eps[key] = (eps, time.time())
    return eps


def get_show(name):
    shows = yt_shows()
    sh = find(name, shows)
    if not sh:
        raise UserError(f"Entrée YouTube « {name} » inconnue. Entrées : {names_list(shows)}.")
    return sh


def yt_audio_url(vid, fresh=False):
    hit = _yt_urls.get(vid)
    if hit and not fresh and time.time() - hit[1] < 3600:
        return hit[0]
    if not re.fullmatch(r"[\w-]{6,20}", vid or ""):
        raise UserError("Identifiant de vidéo invalide.")
    url = ytdlp(["-f", "140/139/bestaudio[ext=m4a]/bestaudio", "-g",
                 f"https://www.youtube.com/watch?v={vid}"], timeout=90).strip().splitlines()[0]
    _yt_urls[vid] = (url, time.time())
    return url


def ffmpeg_audio(src):
    """Re-encodes YouTube's fragmented DASH/AAC audio to MP3, which Squeezebox players can't decode."""
    return subprocess.Popen(
        [FFMPEG, "-nostdin", "-loglevel", "error", "-user_agent", "Mozilla/5.0",
         "-reconnect", "1", "-reconnect_streamed", "1", "-rw_timeout", "15000000",
         "-i", src, "-vn", "-f", "mp3", "-codec:a", "libmp3lame", "-b:a", "128k", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def yt_audio_source(vid):
    """Resolves YouTube audio into an MP3 stream (see ffmpeg_audio); retries once with a fresh URL."""
    err = "failed"
    for attempt in (0, 1):
        src = yt_audio_url(vid, fresh=attempt == 1)
        proc = ffmpeg_audio(src)
        first = proc.stdout.read(4096)
        if first:
            return proc, first
        err = proc.stderr.read().decode(errors="replace").strip() or err
        proc.wait(timeout=5)
    raise UserError(f"ffmpeg : {err[-300:]}")


def yt_play(vid, title, player):
    pl = get_player(player)
    lms(["playlist", "play", f"http://{PUBLIC_HOST}:{PORT}/yt/audio?id={vid}", title], pl["id"])
    return pl


def yt_link(vid):
    return f"https://www.youtube.com/watch?v={vid}"


def video_id(s):
    m = re.search(r"(?:v=|youtu\.be/|/shorts/|/live/)([\w-]{11})", s or "")
    return m.group(1) if m else None


def mmss(sec):
    if not sec:
        return None
    sec = int(sec)
    return f"{sec // 3600}h{sec % 3600 // 60:02d}" if sec >= 3600 else f"{sec // 60} min"


def _play_youtube_episode(sh, episode_sel, player_name):
    eps = yt_episodes(sh)
    sel = (episode_sel or "1").strip()
    ep = (eps[int(sel) - 1] if sel.isdigit() and 1 <= int(sel) <= len(eps)
          else (None if sel.isdigit() else find(sel, eps, key="title")))
    if not ep:
        raise UserError(f"Épisode « {sel} » introuvable dans {sh['name']}.")
    pl = yt_play(ep["id"], ep["title"], player_name)
    _mark_heard("youtube", sh["name"], ep["id"])
    _log_play("youtube", ep["title"], pl["name"], show=sh["name"], url=yt_link(ep["id"]))
    return {"say": _say_playing(ep["title"], pl["name"]), "playing": ep["title"], "show": sh["name"],
            "player": pl["name"], "source": "youtube"}


def _play_youtube_search(what, player_name):
    data = json.loads(ytdlp(["--flat-playlist", "-J", f"ytsearch1:{what}"]))
    e = next(iter(data.get("entries") or []), None)
    if not e:
        raise UserError(f"Je ne trouve rien, ni dans tes stations, ta musique ou tes abonnements, ni sur "
                        f"YouTube, pour « {what} ».")
    title = e.get("title") or what
    pl = yt_play(e["id"], title, player_name)
    _log_play("youtube", title, pl["name"], url=yt_link(e["id"]))
    return {"say": f"Je ne trouve pas « {what} » dans tes stations, ta musique ou tes abonnements ; "
                   f"je mets une vidéo trouvée sur YouTube : {title}.",
            "playing": title, "player": pl["name"], "source": "youtube-search"}


def _youtube_search_raw(q):
    data = json.loads(ytdlp(["--flat-playlist", "-J", f"ytsearch10:{q}"]))
    return [{"name": e.get("title"), "channel": e.get("channel") or e.get("uploader"),
             "duration": mmss(e.get("duration")), "id": e.get("id")}
            for e in (data.get("entries") or []) if e.get("id")]


def _find_internet(query):
    if not query:
        raise UserError("Que faut-il chercher ?")
    results = []
    try:
        results += [{"kind": "podcast", **r} for r in _podcast_search_raw(query)]
    except UserError:
        pass
    try:
        results += [{"kind": "youtube", **r} for r in _youtube_search_raw(query)]
    except UserError:
        pass
    for i, r in enumerate(results, 1):
        r["n"] = i
    with _lock:
        _last_search[:] = results
    if not results:
        return {"say": f"Rien trouvé pour « {query} ».", "results": [], "count": 0}
    names = ", ".join(f"{r['n']}. {r['name']}" for r in results[:8])
    out = [{k: v for k, v in r.items() if k not in ("feed", "id")} for r in results]
    return {"say": f"J'ai trouvé : {names}.", "results": out, "count": len(results)}


def r_yt_menu(p):
    """Adds (once) the LMS "YouTube" favourite that opens the entries menu on the Radio."""
    url = f"http://127.0.0.1:{PORT}/yt/menu.opml"
    for it in lms(["favorites", "items", 0, 200, "want_url:1"]).get("loop_loop", []):
        if it.get("url") == url:
            return {"say": "Le favori YouTube existe déjà.", "favourite": "already present"}
    lms(["favorites", "add", f"url:{url}", "title:YouTube", "type:link", "hasitems:1"])
    return {"say": "Favori YouTube ajouté.", "favourite": "added"}


# --- OPML menus for the Radio
def opml(title, outlines):
    body = "".join(outlines)
    return (f'<?xml version="1.0" encoding="UTF-8"?><opml version="1.0"><head><title>{xesc(title)}</title>'
            f"</head><body>{body}</body></opml>")


def opml_menu():
    items = []
    for sh in yt_shows():
        url = f"http://127.0.0.1:{PORT}/yt/show.opml?show={slug(sh['name'])}"
        items.append(f'<outline text={xattr(sh["name"])} type="link" URL={xattr(url)}/>')
    return opml("YouTube", items)


def opml_show(key):
    sh = next((s for s in yt_shows() if slug(s["name"]) == key), None)
    if not sh:
        return opml("YouTube", [])
    items = []
    for e in yt_episodes(sh):
        label = e["title"] + (f" ({mmss(e['duration_sec'])})" if e["duration_sec"] else "")
        url = f"http://{PUBLIC_HOST}:{PORT}/yt/audio?id={e['id']}"
        items.append(f'<outline text={xattr(label)} type="audio" URL={xattr(url)}/>')
    return opml(sh["name"], items)


def xattr(v):
    from xml.sax.saxutils import quoteattr
    return quoteattr(str(v))


# ---------------------------------------------------------------- play / find (top level)
def r_play(p):
    if p.get("history_id"):
        return _replay(p["history_id"], p.get("player"))
    what = (p.get("what") or "").strip()
    if not what:
        raise UserError("Que faut-il jouer ?")
    player_name = p.get("player")

    control = _control_from_words(what)
    if control:
        return r_control(dict(control, player=player_name))

    vid = video_id(what)
    if vid:
        pl = yt_play(vid, "YouTube", player_name)
        _log_play("youtube", "YouTube", pl["name"], url=yt_link(vid))
        return {"say": _say_playing("ça", pl["name"]), "playing": "YouTube", "player": pl["name"], "source": "youtube"}

    st = stations()
    preset_m = re.fullmatch(r"(?:preset|bouton|numero|n)?\s*(\d)", norm(what))
    if preset_m:
        f = next((s for s in st if s.get("preset") == int(preset_m.group(1))), None)
        if f:
            return _play_station(f, player_name)

    sources = [
        ("station", st, "name"),
        ("music", _album_candidates(), "_label"),
        ("podcast", all_podcasts(), "name"),
        ("youtube", yt_shows(), "name"),
    ]
    res = resolve(what, sources)
    if res["confidence"] == "none":
        return _play_youtube_search(what, player_name)
    if res["confidence"] == "fuzzy" and res["alternatives"]:
        names = list(dict.fromkeys([res["match"]["name"]] + [a["name"] for a in res["alternatives"]]))
        return {"say": "Tu veux dire " + " ou ".join(names) + " ?", "ask": True,
                "options": [res["match"]] + res["alternatives"]}

    match = res["match"]
    if match["source"] == "station":
        return _play_station(match["item"], player_name)
    if match["source"] == "music":
        return _play_album(match["item"], player_name)
    if match["source"] == "podcast":
        return _play_podcast_episode(match["item"], p.get("episode"), player_name)
    return _play_youtube_episode(match["item"], p.get("episode"), player_name)


def r_find(p):
    query = (p.get("query") or "").strip()
    scope = (p.get("scope") or "auto").strip().lower()
    kind = (p.get("kind") or "albums").strip().lower()
    if scope not in ("auto", "stations", "music", "followed", "internet"):
        scope = "auto"

    if scope == "stations":
        return _find_stations(query)
    if scope == "music":
        return _find_music(query, kind)
    if scope == "followed":
        return _find_followed(query, p.get("show"))
    if scope == "internet":
        return _find_internet(query)

    for fn in (lambda: _find_stations(query), lambda: _find_music(query, kind),
               lambda: _find_followed(query, p.get("show"))):
        res = fn()
        if res.get("count"):
            return res
    try:
        res = _find_internet(query)
        if res.get("count"):
            return res
    except UserError:
        pass
    return {"say": f"Je n'ai rien trouvé pour « {query} »." if query else "Que faut-il chercher ?",
            "results": [], "count": 0}


# ---------------------------------------------------------------- control (volume, stop/pause, skip, status)
VOLUME_STEP = 10
VOLUME_WORDS = {"min": 0, "minimum": 0, "max": 100, "maximum": 100, "half": 50, "moitie": 50}
CONTENT_WORDS = r"\b(programme|podcast|emission|episode|musique|morceau|chanson|album|video|youtube)\b"


def _control_from_words(what):
    """Safety net: a control request sent to play (e.g. play("stop")) must not be resolved as a title."""
    n = norm(what)
    if re.match(r"(coupe|couper|remets|remet) (le )?son\b", n):
        return {"action": "mute" if n.startswith("coup") else "unmute"}
    if re.match(r"(monte|plus fort)\b", n):
        return {"action": "volume_up"}
    if re.match(r"(baisse|moins fort)\b", n):
        return {"action": "volume_down"}
    if re.match(r"(arrete|arreter|stop|stoppe|stopper|coupe|couper|suspends|suspendre|pause|mets en pause|met en pause)\b", n):
        if re.search(CONTENT_WORDS, n):
            target = "content"
        elif re.search(r"\bradio\b", n):
            target = "device"
        else:
            target = ""
        return {"action": "stop", "target": target}
    return None


def _device(pl):
    return "la radio" if norm(pl["name"]) == "radio" else pl["name"]


def _off_say(pl):
    return "La radio est éteinte." if _device(pl) == "la radio" else f"{pl['name']} est éteint."


def _last_kind(pl):
    for h in reversed(_history()):
        if norm(h.get("player")) == norm(pl["name"]):
            return h.get("kind"), h.get("name")
    return None, None


def _is_live(st, pl):
    kind, _ = _last_kind(pl)
    if kind and kind != "unknown":
        return kind == "station"
    return int(st.get("remote") or 0) == 1 and not float(st.get("duration") or 0)


def _status(pl):
    return lms(["status", "-", 1, "tags:alN"], pl["id"])


def _volume(st):
    return abs(int(float(st.get("mixer volume") or 0)))


def _set_volume(pl, st, level):
    level = max(0, min(100, level))
    lms(["mixer", "volume", str(level)], pl["id"])
    if level == 0:
        say = "Le son est au minimum."
    elif level == 100:
        say = "Le son est au maximum."
    else:
        say = f"Le son est à {level}."
    if not int(st.get("power") or 0):
        say = f"{_off_say(pl)} {say}"
    return {"say": say, "volume": level, "player": pl["name"]}


def _now_playing(pl, st):
    _, hist_name = _last_kind(pl)
    item = (st.get("playlist_loop") or [{}])[0]
    parts = []
    for x in (hist_name, st.get("current_title"), item.get("title"), item.get("artist")):
        x = _without_duration((x or "").strip())
        if x and not re.search(r"\.(aac|mp3|m4a|ogg|flac)$|^https?://", x, re.I) \
                and norm(x) not in [norm(y) for y in parts]:
            parts.append(x)
    return ", ".join(parts[:3])


def r_control(p):
    action = (p.get("action") or "").strip().lower()
    value = str(p.get("value") or "").strip()
    target = (p.get("target") or "").strip().lower()
    pl = get_player(p.get("player"), wake=False)
    st = _status(pl)
    on = bool(int(st.get("power") or 0))
    mode = st.get("mode") or "stop"
    playing = on and mode == "play"
    dev = _device(pl)

    if action in ("volume_up", "volume_down"):
        step = int(value) if value.isdigit() else VOLUME_STEP
        cur = _volume(st)
        if action == "volume_up" and cur >= 100:
            return {"say": "Le son est déjà au maximum.", "volume": 100, "player": pl["name"]}
        if action == "volume_down" and cur <= 0:
            return {"say": "Le son est déjà au minimum.", "volume": 0, "player": pl["name"]}
        return _set_volume(pl, st, cur + step if action == "volume_up" else cur - step)

    if action == "volume_set":
        v = norm(value)
        if v in VOLUME_WORDS:
            level = VOLUME_WORDS[v]
        elif re.fullmatch(r"\d{1,3}", v):
            level = int(v)
        else:
            return {"say": "À quel niveau faut-il mettre le son ?", "ask": True}
        return _set_volume(pl, st, level)

    if action in ("mute", "unmute"):
        lms(["mixer", "muting", 1 if action == "mute" else 0], pl["id"])
        return {"say": "C'est coupé." if action == "mute" else "Le son est revenu.", "player": pl["name"]}

    if action == "stop":
        if target == "device":
            lms(["stop"], pl["id"])
            lms(["power", 0], pl["id"])
            return {"say": f"{dev.capitalize()} est en veille.", "player": pl["name"]}
        if not playing:
            return {"say": "Rien ne passe en ce moment.", "player": pl["name"]}
        if target != "content" and _is_live(st, pl):
            lms(["stop"], pl["id"])
            return {"say": "J'arrête.", "player": pl["name"]}
        lms(["pause", 1], pl["id"])
        return {"say": "En pause.", "player": pl["name"]}

    if action == "resume":
        if not int(st.get("playlist_tracks") or 0):
            return {"say": "Il n'y a rien à reprendre.", "player": pl["name"]}
        if not on:
            lms(["power", 1], pl["id"])
        lms(["pause", 0] if mode == "pause" else ["play"], pl["id"])
        return {"say": "C'est reparti.", "player": pl["name"]}

    if action in ("next", "previous"):
        word = "suivant" if action == "next" else "précédent"
        if not playing:
            return {"say": "Rien ne passe en ce moment.", "player": pl["name"]}
        if _is_live(st, pl):
            return {"say": f"C'est une radio en direct, il n'y a pas de {word}.", "player": pl["name"]}
        idx, tracks = int(st.get("playlist_cur_index") or 0), int(st.get("playlist_tracks") or 0)
        if action == "next" and idx + 1 >= tracks:
            return {"say": "C'est le dernier morceau.", "player": pl["name"]}
        if action == "previous" and idx <= 0:
            return {"say": "C'est le premier morceau.", "player": pl["name"]}
        lms(["playlist", "index", "+1" if action == "next" else "-1"], pl["id"])
        title = ((_status(pl).get("playlist_loop") or [{}])[0]).get("title")
        return {"say": f"Morceau {word} : {title}." if title else f"Morceau {word}.", "player": pl["name"]}

    if action == "status":
        where = "sur la radio" if dev == "la radio" else f"sur {pl['name']}"
        if not on:
            return {"say": _off_say(pl), "player": pl["name"]}
        if mode == "stop":
            return {"say": f"Rien ne passe {where}.", "player": pl["name"]}
        what = _now_playing(pl, st) or "quelque chose"
        prefix = "En pause " if mode == "pause" else ""
        say = f"{prefix}{where} : {what}."
        return {"say": say[0].upper() + say[1:], "playing": what, "paused": mode == "pause",
                "volume": _volume(st), "player": pl["name"]}

    return {"say": "Je n'ai pas compris ce qu'il faut faire.", "ask": True}


# ---------------------------------------------------------------- public transport
def _timetable_outdated():
    """The Pi is off at night: no fixed hour, a copy older than today is simply replaced."""
    stop = _load_json(TRANSPORT_SETTINGS, {}).get("stop")
    if not stop:
        return False
    table = _load_json(TIMETABLE_FILE, {})
    return table.get("stop") != stop or table.get("built", "") < _now().date().isoformat()


def _refresh_timetable():
    """In its own process (timetable.py), to give the memory back. On failure the old copy stays."""
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "timetable.py")
    try:
        p = subprocess.run([sys.executable, script, TRANSPORT_SETTINGS, TIMETABLE_FILE],
                           capture_output=True, text=True, timeout=900)
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"timetable: refresh failed: {e}", flush=True)
        return False
    lines = (p.stdout if p.returncode == 0 else p.stderr).strip().splitlines() or [""]
    print(lines[-1] if p.returncode == 0 else f"timetable: refresh failed: {lines[-1]}", flush=True)
    return p.returncode == 0


def _keep_timetable_fresh():
    while True:
        try:
            if _timetable_outdated():
                _refresh_timetable()
        except Exception as e:  # noqa: BLE001
            print(f"timetable: check failed: {e!r}", flush=True)
        time.sleep(TIMETABLE_CHECK_SEC)


class _Unclear(Exception):
    """A field is missing or contradictory: the message is the one question to ask."""


def _hhmm(value, question):
    m = re.fullmatch(r"(\d{1,2}):(\d{2})(?::\d{2})?", str(value).strip())
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise _Unclear(question)
    return datetime.time(int(m.group(1)), int(m.group(2)))


def _transport_request(p, now):
    """Fields filled in by the model -> (mode of question, moment). Kinds: "now", "after", "by"."""
    given = [k for k in ("depart_after", "arrive_by") if p.get(k)]
    try:
        wait = int(float(p.get("in_minutes") or 0))
    except ValueError:
        raise _Unclear("Dans combien de minutes ?")
    if len(given) + bool(wait) > 1:
        raise _Unclear("Tu veux partir à quelle heure, ou arriver pour quelle heure ?")
    if p.get("arrive_by") and not p.get("destination"):
        raise _Unclear("Pour aller où ?")
    day = norm(p.get("day")) or "today"
    if day not in ("today", "tomorrow", *TRANSPORT_DAYS):
        raise _Unclear("Pour quel jour ?")
    if wait:
        if wait < 0 or wait > 1440 or day != "today":
            raise _Unclear("Tu veux partir quand ?")
        return "after", now.replace(second=0, microsecond=0) + datetime.timedelta(minutes=wait)
    at = _hhmm(p[given[0]], "À quelle heure ?") if given else None
    if day == "today":
        if not at:
            return "now", now
        moment = datetime.datetime.combine(now.date(), at)
        if moment < now and at.hour < NIGHT_END and now.hour >= 12:  # « après 1 h », said in the evening
            moment += datetime.timedelta(days=1)
        return ("by" if p.get("arrive_by") else "after"), moment
    ahead = 1 if day == "tomorrow" else (TRANSPORT_DAYS.index(day) - now.weekday()) % 7
    moment = datetime.datetime.combine(now.date() + datetime.timedelta(days=ahead), at or datetime.time(NIGHT_END))
    if moment < now:  # today's own name, but the time has passed
        moment += datetime.timedelta(days=7)
    return ("by" if p.get("arrive_by") else "after"), moment


def _planned(patterns, table, start, end):
    """Planned departures in [start, end]. A STIB day runs past midnight: the day before counts too."""
    out = []
    day = start.date() - datetime.timedelta(days=1)
    while day <= end.date():
        running = table["days"].get(day.isoformat(), [])
        midnight = datetime.datetime.combine(day, datetime.time())
        for p in patterns:
            for service in running:
                for m in p["departures"].get(service, []):
                    at = midnight + datetime.timedelta(minutes=m)
                    if start <= at <= end:
                        out.append({"at": at, "pattern": p, "terminus": p["terminus"], "live": False})
        day += datetime.timedelta(days=1)
    return sorted(out, key=lambda d: d["at"])


def _live_rows(platforms):
    """STIB waiting times for these platforms, kept 30 s; None when unavailable."""
    key = tuple(sorted({re.sub(r"\D", "", x) for x in platforms}))
    kept = _live_cache.get(key)
    if kept and time.monotonic() - kept[0] < LIVE_KEEP_SEC:
        return kept[1]
    where = " or ".join(f'pointid="{x}"' for x in key)
    try:
        rows = json.loads(http_get(LIVE_URL + "?" + urllib.parse.urlencode({"where": where}), timeout=5))["results"]
    except Exception as e:  # noqa: BLE001 — whatever goes wrong, the timetable still answers
        print(f"transport: no live times: {e!r}", flush=True)
        return None
    _live_cache.clear()
    _live_cache[key] = (time.monotonic(), rows)
    return rows


def _live(patterns, table, now):
    """Live departures, each tied to the nearest planned trip (which gives its stops and travel times)."""
    rows = _live_rows({p["platform"] for p in patterns})
    out = []
    planned = _planned(patterns, table, now - datetime.timedelta(hours=1), now + datetime.timedelta(hours=2))
    for row in rows or []:
        passing = row.get("passingtimes") or []
        for x in json.loads(passing) if isinstance(passing, str) else passing:
            if not x.get("expectedArrivalTime"):
                continue
            at = datetime.datetime.fromisoformat(x["expectedArrivalTime"]).astimezone(BRUSSELS).replace(tzinfo=None)
            name = (x.get("destination") or {}).get("fr") or ""
            same = [d for d in planned if d["pattern"]["line"] == str(row.get("lineid"))
                    and re.sub(r"\D", "", d["pattern"]["platform"]) == str(row.get("pointid"))]
            terminus = table["names"].get(name)
            same = [d for d in same if d["terminus"] == terminus] or same
            if same and at >= now - datetime.timedelta(seconds=30):
                near = min(same, key=lambda d: abs(d["at"] - at))
                out.append({"at": at, "pattern": near["pattern"], "terminus": terminus or near["terminus"], "live": True})
    return sorted(out, key=lambda d: d["at"])


def _way(d):
    return d["pattern"]["line"], d["pattern"]["direction"]


def _departures(patterns, table, now, start):
    """Departures from start on: live as far as STIB announces them, planned after that."""
    minute = start.replace(second=0, microsecond=0)
    planned = _planned(patterns, table, minute, start + datetime.timedelta(days=3))
    if start - now > datetime.timedelta(hours=1):
        return planned
    live = _live(patterns, table, now)
    last = {_way(d): d["at"] for d in live}
    gap = datetime.timedelta(minutes=3)  # the last live departure, slightly early or late
    planned = [d for d in planned if _way(d) not in last or d["at"] > last[_way(d)] + gap]
    return sorted([d for d in live if d["at"] >= start - datetime.timedelta(seconds=30)] + planned,
                  key=lambda d: d["at"])


def _travel(d, destination):
    return next((m for n, m in d["pattern"]["stops"] if n == destination), None)


def _clock(at):
    return f"{at.hour} h {at.minute:02d}" if at.minute else f"{at.hour} h"


def _service_day(at):
    return (at - datetime.timedelta(hours=NIGHT_END)).date()


def _day_name(day, now):
    ahead = (day - now.date()).days
    return {0: "", 1: "demain"}.get(ahead, WEEKDAYS[day.weekday()] if ahead < 7
                                    else f"{WEEKDAYS[day.weekday()]} {day.day} {MONTHS[day.month - 1]}")


def _said(d, now, clock):
    """« dans 3 minutes », « à 17 h 04 »."""
    minutes = int((d["at"] - now.replace(second=0, microsecond=0) if not d["live"] else d["at"] - now).total_seconds() // 60)
    if clock or minutes > 30:
        return f"à {_clock(d['at'])}"
    return "tout de suite" if minutes < 1 else f"dans {minutes} minute{'s' if minutes > 1 else ''}"


def _sentence_case(s):
    return s[:1].upper() + s[1:]


def r_transport(p):
    settings, table = _load_json(TRANSPORT_SETTINGS, {}), _load_json(TIMETABLE_FILE, {})
    if not settings.get("stop"):
        raise UserError("Je ne connais pas encore ton arrêt.")
    if table.get("stop") != settings["stop"]:
        raise UserError("Je n'ai pas encore les horaires, réessaie dans quelques minutes.")
    now = _now()
    try:
        kind, moment = _transport_request(p, now)
    except _Unclear as e:
        return {"say": str(e), "ask": True}
    if moment.date().isoformat() > table["end"]:
        end = datetime.date.fromisoformat(table["end"])
        raise UserError(f"Je n'ai les horaires que jusqu'au {end.day} {MONTHS[end.month - 1]}.")
    if table["end"] < now.date().isoformat():
        raise UserError("Mes horaires sont trop vieux, réessaie dans quelques minutes.")

    # Which lines
    everything = table["patterns"]
    line = re.search(r"[a-z]?\d+", norm(p.get("line")))
    line = line.group(0).upper() if line else ""
    mode = norm(p.get("mode"))
    usual = [str(x) for x in settings.get("lines") or []]
    if line:
        patterns = [x for x in everything if x["line"] == line]
        if not patterns:
            raise UserError(f"Le {line} ne passe pas à ton arrêt.")
    else:
        patterns = [x for x in everything if not usual or x["line"] in usual]
        if mode in TRANSPORT_MODES:
            patterns = [x for x in patterns if x["mode"] == mode] or [x for x in everything if x["mode"] == mode]
            if not patterns:
                raise UserError(f"Il n'y a pas de {TRANSPORT_MODES[mode]} à ton arrêt.")

    # Where to
    destination = None
    if p.get("destination"):
        def places(some):
            raw = {n: r for r, n in table["names"].items()}
            found = {n for x in some for n, _ in x["stops"]}
            return [{"name": s, "stop": n} for n in found for s in {n, raw.get(n, n)} if norm(n) != norm(table["stop"])]

        def serving(some):
            return [x for x in some if any(n == destination for n, _ in x["stops"])]

        hit, score = closest(p["destination"], places(everything))
        if score < 0.7:
            raise UserError(f"Je ne trouve pas de trajet direct vers {p['destination']}.")
        destination = hit["stop"]
        others = sorted({x["line"] for x in serving(everything) if not x["line"].startswith("N")})
        if not serving(patterns):
            if line and others:
                raise UserError(f"Le {line} ne va pas à {destination} directement, mais le {others[0]} y va.")
            patterns = everything
        patterns = serving(patterns)

    ways = {(x["line"], x["direction"]) for x in patterns}
    lines = {x["line"] for x in patterns}
    what = line or (next(iter(lines)) if len(lines) == 1 else "")
    past = kind != "now" and moment < now
    source = {"source": f"STIB-MIVB – Open Data – {table['built']}"}

    def reply(say, deps):
        return {"say": say, **source, "departures": [
            {"line": d["pattern"]["line"], "to": d["terminus"], "at": d["at"].strftime("%Y-%m-%d %H:%M"),
             "live": d["live"]} for d in deps]}

    if kind == "by":
        if past:
            return {"say": f"{_clock(moment)}, c'est déjà passé. Tu veux dire demain ?", "ask": True}
        start = max(now, moment - datetime.timedelta(hours=3))
        deps = [d for d in _departures(patterns, table, now, start) if _travel(d, destination) is not None]

        def arrival(d):
            return d["at"] + datetime.timedelta(minutes=_travel(d, destination))

        day = _day_name(moment.date(), now)
        intro = _sentence_case(f"{day}, pour {destination}" if day else f"pour {destination}")
        in_time = [d for d in deps if arrival(d) <= moment]
        if in_time:
            d = in_time[-1]
            return reply(f"{intro}, prends le {d['pattern']['line']} de {_clock(d['at'])}, "
                         f"tu arrives vers {_clock(arrival(d))}.", [d])
        if not deps:
            raise UserError(f"Je ne trouve pas de trajet direct vers {destination} à cette heure-là.")
        d = deps[0]
        return reply(f"{intro}, rien n'arrive avant {_clock(moment)}. Le premier {d['pattern']['line']} est à "
                     f"{_clock(d['at'])}, il arrive vers {_clock(arrival(d))}.", [d])

    start = max(moment, now)
    deps = [d for d in _departures(patterns, table, now, start)
            if not destination or _travel(d, destination) is not None]
    if not deps:
        raise UserError(f"Je ne trouve pas de {what or 'départ'} à ce moment-là.")

    # None left in this STIB day: say so, then the first ones of the next day
    tonight = [d for d in deps if _service_day(d["at"]) == _service_day(start)]
    clock, intro = kind == "after" and not past, ""
    over = not tonight
    if over:
        first_day = _service_day(deps[0]["at"])
        tonight = [d for d in deps if _service_day(d["at"]) == first_day]
        when = "cette nuit" if start.hour < NIGHT_END else "ce soir" if start.hour >= 18 else "aujourd'hui"
        asked = _day_name(_service_day(start), now)
        when = when if start.date() == now.date() or not asked else asked + (" soir" if start.hour >= 18 else "")
        clock = True

    # One departure per direction, or the next two when there is only one direction
    if destination or len(ways) == 1:
        chosen = tonight[:2]
    else:
        chosen = [next(d for d in tonight if _way(d) == w) for w in {_way(d) for d in tonight}]
        chosen = sorted(chosen, key=lambda d: d["at"])[:4]
    one_way = destination or len(ways) == 1

    parts, before = [], None
    for i, d in enumerate(chosen):
        name = d["pattern"]["line"]
        first = over or clock
        subject = "" if name == before else f"le {'premier ' if first and not i else ''}{name} "
        verb = ("est " if clock else "passe ") if not i else ""
        to = "" if destination or (one_way and i and d["terminus"] == chosen[0]["terminus"]) else f" vers {d['terminus']}"
        parts.append(f"{subject}{verb}{_said(d, now, clock)}{to}")
        before = name
    body = (", puis " if one_way else ", et ").join(parts)

    if over:
        day = _day_name(chosen[0]["at"].date(), now)
        body = body.replace(f"le premier {chosen[0]['pattern']['line']} est", f"le premier {day} est".replace("  ", " "), 1) \
            if what else (f"{day}, {body}" if day else body)
        intro = f"Il n'y a plus de {what} {when}. " if what else f"Il n'y a plus rien {when}. "
        say = intro + _sentence_case(body)
    else:
        if past:
            intro = f"{_clock(moment)}, c'est déjà passé. "
        lead = []
        if clock:
            day = _day_name(moment.date(), now)
            timed = p.get("depart_after") or p.get("in_minutes")
            lead.append(" ".join(x for x in (day, f"après {_clock(moment)}" if timed else "") if x))
        elif not chosen[0]["live"]:
            lead.append("d'après l'horaire prévu")
        if destination:
            lead.append(f"pour {destination}")
        say = intro + _sentence_case(", ".join([x for x in lead if x] + [body]))
        if not one_way and len(lines) == 1:
            for w in ways - {_way(d) for d in tonight}:
                later = next((d for d in deps if _way(d) == w), None)
                if later:
                    say += f". Il n'y en a plus vers {later['terminus']}"
    return reply(say + ".", chosen)


# ---------------------------------------------------------------- HTTP server
ROUTES = {
    "/health": lambda p: {"lms": bool(lms(["serverstatus", 0, 0]).get("version"))},
    "/players": lambda p: {"players": [{"name": x["name"], "connected": x["connected"]} for x in players()]},
    "/play": r_play,
    "/find": r_find,
    "/my_library": r_my_library,
    "/follow": r_follow,
    "/unfollow": r_unfollow,
    "/recent": r_recent,
    "/control": r_control,
    "/transport": r_transport,
    "/yt/menu": r_yt_menu,
}


class Handler(BaseHTTPRequestHandler):
    def do_HEAD(self):
        self.do_GET(head=True)

    def do_GET(self, head=False):
        u = urllib.parse.urlsplit(self.path)
        path = u.path.rstrip("/") or "/"
        params = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items() if v and v[0].strip()}
        local = self.client_address[0] in ("127.0.0.1", "::1", "::ffff:127.0.0.1")
        if not local and path not in ("/yt/audio", "/yt/menu.opml", "/yt/show.opml"):
            return self.reply(403, {"ok": False, "error": "Accès réservé au Pi.", "say": "Accès réservé au Pi."})
        if path in ("/yt/menu.opml", "/yt/show.opml"):
            return self.yt_opml(path, params, head)
        if path == "/yt/audio":
            return self.yt_audio(params, head)
        route = ROUTES.get(path)
        if not route:
            return self.reply(404, {"ok": False, "error": f"Route inconnue : {u.path}"})
        try:
            self.reply(200, {"ok": True, **route(params)})
        except UserError as e:
            self.reply(200, {"ok": False, "say": str(e), "error": str(e)})
        except Exception as e:  # noqa: BLE001
            self.reply(500, {"ok": False, "say": "Il y a eu un problème technique.",
                             "error": f"internal error: {e!r}"})

    def yt_opml(self, path, params, head):
        try:
            text_ = opml_menu() if path == "/yt/menu.opml" else opml_show(params.get("show"))
        except UserError as e:
            text_ = opml("YouTube", [f'<outline text={xattr("Erreur : " + str(e))}/>'])
        body = text_.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/x-opml; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def yt_audio(self, params, head):
        # Re-encoded to MP3 (see ffmpeg_audio): YouTube's fragmented DASH/AAC isn't decoded by
        # Squeezebox players (shows 0 Kbps, no sound). The resulting stream isn't pre-sized, so
        # players can't seek within it (no Content-Length/Range).
        try:
            proc, first = yt_audio_source(params.get("id"))
        except (UserError, IndexError) as e:
            return self.reply(502, {"ok": False, "error": str(e)})
        self.send_response(200)
        self.send_header("Content-Type", "audio/mpeg")
        self.end_headers()
        if head:
            proc.terminate()
            return
        try:
            self.wfile.write(first)
            while True:
                chunk = proc.stdout.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            proc.terminate()

    def reply(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        print("%s %s" % (self.address_string(), fmt % args), flush=True)


if __name__ == "__main__":
    print(f"lms-tools on http://{LISTEN}:{PORT} -> {LMS_URL}", flush=True)
    threading.Thread(target=migrate_own_feeds, daemon=True).start()
    threading.Thread(target=Listener().run, daemon=True).start()
    threading.Thread(target=_keep_timetable_fresh, daemon=True).start()
    ThreadingHTTPServer((LISTEN, PORT), Handler).serve_forever()
