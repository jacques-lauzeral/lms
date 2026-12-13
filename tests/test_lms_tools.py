"""Tests hors ligne de lms-tools : LMS, YouTube et les annuaires sont simulés.

Lancer depuis la racine du dépôt :  python3 -m unittest discover -s tests -v
"""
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
<item><title>R\xc3\xa9cent</title><pubDate>Fri, 12 Dec 2026 10:00:00 +0100</pubDate><enclosure url="https://media.radiofrance-podcast.net/b.mp3"/></item>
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
        return {}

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

    def tearDown(self):
        t.lms, t.http_get, t.ytdlp, t.lms_feeds = self._saved


class TestStations(Base):
    def test_presets_listed_without_codec_suffix(self):
        self.assertEqual(t.r_favorites({})["stations"], ["FIP", "France Inter"])

    def test_play_by_name_and_by_preset_number(self):
        t.r_favorites_play({"name": "france inter"})
        t.r_favorites_play({"name": "preset 1"})
        urls = [c[2] for c in self.lms.played()]
        self.assertEqual(urls, ["http://icecast.radiofrance.fr/franceinter-hifi.aac",
                                "http://icecast.radiofrance.fr/fip-hifi.aac"])

    def test_disconnected_player_is_refused(self):
        with self.assertRaises(t.UserError):
            t.r_favorites_play({"name": "fip", "player": "cinema"})


class TestMusic(Base):
    def test_play_album_fuzzy(self):
        self.assertEqual(t.r_music_play({"album": "kind of blu"})["lecture"], "Kind of Blue")
        self.assertIn(["playlistcontrol", "cmd:load", "album_id:10"], self.lms.played())


class TestPodcasts(Base):
    def test_relayed_feed_is_listed_once_by_original_url(self):
        self.assertEqual(t.all_podcasts()[0]["feed"], "https://radiofrance-podcast.net/p.xml")

    def test_radiofrance_feed_read_through_podrelay(self):
        self.assertTrue(t.feed_url("https://radiofrance-podcast.net/p.xml").startswith("http://127.0.0.1:9080/feed?url="))
        self.assertEqual(t.feed_url("https://feed.ausha.co/x"), "https://feed.ausha.co/x")

    def test_latest_episode_first_and_played(self):
        eps = t.r_episodes({"podcast": "pieds sur terre"})["episodes"]
        self.assertEqual(eps[0]["titre"], "Récent")
        self.assertEqual(t.r_podcast_play({"podcast": "pieds"})["lecture"], "Récent")

    def test_info_strips_html(self):
        info = t.r_info({"podcast": "pieds sur terre"})
        self.assertEqual(info["auteur"], "France Culture")
        self.assertTrue(info["suivi"])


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
        eps = t.r_yt_episodes({"show": "enigmes"})["episodes"]
        self.assertEqual([e["titre"] for e in eps], ["Flic-Flac", "Mauvais contact"])
        self.assertEqual(eps[0]["duree"], "1h01")

    def test_play_episode_uses_lan_address(self):
        t.r_yt_play({"show": "enigmes", "episode": "mauvais contact"})
        self.assertEqual(self.lms.played()[-1][2], f"http://192.168.0.241:{t.PORT}/yt/audio?id=lVL0dH9iqFs")

    def test_playnow_with_video_address(self):
        t.r_yt_playnow({"q": "https://www.youtube.com/watch?v=Z5XOwaZkuZ0"})
        self.assertTrue(self.lms.played()[-1][2].endswith("id=Z5XOwaZkuZ0"))

    def test_sources(self):
        self.assertEqual(t.yt_source("abc def"), "ytsearch50:abc def")
        self.assertEqual(t.yt_source("https://www.youtube.com/@rts"), "https://www.youtube.com/@rts/videos")
        pl = "https://www.youtube.com/playlist?list=PLx"
        self.assertEqual(t.yt_source(pl), pl)

    def test_add_and_remove_entry(self):
        t.r_yt_add({"name": "Test", "source": "https://www.youtube.com/playlist?list=PLx"})
        self.assertIn("Test", [e["nom"] for e in t.r_yt_shows({})["entrees"]])
        t.r_yt_remove({"show": "test"})
        self.assertNotIn("Test", [e["nom"] for e in t.r_yt_shows({})["entrees"]])

    def test_opml_menus(self):
        self.assertIn('type="link"', t.opml_menu())
        show = t.opml_show("enigmes-et-aventures")
        self.assertIn("Flic-Flac (1h01)", show)
        self.assertIn(f"http://192.168.0.241:{t.PORT}/yt/audio?id=Z5XOwaZkuZ0", show)

    def test_youtube_favourite_is_not_a_station(self):
        self.assertNotIn("YouTube", t.r_favorites({})["stations"])


class FakeFfmpeg:
    """Simule le subprocess ffmpeg lancé par ffmpeg_audio (voir yt_audio_source)."""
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
