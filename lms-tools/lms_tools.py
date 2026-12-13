#!/usr/bin/env python3
"""
lms-tools — petit service HTTP local qui expose LMS (favoris, bibliothèque, podcasts)
sous forme de réponses JSON courtes, pour les outils de l'assistant Home Assistant.

Aucune dépendance : Python 3 standard (Debian 12 : python3.11).
Écoute par défaut sur 127.0.0.1:8765 (uniquement le Pi lui-même).

Routes (GET, paramètres en query string) :
  /health
  /players
  /favorites                          lister les stations favorites
  /favorites/play?name=&player=       lancer une station favorite
  /music/albums?artist=&composer=&genre=&q=
  /music/artists?role=composer        (role optionnel)
  /music/genres
  /music/play?album=&artist=&player=  lancer un album
  /podcasts                           podcasts suivis (LMS + ajoutés ici)
  /podcasts/episodes?podcast=&limit=  derniers épisodes
  /podcasts/play?podcast=&episode=&player=   episode=1 -> le plus récent
  /podcasts/search?q=                 recherche sur Internet (annuaire Apple Podcasts)
  /podcasts/add?n=|feed=&name=        ajouter (n = numéro dans la dernière recherche)
  /podcasts/remove?podcast=           ne plus suivre un podcast (retiré de LMS)
  /yt/shows                           entrées YouTube (émissions : recherche, playlist ou chaîne)
  /yt/episodes?show=&limit=           épisodes d'une entrée
  /yt/play?show=&episode=&player=     lancer un épisode (n° ou titre)
  /yt/search?q=   /yt/playnow?q=&player=   chercher, jouer tout de suite (n°, adresse ou recherche)
  /yt/add?name=&source=&filter=   /yt/remove?show=   gérer les entrées
  /yt/menu                            ajoute le favori LMS « YouTube » (menu sur la Radio)
  /yt/menu.opml /yt/show.opml /yt/audio   menus et audio pour les lecteurs (réseau local)
  /podcasts/info?podcast=             détails (nom d'un podcast suivi, ou numéro/nom d'un résultat de recherche)
"""
import difflib
import email.utils
import html
import json
import os
import re
import subprocess
import time
import threading
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape as xesc
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# ---------------------------------------------------------------- configuration
LMS_URL = os.environ.get("LMS_URL", "http://127.0.0.1:9000/jsonrpc.js")
LISTEN = os.environ.get("LISTEN", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8765"))
DEFAULT_PLAYER = os.environ.get("DEFAULT_PLAYER", "Radio")
STATE_DIR = os.environ.get("STATE_DIRECTORY") or os.path.expanduser("~/.local/state/lms-tools")
LMS_PODCAST_PREFS = os.environ.get(
    "LMS_PODCAST_PREFS", "/var/lib/squeezeboxserver/prefs/plugin/podcast.prefs")
COUNTRY = os.environ.get("PODCAST_COUNTRY", "FR")
# Relais pour les URL d'épisodes que LMS ne sait pas lire directement (ex. Radio France, erreur 426).
# Gabarit avec {url} (brut) ou {url_q} (encodé). Vide = pas de relais.
PODRELAY_TEMPLATE = os.environ.get("PODRELAY_TEMPLATE", "")
# Flux Radio France lus à travers podrelay (qui réécrit les épisodes pour LMS). Vide = désactivé.
PODRELAY_FEED = os.environ.get("PODRELAY_FEED", "http://127.0.0.1:9080/feed?url={url}")
PODRELAY_HOSTS = [h.strip() for h in os.environ.get("PODRELAY_HOSTS", "radiofrance").split(",") if h.strip()]
UA = "lms-tools/1.0"
# Adresse sous laquelle les lecteurs joignent ce service (épisodes YouTube). LISTEN=0.0.0.0 pour le réseau local.
PUBLIC_HOST = os.environ.get("PUBLIC_HOST", "127.0.0.1")
YTDLP = os.environ.get("YTDLP", "yt-dlp")
FFMPEG = os.environ.get("FFMPEG", "ffmpeg")
YT_SHOWS = os.path.join(STATE_DIR, "youtube.json")
YT_DEFAULT = [{"name": "Énigmes et aventures", "source": "Enigmes et aventures pièces policières",
               "filter": "Enigmes et aventures"}]
OWN_PODCASTS = os.path.join(STATE_DIR, "podcasts.json")
LMS_PODCAST_PAGE = LMS_URL.rsplit("/", 1)[0] + "/settings/server/plugins/Podcast/settings/basic.html"

_lock = threading.Lock()
_last_search = []


class UserError(Exception):
    """Erreur à renvoyer telle quelle à l'assistant (message en français)."""


# ---------------------------------------------------------------- utilitaires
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
    """Trouve l'élément le plus proche (tolère accents, casse, fautes de transcription)."""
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


ITUNES = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"


def text(s, limit=300):
    """Texte brut court (sans HTML) pour les réponses vocales."""
    s = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", str(s or "")))).strip()
    return s if len(s) <= limit else s[:limit].rsplit(" ", 1)[0] + "…"


def names_list(items, key="name", limit=15):
    return ", ".join(str(i.get(key)) for i in items[:limit])


# ---------------------------------------------------------------- lecteurs
def players():
    res = lms(["players", 0, 50])
    return [{"name": p.get("name"), "id": p.get("playerid"), "connected": bool(int(p.get("connected", 0) or 0))}
            for p in res.get("players_loop", [])]


def get_player(name):
    ps = players()
    p = find(name or DEFAULT_PLAYER, ps)
    if not p:
        raise UserError(f"Lecteur « {name or DEFAULT_PLAYER} » inconnu. Lecteurs : {names_list(ps)}.")
    if not p["connected"]:
        raise UserError(f"Le lecteur {p['name']} n'est pas connecté à LMS (appareil éteint ou hors réseau).")
    lms(["power", 1], p["id"])
    return p


# ---------------------------------------------------------------- favoris
def favorites(item_id=None, depth=0):
    cmd = ["favorites", "items", 0, 200, "want_url:1"]
    if item_id:
        cmd.append(f"item_id:{item_id}")
    out = []
    for it in lms(cmd).get("loop_loop", []):
        if f":{PORT}/yt/" in str(it.get("url") or ""):
            continue  # favori « YouTube » : c'est un menu, pas une station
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
    """Presets (boutons 1-6) des lecteurs, ex. Squeezebox Radio. Stockés dans les préférences du lecteur."""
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
    """Presets des lecteurs + favoris LMS, sans doublons de nom."""
    out = presets()
    names = {norm(s["name"]) for s in out}
    for f in favorites():
        if norm(f["name"]) not in names:
            out.append(f)
    return out


def r_favorites(p):
    st = stations()
    return {"stations": [s["name"] for s in st], "nombre": len(st)}


def r_favorites_play(p):
    st = stations()
    sel = (p.get("name") or "").strip()
    m = re.fullmatch(r"(?:preset|bouton|numero|n)?\s*(\d)", norm(sel))
    f = next((s for s in st if m and s.get("preset") == int(m.group(1))), None) or find(sel, st)
    if not f:
        raise UserError(f"Station « {sel} » introuvable. Stations : {names_list(st)}.")
    pl = get_player(p.get("player"))
    if f.get("url"):
        lms(["playlist", "play", f["url"], f["name"]], pl["id"])
    else:
        lms(["favorites", "playlist", "play", f"item_id:{f['id']}"], pl["id"])
    return {"lecture": f["name"], "lecteur": pl["name"]}


# ---------------------------------------------------------------- musique
def lookup(kind, name, extra=()):
    """kind = artists | genres -> {'name','id'} le plus proche."""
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
        out.append({"album": a.get("album"), "artiste": a.get("artist"),
                    "annee": year if year not in (None, "", 0, "0") else None, "id": a.get("id")})
    return out


def r_albums(p):
    al = albums(p.get("artist"), p.get("composer"), p.get("genre"), p.get("q"))
    return {"albums": [{k: v for k, v in a.items() if k != "id" and v} for a in al], "nombre": len(al)}


def r_artists(p):
    cmd = ["artists", 0, 1000]
    if norm(p.get("role")).startswith("compos"):
        cmd.append("role_id:COMPOSER")
    return {"artistes": [x.get("artist") for x in lms(cmd).get("artists_loop", [])]}


def r_genres(p):
    return {"genres": [x.get("genre") for x in lms(["genres", 0, 500]).get("genres_loop", [])]}


def r_music_play(p):
    al = albums(artist=p.get("artist"))
    a = find(p.get("album"), al, key="album")
    if not a:
        raise UserError(f"Album « {p.get('album')} » introuvable.")
    pl = get_player(p.get("player"))
    lms(["playlistcontrol", "cmd:load", f"album_id:{a['id']}"], pl["id"])
    return {"lecture": a["album"], "artiste": a["artiste"], "lecteur": pl["name"]}


# ---------------------------------------------------------------- podcasts
def lms_feeds():
    """Abonnements du plugin Podcasts de LMS (lecture seule du fichier de préférences)."""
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
    """Relève les champs (et leurs valeurs actuelles) du formulaire de réglages LMS."""

    def __init__(self):
        super().__init__()
        self.fields, self._select, self._options, self._in_form = [], None, [], False
        self.deletes, self._row = [], []   # (valeur, texte de la ligne) des cases « supprimer »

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
    """Ajoute un flux au plugin Podcasts de LMS, comme le formulaire de sa page de réglages
    (en renvoyant tous les réglages actuels tels quels). Radio France passe par podrelay."""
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
    """Retire un flux du plugin Podcasts de LMS en cochant SA case « supprimer » (repérée par le texte
    de sa ligne : adresse ou nom). Refuse s'il y a la moindre ambiguïté."""
    page = http_get(LMS_PODCAST_PAGE).decode("utf-8", "replace")
    form = _FormFields()
    form.feed(page)
    rows = [(v, norm(" ".join(r))) for v, r in form.deletes]
    by_url = [v for v, txt in rows if norm(feed) in txt or norm(feed_url(feed)) in txt]
    hits = by_url or [v for v, txt in rows if norm(name) and norm(name) in txt]
    if len(hits) != 1:
        raise UserError("Je ne parviens pas à repérer ce podcast sans ambiguïté dans LMS ; "
                        "retirez-le depuis Paramètres > Avancé > Podcasts.")
    before = {unrelay(f["feed"]) for f in lms_feeds()}
    fields = [(k, v) for k, v in form.fields if k not in ("newfeed", "delete", "saveSettings")]
    fields += [("delete", hits[0]), ("saveSettings", "1")]
    req = urllib.request.Request(LMS_PODCAST_PAGE, data=urllib.parse.urlencode(fields).encode(),
                                 headers={"User-Agent": UA, "Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=60):
        pass
    check = html.unescape(http_get(LMS_PODCAST_PAGE).decode("utf-8", "replace"))
    if feed in check or feed_url(feed) in check:
        raise UserError("LMS n'a pas retiré le podcast.")
    return before


def r_podcast_remove(p):
    pod = get_podcast(p.get("podcast"))
    lms_remove_feed(pod["feed"], pod["name"])
    with _lock:
        save_own([f for f in own_feeds() if unrelay(f["feed"]) != pod["feed"]])
    return {"retire": pod["name"]}


def migrate_own_feeds():
    """Transfère dans LMS les podcasts ajoutés par une ancienne version (liste locale)."""
    own = own_feeds()
    if not own:
        return
    in_lms = {unrelay(f["feed"]) for f in lms_feeds()}
    left = []
    for f in own:
        try:
            if unrelay(f["feed"]) not in in_lms:
                lms_add_feed(f["feed"])
            print(f"migré vers LMS : {f.get('name')}", flush=True)
        except (UserError, OSError) as e:
            print(f"migration impossible pour {f.get('name')} : {e}", flush=True)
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
                    "desc": text(it.findtext("description") or it.findtext(ITUNES + "summary"))})
    eps.sort(key=lambda e: e["dt"].timestamp() if e["dt"] else 0, reverse=True)
    for i, e in enumerate(eps, 1):
        e["n"] = i
        e["date"] = e["dt"].strftime("%Y-%m-%d") if e["dt"] else None
    return (ch.findtext("title") or "").strip(), eps


def feed_info(feed):
    root = ET.fromstring(http_get(feed_url(feed)))
    ch = root.find("channel")
    return {"auteur": text(ch.findtext(ITUNES + "author")) if ch is not None else None,
            "description": text((ch.findtext("description") or ch.findtext(ITUNES + "summary")) if ch is not None else "", 600)}


def get_podcast(name):
    pods = all_podcasts()
    if not pods:
        raise UserError("Aucun podcast suivi pour l'instant.")
    pod = find(name, pods)
    if not pod:
        raise UserError(f"Podcast « {name} » introuvable. Podcasts suivis : {names_list(pods)}.")
    return pod


def feed_url(feed):
    """Adresse à lire pour un flux : via podrelay pour Radio France, sinon telle quelle."""
    if PODRELAY_FEED and any(h in urllib.parse.urlparse(feed).netloc for h in PODRELAY_HOSTS):
        return PODRELAY_FEED.format(url=feed, url_q=urllib.parse.quote(feed, safe=""))
    return feed


def unrelay(feed):
    """Adresse d'origine d'un flux, même s'il est enregistré sous sa forme podrelay."""
    m = re.match(r"https?://(?:127\.0\.0\.1|localhost)(?::\d+)?/feed\?url=(.+)$", feed or "")
    return urllib.parse.unquote(m.group(1)) if m else feed


def relay(url):
    if PODRELAY_TEMPLATE and any(h in urllib.parse.urlparse(url).netloc for h in PODRELAY_HOSTS):
        return PODRELAY_TEMPLATE.format(url=url, url_q=urllib.parse.quote(url, safe=""))
    return url


def r_podcasts(p):
    pods = all_podcasts()
    return {"podcasts": [x["name"] for x in pods], "nombre": len(pods)}


def r_episodes(p):
    pod = get_podcast(p.get("podcast"))
    limit = max(1, min(int(p.get("limit") or 5), 20))
    _, eps = parse_feed(pod["feed"])
    return {"podcast": pod["name"],
            "episodes": [{"n": e["n"], "titre": e["title"], "date": e["date"]} for e in eps[:limit]]}


def r_podcast_play(p):
    pod = get_podcast(p.get("podcast"))
    _, eps = parse_feed(pod["feed"])
    if not eps:
        raise UserError(f"Aucun épisode trouvé pour {pod['name']}.")
    ep = None
    sel = (p.get("episode") or "1").strip()
    if sel.isdigit():
        n = int(sel)
        ep = eps[n - 1] if 1 <= n <= len(eps) else None
    else:
        ep = find(sel, eps, key="title")
    if not ep:
        raise UserError(f"Épisode « {sel} » introuvable pour {pod['name']}.")
    pl = get_player(p.get("player"))
    lms(["playlist", "play", relay(ep["url"]), ep["title"]], pl["id"])
    return {"lecture": ep["title"], "date": ep["date"], "podcast": pod["name"], "lecteur": pl["name"]}


def fyyd_search(title):
    """Annuaire fyyd.de : fournit l'adresse du flux RSS (que l'annuaire Apple omet parfois)."""
    url = "https://api.fyyd.de/0.2/search/podcast?" + urllib.parse.urlencode({"title": title, "count": 10})
    try:
        data = json.loads(http_get(url)).get("data") or []
    except (OSError, ValueError):
        return []
    return [{"name": d.get("title"), "auteur": d.get("author"), "feed": d.get("xmlURL")}
            for d in data if d.get("title") and d.get("xmlURL")]


def r_search(p):
    q = (p.get("q") or "").strip()
    if not q:
        raise UserError("Que faut-il chercher ?")
    url = "https://itunes.apple.com/search?" + urllib.parse.urlencode(
        {"media": "podcast", "entity": "podcast", "country": COUNTRY, "limit": 8, "term": q})
    try:
        data = json.loads(http_get(url))
    except (OSError, ValueError) as e:
        raise UserError(f"Recherche impossible ({e}).")
    # Apple ne fournit pas toujours l'adresse du flux (ex. Radio France) : elle sera retrouvée à l'ajout.
    res = [{"n": i, "name": r.get("collectionName"), "auteur": r.get("artistName"), "feed": r.get("feedUrl")}
           for i, r in enumerate((x for x in data.get("results", []) if x.get("collectionName")), 1)]
    if not res:
        res = [{"n": i, "name": f["name"], "auteur": f.get("auteur"), "feed": f["feed"]}
               for i, f in enumerate(fyyd_search(q)[:8], 1)]
    with _lock:
        _last_search[:] = res
    return {"resultats": [{k: v for k, v in r.items() if k != "feed"} for r in res], "nombre": len(res)}


RF_STATIONS = {"france culture": "franceculture", "france inter": "franceinter",
               "france musique": "francemusique", "fip": "fip", "franceinfo": "franceinfo",
               "france info": "franceinfo", "mouv": "mouv"}


def radiofrance_feed(name, author):
    """Flux d'un podcast Radio France, lu sur sa page radiofrance.fr/<station>/podcasts/<nom>."""
    a = norm(author)
    stations = [v for k, v in RF_STATIONS.items() if k in a]
    if not stations and "radio france" in a:
        stations = list(dict.fromkeys(RF_STATIONS.values()))
    slug = norm(name).replace(" ", "-")
    for st in stations:
        url = f"https://www.radiofrance.fr/{st}/podcasts/{slug}"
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
    """Adresse du flux RSS : Apple, sinon annuaire fyyd, sinon page Radio France."""
    if hit.get("feed"):
        return hit["feed"]
    f = find(hit["name"], fyyd_search(hit["name"]))
    feed = f["feed"] if f else radiofrance_feed(hit["name"], hit.get("auteur"))
    if not feed:
        raise UserError(f"Impossible de trouver le flux RSS de « {hit['name']} ». "
                        "Donnez-moi l'adresse du flux pour l'ajouter directement.")
    hit["feed"] = feed
    return feed


def r_info(p):
    """Détails d'un podcast : suivi, ou résultat de la dernière recherche (numéro ou nom)."""
    sel = (p.get("podcast") or "").strip()
    with _lock:
        last = list(_last_search)
    hit = None
    if sel.isdigit():
        n = int(sel)
        hit = last[n - 1] if 1 <= n <= len(last) else None
    else:
        hit = find(sel, all_podcasts()) or find(sel, last)
        if not hit:
            found = fyyd_search(sel)
            hit = find(sel, found)
    if not hit:
        raise UserError(f"Podcast « {sel} » introuvable (ni suivi, ni dans la dernière recherche).")
    feed = resolve_feed(hit)
    try:
        info = feed_info(feed)
        title, eps = parse_feed(feed)
    except (OSError, ET.ParseError, UserError) as e:
        raise UserError(f"Flux du podcast illisible ({e}).")
    suivi = any(x["feed"] == feed for x in all_podcasts())
    return {"podcast": hit.get("name") or title, "auteur": info["auteur"] or hit.get("auteur"),
            "description": info["description"], "suivi": suivi, "nombre_episodes": len(eps),
            "derniers_episodes": [{"titre": e["title"], "date": e["date"], "resume": text(e["desc"], 200)}
                                  for e in eps[:5]]}


def r_add(p):
    feed, name = (p.get("feed") or "").strip(), (p.get("name") or "").strip()
    if (p.get("n") or "").strip().lower().startswith("http"):
        feed = p["n"].strip()
    if not feed:
        with _lock:
            last = list(_last_search)
        if not last:
            raise UserError("Faites d'abord une recherche de podcast.")
        sel = (p.get("n") or name).strip()
        hit = last[int(sel) - 1] if sel.isdigit() and 1 <= int(sel) <= len(last) else find(sel, last)
        if not hit:
            raise UserError(f"« {sel} » ne correspond à aucun résultat de la dernière recherche.")
        feed, name = resolve_feed(hit), hit["name"]
    title, eps = parse_feed(feed)  # vérifie que le flux est lisible
    name = name or title or feed
    if any(x["feed"] == feed for x in all_podcasts()):
        return {"deja_suivi": name}
    with _lock:
        lms_add_feed(feed)
    return {"ajoute": name, "episodes_disponibles": len(eps), "visible_sur_la_radio": True}



# ---------------------------------------------------------------- YouTube (espace à part)
# Entrées YouTube = émissions définies par une recherche, une playlist ou une chaîne.
# Sur la Radio : favori LMS « YouTube » -> menu OPML servi ici (entrées -> épisodes -> lecture).
_yt_urls = {}       # id vidéo -> (adresse audio, horodatage)
_yt_eps = {}        # slug -> (épisodes, horodatage)
_yt_last = []       # derniers résultats de recherche YouTube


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
    """Recherche -> ytsearch ; adresse de chaîne -> ses vidéos ; playlist -> telle quelle."""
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
        eps.append({"n": len(eps) + 1, "id": vid, "titre": ep, "duree": e.get("duration")})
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
    """Réencode en MP3 l'audio DASH/AAC fragmenté de YouTube, que les Squeezebox ne décodent pas."""
    return subprocess.Popen(
        [FFMPEG, "-nostdin", "-loglevel", "error", "-user_agent", "Mozilla/5.0",
         "-reconnect", "1", "-reconnect_streamed", "1", "-rw_timeout", "15000000",
         "-i", src, "-vn", "-f", "mp3", "-codec:a", "libmp3lame", "-b:a", "128k", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def yt_audio_source(vid):
    """Résout l'audio YouTube en flux MP3 (voir ffmpeg_audio) ; réessaie une fois avec une adresse fraîche."""
    err = "échec"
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


def video_id(s):
    m = re.search(r"(?:v=|youtu\.be/|/shorts/|/live/)([\w-]{11})", s or "")
    return m.group(1) if m else None


def mmss(sec):
    if not sec:
        return None
    sec = int(sec)
    return f"{sec // 3600}h{sec % 3600 // 60:02d}" if sec >= 3600 else f"{sec // 60} min"


# --- routes assistant
def r_yt_shows(p):
    return {"entrees": [{"nom": s["name"], "source": s["source"]} for s in yt_shows()]}


def r_yt_episodes(p):
    sh = get_show(p.get("show"))
    limit = max(1, min(int(p.get("limit") or 10), 50))
    eps = yt_episodes(sh)
    return {"entree": sh["name"], "nombre": len(eps),
            "episodes": [{"n": e["n"], "titre": e["titre"], "duree": mmss(e["duree"])} for e in eps[:limit]]}


def r_yt_play(p):
    sh = get_show(p.get("show"))
    eps = yt_episodes(sh)
    sel = (p.get("episode") or "1").strip()
    ep = eps[int(sel) - 1] if sel.isdigit() and 1 <= int(sel) <= len(eps) else (None if sel.isdigit() else find(sel, eps, key="titre"))
    if not ep:
        raise UserError(f"Épisode « {sel} » introuvable dans {sh['name']}.")
    pl = yt_play(ep["id"], ep["titre"], p.get("player"))
    return {"lecture": ep["titre"], "entree": sh["name"], "lecteur": pl["name"]}


def r_yt_search(p):
    q = (p.get("q") or "").strip()
    if not q:
        raise UserError("Que faut-il chercher sur YouTube ?")
    data = json.loads(ytdlp(["--flat-playlist", "-J", f"ytsearch10:{q}"]))
    res = [{"n": i, "titre": e.get("title"), "chaine": e.get("channel") or e.get("uploader"),
            "duree": mmss(e.get("duration")), "id": e.get("id")}
           for i, e in enumerate((x for x in data.get("entries") or [] if x.get("id")), 1)]
    with _lock:
        _yt_last[:] = res
    return {"resultats": [{k: v for k, v in r.items() if k != "id" and v} for r in res], "nombre": len(res)}


def r_yt_playnow(p):
    """Joue tout de suite : numéro d'un résultat de recherche, adresse de vidéo, ou recherche."""
    sel = (p.get("q") or "").strip()
    if not sel:
        raise UserError("Que faut-il jouer ?")
    with _lock:
        last = list(_yt_last)
    vid, title = video_id(sel), None
    if vid:
        title = "YouTube"
    elif sel.isdigit() and last and 1 <= int(sel) <= len(last):
        vid, title = last[int(sel) - 1]["id"], last[int(sel) - 1]["titre"]
    else:
        data = json.loads(ytdlp(["--flat-playlist", "-J", f"ytsearch1:{sel}"]))
        e = next(iter(data.get("entries") or []), None)
        if not e:
            raise UserError(f"Rien trouvé sur YouTube pour « {sel} ».")
        vid, title = e["id"], e.get("title") or sel
    pl = yt_play(vid, title, p.get("player"))
    return {"lecture": title, "lecteur": pl["name"]}


def r_yt_add(p):
    name, source = (p.get("name") or "").strip(), (p.get("source") or "").strip()
    if not name:
        raise UserError("Quel nom donner à cette entrée ?")
    source = source or name
    flt = (p.get("filter") or ("" if source.lower().startswith("http") else name)).strip()
    show = {"name": name, "source": source, "filter": flt}
    _yt_eps.pop(slug(name), None)
    n = len(yt_episodes(show))
    if not n:
        raise UserError(f"Aucun épisode trouvé sur YouTube pour « {source} ».")
    save_yt_shows([s for s in yt_shows() if slug(s["name"]) != slug(name)] + [show])
    return {"ajoute": name, "episodes": n}


def r_yt_remove(p):
    sh = get_show(p.get("show"))
    save_yt_shows([s for s in yt_shows() if slug(s["name"]) != slug(sh["name"])])
    return {"retire": sh["name"]}


def r_yt_menu(p):
    """Ajoute (une fois) le favori LMS « YouTube » qui ouvre le menu des entrées sur la Radio."""
    url = f"http://127.0.0.1:{PORT}/yt/menu.opml"
    for it in lms(["favorites", "items", 0, 200, "want_url:1"]).get("loop_loop", []):
        if it.get("url") == url:
            return {"favori": "déjà présent"}
    lms(["favorites", "add", f"url:{url}", "title:YouTube", "type:link", "hasitems:1"])
    return {"favori": "ajouté"}


# --- menus OPML pour la Radio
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
        label = e["titre"] + (f" ({mmss(e['duree'])})" if e["duree"] else "")
        url = f"http://{PUBLIC_HOST}:{PORT}/yt/audio?id={e['id']}"
        items.append(f'<outline text={xattr(label)} type="audio" URL={xattr(url)}/>')
    return opml(sh["name"], items)


def xattr(v):
    from xml.sax.saxutils import quoteattr
    return quoteattr(str(v))


# ---------------------------------------------------------------- serveur HTTP
ROUTES = {
    "/health": lambda p: {"lms": bool(lms(["serverstatus", 0, 0]).get("version"))},
    "/players": lambda p: {"lecteurs": [{"name": x["name"], "connecte": x["connected"]} for x in players()]},
    "/favorites": r_favorites,
    "/favorites/play": r_favorites_play,
    "/music/albums": r_albums,
    "/music/artists": r_artists,
    "/music/genres": r_genres,
    "/music/play": r_music_play,
    "/podcasts": r_podcasts,
    "/podcasts/episodes": r_episodes,
    "/podcasts/play": r_podcast_play,
    "/podcasts/search": r_search,
    "/podcasts/add": r_add,
    "/podcasts/info": r_info,
    "/podcasts/remove": r_podcast_remove,
    "/yt/shows": r_yt_shows,
    "/yt/episodes": r_yt_episodes,
    "/yt/play": r_yt_play,
    "/yt/search": r_yt_search,
    "/yt/playnow": r_yt_playnow,
    "/yt/add": r_yt_add,
    "/yt/remove": r_yt_remove,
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
            return self.reply(403, {"ok": False, "erreur": "Accès réservé au Pi."})
        if path in ("/yt/menu.opml", "/yt/show.opml"):
            return self.yt_opml(path, params, head)
        if path == "/yt/audio":
            return self.yt_audio(params, head)
        route = ROUTES.get(path)
        if not route:
            return self.reply(404, {"ok": False, "erreur": f"Route inconnue : {u.path}"})
        try:
            self.reply(200, {"ok": True, **route(params)})
        except UserError as e:
            self.reply(200, {"ok": False, "erreur": str(e)})
        except Exception as e:  # noqa: BLE001
            self.reply(500, {"ok": False, "erreur": f"Erreur interne : {e!r}"})

    def yt_opml(self, path, params, head):
        try:
            text = opml_menu() if path == "/yt/menu.opml" else opml_show(params.get("show"))
        except UserError as e:
            text = opml("YouTube", [f'<outline text={xattr("Erreur : " + str(e))}/>'])
        body = text.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/x-opml; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def yt_audio(self, params, head):
        # Réencodage en MP3 (voir ffmpeg_audio) : le DASH/AAC fragmenté de YouTube n'est pas
        # décodé par les Squeezebox (0 Kbps affiché, aucun son). Le flux résultant n'étant pas
        # pré-dimensionné, les lecteurs ne peuvent pas s'y positionner (pas de Content-Length/Range).
        try:
            proc, first = yt_audio_source(params.get("id"))
        except (UserError, IndexError) as e:
            return self.reply(502, {"ok": False, "erreur": str(e)})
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
    print(f"lms-tools sur http://{LISTEN}:{PORT} -> {LMS_URL}", flush=True)
    threading.Thread(target=migrate_own_feeds, daemon=True).start()
    ThreadingHTTPServer((LISTEN, PORT), Handler).serve_forever()
