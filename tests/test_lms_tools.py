"""Offline tests for lms-tools: LMS, YouTube, and the directories are all simulated.

Run from the repo root:  python3 -m unittest discover -s tests -v
"""
import contextlib
import datetime
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.parse

os.environ["STATE_DIRECTORY"] = tempfile.mkdtemp(prefix="lms-tools-test-")
os.environ["LMS_PODCAST_PREFS"] = "/nonexistent"
os.environ["PUBLIC_HOST"] = "192.168.0.241"
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lms-tools"))
import lms_tools as t  # noqa: E402

PRESETS = [{"URL": "http://icecast.radiofrance.fr/fip-hifi.aac", "type": "audio", "text": "FIP (AAC)"},
           {"URL": "http://icecast.radiofrance.fr/franceinter-hifi.aac", "type": "audio", "text": "France Inter (AAC)"},
           None, None]
RSS = b"""<?xml version="1.0"?><rss xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd" version="2.0"><channel>
<title>Les pieds sur terre</title><itunes:author>France Culture</itunes:author><description>Reportages.</description>
<item><title>Ancien</title><pubDate>Mon, 01 Dec 2026 10:00:00 +0100</pubDate><enclosure url="https://media.radiofrance-podcast.net/a.mp3"/></item>
<item><title>R\xc3\xa9cent sur Nietzsche</title><pubDate>Fri, 12 Dec 2026 10:00:00 +0100</pubDate><enclosure url="https://media.radiofrance-podcast.net/b.mp3"/></item>
</channel></rss>"""
YT_SEARCH = {"entries": [
    {"id": "Z5XOwaZkuZ0", "title": "Enigmes et aventures : « Flic-Flac » (Les pièces policières du lundi soir) - Single",
     "duration": 3697},
    {"id": "lVL0dH9iqFs", "title": 'Enigmes et aventures: "Mauvais contact" (Les pièces policières du lundi soir)'},
    {"id": "A5LJ9UrDNkE", "title": 'Riddles and Adventures: "Cast Shadow"'},
    {"id": "dupdup12345", "title": "Énigmes et Aventures: « Flic-flac »"}]}


class FakeLMS:
    def __init__(self):
        self.calls = []
        self.status = {"power": 1, "mode": "play", "mixer volume": 30, "remote": 1,
                       "playlist_tracks": 1, "playlist_cur_index": 0,
                       "current_title": "France Culture", "playlist_loop": [{"title": "Les Matins"}]}

    def __call__(self, cmd, player=""):
        self.calls.append((player, cmd))
        c = cmd[0]
        if c == "players":
            return {"players_loop": [{"name": "Radio", "playerid": "aa:01", "connected": 1},
                                     {"name": "Cinéma", "playerid": "aa:03", "connected": 0}]}
        if c == "playerpref":
            return {"_p2": PRESETS if player == "aa:01" else []}
        if c == "favorites" and cmd[1] == "items":
            return {"loop_loop": [{"id": "y.0", "name": "YouTube", "hasitems": 1,
                                   "url": f"http://127.0.0.1:{t.PORT}/yt/menu.opml"}]}
        if c == "albums":
            return {"albums_loop": [{"id": 10, "album": "Kind of Blue", "artist": "Miles Davis", "year": "1959"}]}
        if c == "artists":
            return {"artists_loop": [{"id": 5, "artist": "Miles Davis"}]}
        if c == "genres":
            return {"genres_loop": [{"id": 1, "genre": "Jazz"}]}
        if c == "status":
            return dict(self.status)
        return {}

    def sent(self, *prefix):
        return [c for p, c in self.calls if c[:len(prefix)] == list(prefix)]

    def played(self):
        return [c for p, c in self.calls if c[0] in ("playlist", "playlistcontrol", "favorites") and c[1] != "items"]


class Base(unittest.TestCase):
    def setUp(self):
        self.lms = FakeLMS()
        self._saved = (t.lms, t.http_get, t.ytdlp, t.lms_feeds)
        t.lms = self.lms
        t.http_get = lambda url, timeout=20: RSS
        t.ytdlp = lambda args, timeout=120: (json.dumps(YT_SEARCH) if "-J" in args
                                             else "http://googlevideo.example/audio\n")
        t.lms_feeds = lambda: [{"name": "Les pieds sur terre",
                                "feed": "http://127.0.0.1:9080/feed?url=https://radiofrance-podcast.net/p.xml"}]
        t._yt_eps.clear()
        t._yt_urls.clear()
        t._last_search[:] = []
        for f in (t.HISTORY_FILE, t.SEEN_FILE, t.HEARD_FILE):
            if os.path.exists(f):
                os.remove(f)

    def tearDown(self):
        t.lms, t.http_get, t.ytdlp, t.lms_feeds = self._saved


class TestResolve(unittest.TestCase):
    def test_exact_match_wins(self):
        sources = [("station", [{"name": "France Inter"}], "name"),
                   ("music", [{"name": "France Culture"}], "name")]
        res = t.resolve("France Inter", sources)
        self.assertEqual(res["confidence"], "exact")
        self.assertEqual(res["match"]["source"], "station")

    def test_close_fuzzy_scores_ask(self):
        sources = [("podcast", [{"name": "La Terre au carre"}], "name"),
                   ("youtube", [{"name": "La Terre au carree"}], "name")]
        res = t.resolve("La Terre au carr", sources)
        self.assertEqual(res["confidence"], "fuzzy")
        self.assertTrue(res["alternatives"])

    def test_no_match_at_all(self):
        res = t.resolve("quelque chose de completement different", [("station", [{"name": "France Inter"}], "name")])
        self.assertEqual(res["confidence"], "none")
        self.assertIsNone(res["match"])


class TestPlay(Base):
    def test_play_station_by_name_and_preset_number(self):
        t.r_play({"what": "france inter"})
        t.r_play({"what": "preset 1"})
        urls = [c[2] for c in self.lms.played()]
        self.assertEqual(urls, ["http://icecast.radiofrance.fr/franceinter-hifi.aac",
                                "http://icecast.radiofrance.fr/fip-hifi.aac"])

    def test_disconnected_player_is_refused(self):
        with self.assertRaises(t.UserError):
            t.r_play({"what": "fip", "player": "cinema"})

    def test_play_album_fuzzy(self):
        r = t.r_play({"what": "kind of blu"})
        self.assertEqual(r["playing"], "Kind of Blue")
        self.assertIn(["playlistcontrol", "cmd:load", "album_id:10"], self.lms.played())

    def test_play_podcast_latest_episode(self):
        r = t.r_play({"what": "pieds sur terre"})
        self.assertEqual(r["playing"], "Récent sur Nietzsche")

    def test_play_podcast_episode_by_number(self):
        r = t.r_play({"what": "pieds sur terre", "episode": "2"})
        self.assertEqual(r["playing"], "Ancien")

    def test_play_youtube_episode(self):
        r = t.r_play({"what": "enigmes et aventures", "episode": "mauvais contact"})
        self.assertEqual(r["playing"], "Mauvais contact")

    def test_play_falls_back_to_youtube_search(self):
        r = t.r_play({"what": "une chanson completement inconnue de nulle part"})
        self.assertEqual(r["source"], "youtube-search")
        self.assertEqual(r["playing"], YT_SEARCH["entries"][0]["title"])

    def test_play_youtube_url_directly(self):
        r = t.r_play({"what": "https://www.youtube.com/watch?v=Z5XOwaZkuZ0"})
        self.assertTrue(self.lms.played()[-1][2].endswith("id=Z5XOwaZkuZ0"))
        self.assertEqual(r["source"], "youtube")

    def test_play_logs_history(self):
        t.r_play({"what": "france inter"})
        recent = t.r_recent({})["recent"]
        self.assertEqual(recent[0]["name"], "France Inter")
        self.assertEqual(recent[0]["player"], "Radio")


class TestFind(Base):
    def test_find_stations(self):
        r = t.r_find({"scope": "stations", "query": "fip"})
        self.assertEqual(r["results"][0]["name"], "FIP")

    def test_find_music_albums(self):
        r = t.r_find({"scope": "music", "query": "kind of blue"})
        self.assertEqual(r["results"][0]["album"], "Kind of Blue")

    def test_find_music_composers(self):
        r = t.r_find({"scope": "music", "kind": "composers"})
        self.assertIn("Miles Davis", r["results"][0]["name"])

    def test_find_followed_episode_by_topic(self):
        r = t.r_find({"scope": "followed", "query": "nietzsche"})
        self.assertEqual(r["count"], 1)
        self.assertEqual(r["results"][0]["show"], "Les pieds sur terre")

    def test_find_followed_lists_all_episodes_of_one_show(self):
        r = t.r_find({"scope": "followed", "show": "pieds sur terre"})
        self.assertEqual(r["count"], 2)

    def test_find_internet_merges_podcast_and_youtube(self):
        t.http_get = lambda url, timeout=20: json.dumps(
            {"results": [{"collectionName": "Avec philosophie", "artistName": "France Culture",
                          "feedUrl": "https://radiofrance-podcast.net/phi.xml"}]}).encode()
        r = t.r_find({"scope": "internet", "query": "philosophie"})
        kinds = {x["kind"] for x in r["results"]}
        self.assertEqual(kinds, {"podcast", "youtube"})

    def test_find_auto_tries_stations_first(self):
        r = t.r_find({"query": "fip"})
        self.assertEqual(r["results"][0]["name"], "FIP")


class TestMyLibrary(Base):
    def test_followed_lists_podcasts_and_youtube(self):
        r = t.r_my_library({})
        self.assertIn("Les pieds sur terre", r["followed"])
        self.assertIn("Énigmes et aventures", r["followed"])

    def test_unheard_then_heard_after_playing(self):
        before = t.r_my_library({"what": "unheard", "kind": "podcast"})["unheard"]
        self.assertEqual(len(before), 2)
        t.r_play({"what": "pieds sur terre"})
        after = t.r_my_library({"what": "unheard", "kind": "podcast"})["unheard"]
        self.assertEqual(len(after), 1)

    def test_new_is_empty_on_second_check(self):
        first = t.r_my_library({"what": "new", "kind": "podcast"})["new"]
        self.assertEqual(len(first), 2)
        second = t.r_my_library({"what": "new", "kind": "podcast"})["new"]
        self.assertEqual(second, [])


class TestFollowUnfollow(Base):
    def test_follow_podcast_from_search_result(self):
        t.http_get = lambda url, timeout=20: (
            json.dumps({"results": [{"collectionName": "Avec philosophie", "artistName": "France Culture",
                                     "feedUrl": "https://radiofrance-podcast.net/phi.xml"}]}).encode()
            if "itunes" in url else RSS)
        saved_add = t.lms_add_feed
        t.lms_add_feed = lambda feed: feed
        try:
            t.r_find({"scope": "internet", "query": "philosophie"})
            r = t.r_follow({"what": "1"})
        finally:
            t.lms_add_feed = saved_add
        self.assertEqual(r["followed"], "Avec philosophie")

    def test_follow_youtube_entry(self):
        r = t.r_follow({"what": "Test", "kind": "youtube", "source": "https://www.youtube.com/playlist?list=PLx"})
        self.assertEqual(r["followed"], "Test")
        self.assertIn("Test", t.r_my_library({"what": "followed", "kind": "youtube"})["followed"])

    def test_unfollow_requires_confirmation(self):
        asked = t.r_unfollow({"what": "pieds sur terre"})
        self.assertTrue(asked.get("ask"))
        self.assertIn("Les pieds sur terre", t.r_my_library({})["followed"])
        saved_remove = t.lms_remove_feed
        t.lms_remove_feed = lambda feed, name: None
        try:
            done = t.r_unfollow({"what": "pieds sur terre", "confirm": "true"})
        finally:
            t.lms_remove_feed = saved_remove
        self.assertEqual(done["removed"], "Les pieds sur terre")


class TestControl(Base):
    def setUp(self):
        super().setUp()
        t._log_play("station", "France Culture", "Radio")

    def test_volume_down_one_step(self):
        r = t.r_control({"action": "volume_down"})
        self.assertEqual(self.lms.sent("mixer", "volume"), [["mixer", "volume", "20"]])
        self.assertEqual(r["say"], "Le son est à 20.")

    def test_volume_minimum_is_zero(self):
        r = t.r_control({"action": "volume_set", "value": "min"})
        self.assertEqual(self.lms.sent("mixer", "volume"), [["mixer", "volume", "0"]])
        self.assertEqual(r["say"], "Le son est au minimum.")

    def test_volume_clamped_and_already_at_max(self):
        self.lms.status["mixer volume"] = 95
        t.r_control({"action": "volume_up"})
        self.assertEqual(self.lms.sent("mixer", "volume"), [["mixer", "volume", "100"]])
        self.lms.status["mixer volume"] = 100
        r = t.r_control({"action": "volume_up"})
        self.assertEqual(r["say"], "Le son est déjà au maximum.")
        self.assertEqual(len(self.lms.sent("mixer", "volume")), 1)

    def test_standby_player_is_not_woken(self):
        self.lms.status.update(power=0, mode="stop")
        r = t.r_control({"action": "volume_down"})
        self.assertEqual(r["say"], "La radio est éteinte. Le son est à 20.")
        self.assertEqual(self.lms.sent("power", 1), [])

    def test_stop_the_radio_means_standby(self):
        r = t.r_control({"action": "stop", "target": "device"})
        self.assertEqual(self.lms.sent("stop"), [["stop"]])
        self.assertEqual(self.lms.sent("power"), [["power", 0]])
        self.assertEqual(r["say"], "La radio est en veille.")

    def test_stop_without_object_on_live_station_stops(self):
        r = t.r_control({"action": "stop"})
        self.assertEqual(self.lms.sent("stop"), [["stop"]])
        self.assertEqual(self.lms.sent("pause"), [])
        self.assertEqual(r["say"], "J'arrête.")

    def test_stop_without_object_on_podcast_pauses(self):
        t._log_play("podcast", "Les pieds sur terre", "Radio")
        r = t.r_control({"action": "stop"})
        self.assertEqual(self.lms.sent("pause"), [["pause", 1]])
        self.assertEqual(r["say"], "En pause.")

    def test_stop_the_programme_pauses_even_live(self):
        t.r_control({"action": "stop", "target": "content"})
        self.assertEqual(self.lms.sent("pause"), [["pause", 1]])

    def test_stop_when_nothing_plays(self):
        self.lms.status["mode"] = "stop"
        r = t.r_control({"action": "stop"})
        self.assertEqual(r["say"], "Rien ne passe en ce moment.")

    def test_resume_after_pause(self):
        self.lms.status["mode"] = "pause"
        r = t.r_control({"action": "resume"})
        self.assertEqual(self.lms.sent("pause"), [["pause", 0]])
        self.assertEqual(r["say"], "C'est reparti.")

    def test_next_on_live_station_explains(self):
        r = t.r_control({"action": "next"})
        self.assertIn("en direct", r["say"])
        self.assertEqual(self.lms.sent("playlist"), [])

    def test_next_on_album(self):
        t._log_play("music", "Kind of Blue", "Radio")
        self.lms.status.update(playlist_tracks=5, playlist_cur_index=0, remote=0)
        t.r_control({"action": "next"})
        self.assertEqual(self.lms.sent("playlist", "index"), [["playlist", "index", "+1"]])

    def test_status_names_station_and_programme(self):
        r = t.r_control({"action": "status"})
        self.assertEqual(r["say"], "Sur la radio : France Culture, Les Matins.")

    def test_disconnected_player_is_refused(self):
        with self.assertRaises(t.UserError):
            t.r_control({"action": "status", "player": "cinema"})

    def test_play_stop_never_searches_youtube(self):
        def no_youtube(args, timeout=120):
            raise AssertionError("YouTube searched")
        t.ytdlp = no_youtube
        r = t.r_play({"what": "stop"})
        self.assertEqual(r["say"], "J'arrête.")
        t.r_play({"what": "stoppe le programme en cours"})
        self.assertEqual(self.lms.sent("pause"), [["pause", 1]])
        t.r_play({"what": "arrête la radio"})
        self.assertEqual(self.lms.sent("power"), [["power", 0]])

    def test_play_volume_and_mute_words_route_to_control(self):
        t.r_play({"what": "moins fort"})
        t.r_play({"what": "coupe le son"})
        self.assertEqual(self.lms.sent("mixer", "volume"), [["mixer", "volume", "20"]])
        self.assertEqual(self.lms.sent("mixer", "muting"), [["mixer", "muting", 1]])


class TestHistory(Base):
    NOW = datetime.datetime(2026, 12, 30, 15, 0)  # a Wednesday

    def setUp(self):
        super().setUp()
        self._now = t._now
        self.at(self.NOW)

    def tearDown(self):
        t._now = self._now
        super().tearDown()

    def at(self, dt):
        t._now = lambda: dt

    def log(self, day, hour, name, kind="podcast", show="Émission X", player="Radio", url=None, minute=0):
        self.at(datetime.datetime(2026, 12, day, hour, minute))
        t._log_play(kind, name, player, show=show, url=url or f"https://ex.org/{name}.mp3")
        self.at(self.NOW)

    def names(self, **p):
        return [h["name"] for h in t.r_recent(p)["recent"]]

    def test_podcasts_two_days_ago(self):
        self.log(27, 9, "Trop tôt")
        self.log(28, 8, "A")
        self.log(28, 10, "Kind of Blue", kind="music", show="Miles Davis")
        self.log(28, 21, "B", show="Émission Y")
        self.log(29, 9, "Trop tard")
        r = t.r_recent({"when": "avant-hier", "kind": "podcast"})
        self.assertEqual([h["name"] for h in r["recent"]], ["A", "B"])
        self.assertEqual(r["say"], "Deux : « A », de l'émission Émission X, le matin ; et « B », de l'émission "
                                   "Émission Y, le soir. Tu veux en reprendre un ?")

    def test_every_way_to_say_when(self):
        d = lambda *days: [datetime.date(2026, 12, x) for x in days]  # noqa: E731
        for when, days, part in [
                ("aujourd'hui", d(30), None), ("tout à l'heure", d(30), None), ("ce matin", d(30), "matin"), ("cet après-midi", d(30), "apres midi"),
                ("ce soir", d(30), "soir"), ("hier", d(29), None), ("Hier matin", d(29), "matin"),
                ("avant-hier soir", d(28), "soir"), ("avant hier", d(28), None), ("hier dans la soirée", d(29), "soiree"),
                ("il y a 3 jours", d(27), None), ("il y a trois jours", d(27), None), ("il y a un jour", d(29), None),
                ("lundi", d(28), None), ("mercredi", d(23), None), ("jeudi dernier", d(24), None),
                ("lundi matin", d(28), "matin"), ("cette semaine", d(28, 29, 30), None),
                ("la semaine dernière", d(21, 22, 23, 24, 25, 26, 27), None),
                ("2026-12-25", d(25), None), ("2026-12-25 au soir", d(25), "soir")]:
            with self.subTest(when):
                self.assertEqual(t._parse_when(when, self.NOW), (days, part))

    def test_unclear_when_asks_instead_of_listing_everything(self):
        self.log(29, 9, "A")
        for when in ("à la saint-glinglin", "2026-02-31", "il y a longtemps"):
            r = t.r_recent({"when": when})
            self.assertTrue(r["ask"])
            self.assertEqual(r["recent"], [])

    def test_unknown_kind_asks(self):
        self.assertTrue(t.r_recent({"kind": "film"})["ask"])

    def test_parts_of_the_day_overlap(self):
        self.log(29, 13, "Midi")
        self.log(29, 19, "Apéro")
        self.assertEqual(self.names(when="hier matin"), ["Midi"])
        self.assertEqual(self.names(when="hier après-midi"), ["Midi", "Apéro"])
        self.assertEqual(self.names(when="hier soir"), ["Apéro"])
        say = t.r_recent({"when": "hier"})["say"]
        self.assertIn("vers 13 heures", say)
        self.assertIn("vers 19 heures", say)

    def test_after_midnight_belongs_to_the_evening_before(self):
        self.log(30, 1, "Tard", minute=30)
        self.log(30, 2, "Nuit", minute=30)
        self.assertEqual(self.names(when="hier soir"), ["Tard"])
        self.assertEqual(self.names(when="hier"), ["Tard"])
        self.assertEqual(self.names(when="aujourd'hui"), ["Nuit"])
        self.at(datetime.datetime(2026, 12, 30, 1, 45))
        self.assertEqual(self.names(when="ce soir"), ["Tard"])

    def test_day_of_the_clock_change(self):
        for hour in (4, 23):
            self.at(datetime.datetime(2026, 10, 25, hour, 30))
            t._log_play("podcast", f"h{hour}", "Radio", url=str(hour))
        self.assertEqual(self.names(when="2026-10-25"), ["h4", "h23"])
        self.assertEqual(self.names(when="2026-10-25 soir"), ["h23"])

    def test_filters_by_show_and_player(self):
        self.log(29, 9, "Les esclaves de la Porte dans l'Empire ottoman", show="Au Collège de France")
        self.log(29, 10, "Autre", player="Salon")
        self.assertEqual(self.names(show="l'Empire ottoman"), ["Les esclaves de la Porte dans l'Empire ottoman"])
        self.assertEqual(self.names(show="college de france"), ["Les esclaves de la Porte dans l'Empire ottoman"])
        self.assertEqual(self.names(player="salon"), ["Autre"])
        self.assertIn("sur Salon", t.r_recent({"player": "salon"})["say"])

    def test_same_item_listed_once_at_its_latest_play(self):
        self.log(29, 8, "A")
        self.log(29, 9, "B")
        self.log(29, 21, "A")
        r = t.r_recent({"when": "hier"})
        self.assertEqual([(h["name"], h["when"]) for h in r["recent"]], [("B", "hier matin"), ("A", "hier soir")])

    def test_no_period_gives_newest_first(self):
        self.log(20, 9, "Vieux")
        self.log(30, 9, "Neuf")
        r = t.r_recent({})
        self.assertEqual([h["name"] for h in r["recent"]], ["Neuf", "Vieux"])
        self.assertIn("ce matin", r["say"])
        self.assertIn("le 20 décembre", r["say"])

    def test_more_than_three_are_summarised(self):
        for i in range(5):
            self.log(29, 8 + i, f"T{i}")
        r = t.r_recent({"when": "hier"})
        self.assertTrue(r["say"].startswith("Cinq, dont : "))
        self.assertNotIn("T3", r["say"])
        self.assertEqual(len(r["recent"]), 5)

    def test_nothing_recorded(self):
        self.assertEqual(t.r_recent({"when": "mardi"})["say"], "Je n'ai rien noté pour mardi.")
        for when in ("il y a 3 jours", "2026-12-25"):
            self.assertEqual(t.r_recent({"when": when})["say"], "Je n'ai rien noté pour cette période.")

    def test_stations_are_not_offered_for_resuming(self):
        self.log(29, 9, "FIP", kind="station", show=None)
        self.assertEqual(t.r_recent({"when": "hier"})["say"], "« FIP », le matin.")

    def test_old_entries_get_ids_and_old_plays_expire_without_reusing_ids(self):
        old = {"kind": "podcast", "player": "Radio"}
        t._save_json(t.HISTORY_FILE, [dict(old, name="Périmé", at=self.NOW.timestamp() - 100 * 86400),
                                      dict(old, name="Ancien", at=self.NOW.timestamp() - 86400)])
        r = t.r_recent({})
        self.assertEqual([(h["name"], h["id"]) for h in r["recent"]], [("Ancien", 2)])
        self.at(self.NOW + datetime.timedelta(days=200))
        t._log_play("station", "FIP", "Radio")
        self.assertEqual([(h["name"], h["id"]) for h in t._history()], [("FIP", 3)])

    def test_replay_exact_podcast_episode(self):
        t.r_play({"what": "pieds sur terre", "episode": "2"})
        first = self.lms.played()[-1]
        t.r_play({"what": "kind of blue"})
        entry = t.r_recent({"kind": "podcast"})["recent"][0]
        self.assertEqual(entry["show"], "Les pieds sur terre")
        r = t.r_play({"history_id": str(entry["id"])})
        self.assertEqual(self.lms.played()[-1], first)
        self.assertEqual(r["say"], "Je mets « Ancien ».")
        self.assertEqual(self.names(kind="podcast"), ["Ancien"])

    def test_replay_station_album_and_youtube(self):
        for what in ("france inter", "kind of blue", "enigmes et aventures",
                     "https://www.youtube.com/watch?v=Z5XOwaZkuZ0"):
            with self.subTest(what):
                t.r_play({"what": what})
                first = self.lms.played()[-1]
                t.r_play({"history_id": f"{t._history()[-1]['id']}.0"})
                self.assertEqual(self.lms.played()[-1], first)

    def test_replay_old_entry_without_address(self):
        at = self.NOW.timestamp() - 86400
        t._save_json(t.HISTORY_FILE, [
            {"kind": "podcast", "name": "Ancien", "player": "Radio", "at": at},
            {"kind": "youtube", "name": "Mauvais contact", "player": "Radio", "at": at},
            {"kind": "station", "name": "FIP", "player": "Radio", "at": at}])
        self.assertEqual(t.r_play({"history_id": "1"})["show"], "Les pieds sur terre")
        t.r_play({"history_id": "2"})
        self.assertTrue(self.lms.played()[-1][2].endswith("id=lVL0dH9iqFs"))
        self.assertEqual(t.r_play({"history_id": "3"})["playing"], "FIP")

    def test_replay_never_guesses(self):
        t._save_json(t.HISTORY_FILE, [
            {"kind": k, "name": "Disparu", "player": "Radio", "at": self.NOW.timestamp()}
            for k in ("podcast", "youtube", "music", "station")])
        for i in ("1", "2", "3", "4", "99", "abc"):
            with self.subTest(i), self.assertRaises(t.UserError):
                t.r_play({"history_id": i})
        self.assertEqual(self.lms.played(), [])


class TestListener(Base):
    """LMS messages and states as captured on the Radio on 2026-12-30."""
    PID = "aa:01"
    PODCAST = "podcast://http://192.168.0.241:9080/audio?url=https://media.radiofrance-podcast.net/a.mp3"

    def setUp(self):
        super().setUp()
        self._hooks = (t._now, t._sleep, t._find_show_later, t._in_background)
        self.now = datetime.datetime(2026, 12, 30, 9, 0)
        t._now = lambda: self.now
        t._find_show_later = t._find_show  # at once instead of in the background
        self.background = []  # jumps to come: run by jump()
        t._in_background = self.background.append
        self.lms.status = {"player_name": "Radio", "player_connected": 1, "power": 1, "mode": "stop", "time": 0}
        self.listener = t.Listener()

    def tearDown(self):
        t._now, t._sleep, t._find_show_later, t._in_background = self._hooks
        t._jumps.clear()
        super().tearDown()

    def item(self, url, title="x", time=0.1, duration=3600, remote=1, **more):
        self.lms.status.update(mode="play", time=time, duration=duration, remote=remote, can_seek=1,
                               player_connected=1, power=1, current_title=title,
                               playlist_loop=[dict(url=url, title=title, **more)])

    def track(self, n):
        self.item(f"file:///Tutu/{n}.mp3", f"Track {n}", remote=0, album="Kind of Blue", album_id="10",
                  artist="Miles Davis")

    def event(self, *fields):
        self.listener.on_event([self.PID, *fields])

    def start(self, *a, **k):
        self.item(*a, **k)
        self.event("playlist", "newsong", "x", "0")

    def play_for(self, seconds):
        """Playback goes on, with a ping opportunity every 5 seconds."""
        for _ in range(seconds // 5):
            self.now += datetime.timedelta(seconds=5)
            if self.lms.status["mode"] == "play" and self.lms.status["player_connected"]:
                self.lms.status["time"] += 5
            self.listener.ping()

    def pause(self):
        self.lms.status["mode"] = "pause"
        self.event("pause", "1", "", "")
        self.event("playlist", "pause", "1")

    def last(self):
        return t._history()[-1]

    def test_station_preset(self):
        self.start("http://icecast.radiofrance.fr/franceinter-hifi.aac", "Affaires sensibles")
        self.play_for(300)
        self.start("http://icecast.radiofrance.fr/franceinter-hifi.aac", "Autre programme")
        self.play_for(300)
        self.assertEqual(len(t._history()), 1)
        h = self.last()
        self.assertEqual((h["kind"], h["name"], h["origin"]), ("station", "France Inter", "device"))
        self.assertGreaterEqual(h["listened"], 540)
        self.assertNotIn("position", h)

    def test_podcast_from_the_menu_gets_its_show_and_title(self):
        self.start(self.PODCAST, "01 - titre LMS")
        h = self.last()
        self.assertEqual((h["kind"], h["name"], h["show"]), ("podcast", "Ancien", "Les pieds sur terre"))
        self.assertFalse(h["url"].startswith("podcast://"))

    def test_podcast_of_a_followed_feed_without_prefix(self):
        self.start("https://media.radiofrance-podcast.net/b.mp3")
        self.assertEqual((self.last()["kind"], self.last()["show"]), ("podcast", "Les pieds sur terre"))

    def test_unknown_address(self):
        self.start("https://ex.org/truc.mp3", "Truc")
        self.play_for(200)
        self.assertEqual((self.last()["kind"], self.last()["name"]), ("unknown", "Truc"))
        self.assertEqual(t.r_recent({"kind": "podcast"})["recent"], [])
        self.assertEqual(len(t.r_recent({})["recent"]), 1)

    def test_pause_saves_the_exact_position_and_resume_keeps_the_entry(self):
        self.start(self.PODCAST)
        self.play_for(230)
        self.lms.status["time"] = 231.88
        self.pause()
        self.assertEqual((self.last()["position"], self.last()["duration"]), (232, 3600))
        listened = self.last()["listened"]
        self.now += datetime.timedelta(hours=2)
        self.lms.status["mode"] = "play"
        self.event("mode", "play")
        for _ in range(2):
            self.event("playlist", "newsong", "x", "0")
        self.play_for(60)
        self.pause()
        self.assertEqual(len(t._history()), 1)
        self.assertAlmostEqual(self.last()["listened"], listened + 60, delta=10)

    def test_album_is_one_entry(self):
        for n in (1, 2, 3):
            self.track(n)
            self.event("playlist", "newsong", "x", str(n))
            self.play_for(300)
        self.assertEqual(len(t._history()), 1)
        h = self.last()
        self.assertEqual((h["kind"], h["name"], h["show"], h["url"]), ("music", "Kind of Blue", "Miles Davis", "album:10"))
        t.r_play({"history_id": h["id"]})
        self.assertEqual(self.lms.played()[-1], ["playlistcontrol", "cmd:load", "album_id:10"])

    def test_leftover_time_of_the_previous_item_is_ignored(self):
        self.start(self.PODCAST)
        self.play_for(600)
        self.item("https://media.radiofrance-podcast.net/b.mp3", time=45.2)  # LMS before "newsong"
        self.event("playlist", "stop")
        self.event("stop")
        self.play_for(30)
        self.start("https://media.radiofrance-podcast.net/b.mp3")
        first, second = t._history()
        self.assertAlmostEqual(first["position"], 600, delta=31)
        self.assertLess(second.get("position", 0), 1)

    def test_youtube_menu_title_without_duration(self):
        self.start("http://192.168.0.241:8765/yt/audio?id=eYHMOwSr6kg", "le cœur a ses raisons (56 min)")
        h = self.last()
        self.assertEqual((h["kind"], h["name"]), ("youtube", "le cœur a ses raisons"))
        self.assertEqual(h["url"], "https://www.youtube.com/watch?v=eYHMOwSr6kg")
        self.assertEqual(t._without_duration("Titre (1h02)"), "Titre")

    def test_radio_switched_off_without_any_message(self):
        self.start(self.PODCAST)
        self.play_for(300)
        self.lms.status["player_connected"] = 0  # still "play" and power 1, time frozen
        self.play_for(3600)
        self.assertAlmostEqual(self.last()["listened"], 300, delta=31)
        self.assertAlmostEqual(self.last()["position"], 300, delta=31)

    def test_assistant_play_is_recorded_once(self):
        t.r_play({"what": "enigmes et aventures", "episode": "mauvais contact"})
        self.now += datetime.timedelta(seconds=13)
        self.start("http://192.168.0.241:8765/yt/audio?id=lVL0dH9iqFs", "Mauvais contact")
        self.play_for(200)
        self.assertEqual(len(t._history()), 1)
        self.assertEqual(self.last()["origin"], "assistant")
        self.assertGreater(self.last()["listened"], 120)

    def test_false_starts_are_not_listed(self):
        self.start("http://icecast.radiofrance.fr/franceinter-hifi.aac")
        self.play_for(60)
        self.track(1)
        self.event("playlist", "newsong", "x", "0")
        self.play_for(300)
        self.pause()
        self.assertEqual(len(t._history()), 2)
        self.assertEqual([h["name"] for h in t.r_recent({})["recent"]], ["Kind of Blue"])

    def test_disk_is_written_about_once_a_minute(self):
        writes = []
        real, t._update_entry = t._update_entry, lambda *a, **k: writes.append(k)
        try:
            self.start(self.PODCAST)
            writes.clear()
            self.play_for(600)
        finally:
            t._update_entry = real
        self.assertLessEqual(len(writes), 10)
        self.assertGreaterEqual(len(writes), 8)

    def test_service_restarted_during_playback(self):
        self.start(self.PODCAST)
        self.play_for(300)
        self.listener = t.Listener()
        self.listener.observe(self.PID, attach=True)
        self.play_for(300)
        self.assertEqual(len(t._history()), 1)
        self.assertGreater(self.last()["listened"], 480)

    def test_nothing_recorded_when_attaching_to_a_stopped_or_absent_player(self):
        self.listener.observe(self.PID, attach=True)
        self.item(self.PODCAST)
        self.lms.status["player_connected"] = 0
        self.listener.observe(self.PID, attach=True)
        self.assertEqual(t._history(), [])

    # -- resuming
    def listened_to(self, position, duration=3600, listened=600):
        e = t._log_play("podcast", "Ancien", "Salon", show="Les pieds sur terre",
                        url="http://192.168.0.241:9080/audio?url=https%3A%2F%2Fmedia.radiofrance-podcast.net%2Fa.mp3")
        t._update_entry(e["id"], position=position, duration=duration, listened=listened)
        return e["id"]

    def simulate_start(self, ignored_jumps=0, starts=True):
        """After « playlist play »: leftover time first, then real playback; early jumps are ignored."""
        self.jumps, state = [], {"t": 0.0}
        real = self.lms.__call__

        def lms(cmd, player=""):
            if cmd[0] == "time":
                self.jumps.append(cmd[1])
                if len(self.jumps) > ignored_jumps:
                    self.lms.status["time"] = cmd[1]
            return real(cmd, player)

        def sleep(sec):
            state["t"] += sec
            if state["t"] < 1:
                self.item(self.PODCAST, time=45.2)
            elif state["t"] < 2 or not starts:
                self.item(self.PODCAST, time=0, duration=None)
            elif not self.jumps or len(self.jumps) <= ignored_jumps:
                self.item(self.PODCAST, time=state["t"] - 2 + 0.1)
        t.lms, t._sleep = lms, sleep

    def jump(self):
        """What happens in the background after the answer; returns what is logged."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            while self.background:
                self.background.pop(0)()
        return out.getvalue()

    def test_resume_a_little_before_the_saved_position(self):
        i = self.listened_to(1200)
        self.simulate_start()
        r = t.r_play({"history_id": i})
        self.assertEqual(self.jumps, [])  # answered without waiting
        self.assertEqual(self.jump(), "")
        self.assertEqual(self.jumps, [1185])
        self.assertEqual(r["say"], "Je reprends « Ancien », là où tu en étais.")

    def test_ignored_jump_is_retried(self):
        i = self.listened_to(1200)
        self.simulate_start(ignored_jumps=1)
        self.assertTrue(t.r_play({"history_id": i})["resumed"])
        self.assertEqual(self.jump(), "")
        self.assertEqual(self.jumps, [1185, 1185])

    def test_failed_jump_is_logged(self):
        i = self.listened_to(1200)
        for kw in ({"ignored_jumps": 99}, {"starts": False}):
            self.simulate_start(**kw)
            t.r_play({"history_id": i})
            self.assertIn("didn't jump to 1185 s", self.jump())

    def test_error_during_the_jump_is_logged(self):
        i = self.listened_to(1200)
        t.r_play({"history_id": i})

        def broken(*a):
            raise t.UserError("LMS ne répond pas.")
        t.lms, t._sleep = broken, lambda sec: None
        self.assertIn("jump failed on", self.jump())

    def test_no_jump_once_something_else_is_playing(self):
        i = self.listened_to(1200)
        self.simulate_start()
        t.r_play({"history_id": i})
        t._sleep = lambda sec: self.item("http://fip", time=5)
        self.jump()
        self.assertEqual(self.jumps, [])

    def test_only_the_last_resume_jumps(self):
        i = self.listened_to(1200)
        self.simulate_start()
        t.r_play({"history_id": i})
        t.r_play({"history_id": i})
        self.jump()
        self.assertEqual(self.jumps, [1185])

    def test_no_jump_when_finished_or_barely_started_or_unknown(self):
        for args in ((3550,), (10,), (None,), (900, 3600, 30)):
            with self.subTest(args):
                os.remove(t.HISTORY_FILE) if os.path.exists(t.HISTORY_FILE) else None
                i = self.listened_to(*args)
                self.simulate_start()
                r = t.r_play({"history_id": i})
                self.assertFalse(r["resumed"])
                self.assertEqual(r["say"], "Je mets « Ancien ».")
                self.assertEqual(self.background, [])

    def test_resume_in_one_call(self):
        self.listened_to(1200)
        self.now += datetime.timedelta(days=2)
        t._log_play("station", "FIP", "Radio", url="http://fip")
        t._log_play("music", "Kind of Blue", "Radio", show="Miles Davis", url="album:10")
        self.simulate_start()
        # "limit" and "player" as the model may fill them; the episode was played in the Salon
        r = t.r_recent({"when": "avant-hier", "kind": "podcast", "resume": "true", "limit": "10", "player": "Radio"})
        self.assertEqual(r["say"], "Je reprends « Ancien », là où tu en étais.")
        self.jump()
        self.assertEqual(self.jumps, [1185])

    def test_resume_without_period_takes_the_last_one_but_never_a_station(self):
        self.listened_to(None)
        t._log_play("station", "FIP", "Radio", url="http://fip")
        self.assertEqual(t.r_recent({"resume": "true"})["playing"], "Ancien")

    def test_resume_asks_which_one_and_plays_nothing(self):
        self.listened_to(1200)
        t._log_play("podcast", "Autre", "Radio", url="https://ex.org/autre.mp3")
        r = t.r_recent({"when": "aujourd'hui", "resume": "true", "limit": "1"})
        self.assertTrue(r["ask"])
        self.assertEqual(len(r["recent"]), 2)
        self.assertTrue(r["say"].endswith("Lequel veux-tu ?"))
        self.assertEqual(self.lms.played(), [])

    def test_resume_nothing_found_and_plain_question_play_nothing(self):
        self.listened_to(1200)
        self.assertIn("rien noté", t.r_recent({"when": "hier", "resume": "true"})["say"])
        self.assertIn("Tu veux le reprendre", t.r_recent({"when": "aujourd'hui", "resume": "false"})["say"])
        self.assertEqual(self.lms.played(), [])

    def test_latest_real_position_counts(self):
        i = self.listened_to(600)
        self.listened_to(1500)
        self.listened_to(5, listened=5)  # false start
        self.simulate_start()
        t.r_play({"history_id": i})
        self.jump()
        self.assertEqual(self.jumps, [1485])


class TestLmsForm(unittest.TestCase):
    PAGE = """<form name="settingsForm" id="settingsForm" method="post" action="/x">
      <input type="hidden" name="page" value="PLUGIN_PODCAST">
      <select name="pref_provider"><option value="podcastindex">PI</option><option value="gpodder" selected>G</option></select>
      <table>
      <tr><td>On va déguster</td><td>http://127.0.0.1:9080/feed?url=https://radiofrance-podcast.net/a.xml</td>
          <td><input type="checkbox" name="delete" value="0"><input type="hidden" name="feedorder" value="0"></td></tr>
      <tr><td>Greenletter</td><td>https://feed.ausha.co/abc</td>
          <td><input type="checkbox" name="delete" value="1"><input type="hidden" name="feedorder" value="1"></td></tr>
      </table><input type="text" name="newfeed" value=""><input type="submit" name="saveSettings" value="OK"></form>"""

    def test_current_settings_are_kept(self):
        f = t._FormFields()
        f.feed(self.PAGE)
        self.assertIn(("pref_provider", "gpodder"), f.fields)
        self.assertEqual([k for k, _ in f.fields].count("feedorder"), 2)
        self.assertNotIn("delete", [k for k, _ in f.fields])

    def test_delete_box_found_by_feed_address(self):
        f = t._FormFields()
        f.feed(self.PAGE)
        rows = {v: t.norm(" ".join(r)) for v, r in f.deletes}
        self.assertIn(t.norm("https://feed.ausha.co/abc"), rows["1"])
        self.assertNotIn(t.norm("https://feed.ausha.co/abc"), rows["0"])


class TestYouTube(Base):
    def test_episodes_cleaned_filtered_deduplicated(self):
        eps = t.yt_episodes(t.get_show("enigmes"))
        self.assertEqual([e["title"] for e in eps], ["Flic-Flac", "Mauvais contact"])

    def test_sources(self):
        self.assertEqual(t.yt_source("abc def"), "ytsearch50:abc def")
        self.assertEqual(t.yt_source("https://www.youtube.com/@rts"), "https://www.youtube.com/@rts/videos")
        pl = "https://www.youtube.com/playlist?list=PLx"
        self.assertEqual(t.yt_source(pl), pl)

    def test_opml_menus(self):
        self.assertIn('type="link"', t.opml_menu())
        show = t.opml_show("enigmes-et-aventures")
        self.assertIn("Flic-Flac (1h01)", show)
        self.assertIn(f"http://192.168.0.241:{t.PORT}/yt/audio?id=Z5XOwaZkuZ0", show)

    def test_youtube_favourite_is_not_a_station(self):
        self.assertNotIn("YouTube", [s["name"] for s in t.stations()])


class FakeFfmpeg:
    """Simulates the ffmpeg subprocess launched by ffmpeg_audio (see yt_audio_source)."""
    def __init__(self, out=b"", err=b""):
        self.stdout = io.BytesIO(out)
        self.stderr = io.BytesIO(err)
        self.terminated = False

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        pass


class TestYouTubeAudio(Base):
    def setUp(self):
        super().setUp()
        self._saved_ffmpeg = t.ffmpeg_audio

    def tearDown(self):
        t.ffmpeg_audio = self._saved_ffmpeg
        super().tearDown()

    def test_transcoded_to_mp3(self):
        t.ffmpeg_audio = lambda src: FakeFfmpeg(out=b"MP3DATA")
        proc, first = t.yt_audio_source("lVL0dH9iqFs")
        self.assertEqual(first, b"MP3DATA")

    def test_retries_once_with_fresh_url_then_fails(self):
        attempts = []

        def fake(src):
            attempts.append(src)
            return FakeFfmpeg(out=b"", err=b"403 Forbidden")

        t.ffmpeg_audio = fake
        with self.assertRaises(t.UserError):
            t.yt_audio_source("lVL0dH9iqFs")
        self.assertEqual(len(attempts), 2)


if __name__ == "__main__":
    unittest.main()
