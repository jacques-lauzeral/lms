"""Offline tests for /transport: made-up timetable, simulated live times."""
import datetime
import json
import os
import sys
import tempfile
import unittest
import urllib.parse

os.environ.setdefault("STATE_DIRECTORY", tempfile.mkdtemp(prefix="lms-tools-test-"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lms-tools"))
import lms_tools as t  # noqa: E402


def at(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def pattern(line, mode, direction, terminus, platform, stops, **departures):
    return {"line": line, "mode": mode, "direction": direction, "terminus": terminus, "platform": platform,
            "stops": stops, "departures": {s: [at(x) for x in v.split()] for s, v in departures.items()}}


TABLE = {
    "stop": "Flagey", "built": "2026-12-30", "start": "2026-12-28", "end": "2027-01-10", "version": "v1",
    "names": {"BARRIERE": "Barrière", "MONTGOMERY": "Montgomery", "BAILLI": "Bailli", "MERODE": "Mérode",
              "CIM. D'IXELLES": "Cimetière d'Ixelles", "DELTA": "Delta"},
    "days": {**{f"2026-12-{d}": ["week"] for d in (28, 29, 30, 31)}, "2027-01-01": ["sat"], "2027-01-02": ["sat"],
             "2027-01-04": ["week"], "2027-01-06": ["week"]},
    "patterns": [
        pattern("81", "tram", "1", "Barrière", "3572F", [["Bailli", 5], ["Barrière", 11]],
                week="05:20 15:49 15:57 16:04 16:12 17:30 17:40 23:50 24:20", sat="06:10 10:00"),
        pattern("81", "tram", "0", "Montgomery", "3573", [["Mérode", 9], ["Montgomery", 14]],
                week="05:10 15:47 15:55 16:03 16:11 17:35 23:40", sat="06:05"),
        pattern("81", "tram", "0", "Mérode", "3573", [["Mérode", 9]], week="16:07"),  # short trip
        pattern("71", "bus", "0", "Delta", "3519", [["Cimetière d'Ixelles", 8], ["Delta", 15]],
                week="15:46 15:52 16:02 16:10"),
        pattern("60", "bus", "0", "Bailli", "3122", [["Bailli", 4]], week="15:48"),  # not one of the usual lines
    ]}


class TestTransport(unittest.TestCase):
    def setUp(self):
        self._saved = (t.TRANSPORT_SETTINGS, t.TIMETABLE_FILE, t._now, t.http_get)
        d = tempfile.mkdtemp(prefix="transport-")
        t.TRANSPORT_SETTINGS, t.TIMETABLE_FILE = os.path.join(d, "transport.json"), os.path.join(d, "timetable.json")
        self.write(t.TRANSPORT_SETTINGS, {"stop": "Flagey", "lines": ["81", "71"]})
        self.write(t.TIMETABLE_FILE, TABLE)
        t._live_cache.clear()
        self.requests = []
        self.live = []
        t.http_get = self.fake_get
        self.now("2026-12-30 15:45")  # a Wednesday

    def tearDown(self):
        t.TRANSPORT_SETTINGS, t.TIMETABLE_FILE, t._now, t.http_get = self._saved

    def write(self, path, obj):
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(obj, fh)

    def now(self, s):
        t._now = lambda: datetime.datetime.strptime(s, "%Y-%m-%d %H:%M")

    def fake_get(self, url, timeout=20):
        self.requests.append(urllib.parse.unquote_plus(url))
        if self.live is None:
            raise OSError("HTTP 429")
        rows = [{"pointid": p, "lineid": line, "passingtimes": json.dumps(
            [{"destination": {"fr": to}, "expectedArrivalTime": f"2026-12-30T{x}+01:00", "lineId": line} for x in times]
            + [{"destination": {"fr": to}, "lineId": line}])} for p, line, to, times in self.live]
        return json.dumps({"results": rows}).encode()

    def say(self, **fields):
        return t.r_transport(fields)["say"]

    def go_live(self):
        self.live = [("3572", "81", "BARRIERE", ["15:50:30", "15:58:10"]),
                     ("3573", "81", "MONTGOMERY", ["15:48:20", "15:56:00"]),
                     ("3519", "71", "DELTA", ["15:46:10", "15:53:00"])]

    # live
    def test_next_one_both_directions(self):
        self.go_live()
        r = t.r_transport({"line": "81"})
        self.assertEqual(r["say"], "Le 81 passe dans 3 minutes vers Montgomery, et dans 5 minutes vers Barrière.")
        self.assertTrue(all(d["live"] for d in r["departures"]))
        self.assertIn("STIB-MIVB", r["source"])
        self.assertIn('pointid="3572"', self.requests[0])  # letter dropped

    def test_line_said_with_its_mode(self):
        self.go_live()
        self.assertIn("Le 81 passe", self.say(line="tram 81"))

    def test_next_bus_is_a_bus_and_gives_two(self):
        self.go_live()
        self.assertEqual(self.say(mode="bus"), "Le 71 passe dans 1 minute vers Delta, puis dans 8 minutes.")

    def test_no_line_gives_the_usual_lines_soonest_first(self):
        self.go_live()
        self.assertEqual(self.say(), "Le 71 passe dans 1 minute vers Delta, et le 81 dans 3 minutes vers Montgomery, "
                                     "et dans 5 minutes vers Barrière.")

    def test_destination_gives_two_in_that_direction(self):
        self.go_live()
        self.assertEqual(self.say(destination="montgomeri"),
                         "Pour Montgomery, le 81 passe dans 3 minutes, puis dans 11 minutes.")

    def test_less_than_a_minute(self):
        self.live = [("3519", "71", "DELTA", ["15:45:40"])]
        self.assertTrue(self.say(line="71").startswith("Le 71 passe tout de suite vers Delta"))

    def test_live_times_are_kept_for_30_seconds(self):
        self.go_live()
        self.say(line="81")
        self.say(line="81")
        self.assertEqual(len(self.requests), 1)

    def test_live_failure_falls_back_on_the_timetable(self):
        self.live = None
        self.assertEqual(self.say(line="81"), "D'après l'horaire prévu, le 81 passe dans 2 minutes vers Montgomery, "
                                              "et dans 4 minutes vers Barrière.")

    def test_short_trip_says_its_real_terminus_and_does_not_reach_further(self):
        self.live = None
        self.now("2026-12-30 16:05")
        self.assertIn("dans 2 minutes vers Mérode", self.say(line="81"))
        self.assertIn("pour Montgomery, le 81 passe dans 6 minutes", self.say(line="81", destination="Montgomery"))

    # at a given time
    def test_after_a_time_exact_time_included(self):
        self.assertEqual(self.say(line="81", depart_after="16:03"),
                         "Après 16 h 03, le premier 81 est à 16 h 03 vers Montgomery, et à 16 h 04 vers Barrière.")

    def test_after_a_time_far_ahead_needs_no_live_request(self):
        self.assertIn("à 17 h 30 vers Barrière", self.say(line="81", depart_after="17:30"))
        self.assertEqual(self.requests, [])

    def test_in_minutes(self):
        self.assertEqual(self.say(line="71", in_minutes="15"),
                         "Après 16 h, le premier 71 est à 16 h 02 vers Delta, puis à 16 h 10.")

    def test_time_already_passed(self):
        self.live = None
        self.assertTrue(self.say(line="81", depart_after="14:00").startswith("14 h, c'est déjà passé. "))
        r = t.r_transport({"destination": "Barrière", "arrive_by": "14:00"})
        self.assertTrue(r["ask"])

    def test_arrive_by(self):
        self.assertEqual(self.say(line="81", destination="Barrière", arrive_by="16:10"),
                         "Pour Barrière, prends le 81 de 15 h 57, tu arrives vers 16 h 08.")
        self.assertIn("de 15 h 57", self.say(line="81", destination="Barrière", arrive_by="16:08"))  # just in time
        self.assertIn("de 15 h 49", self.say(line="81", destination="Barrière", arrive_by="16:07"))

    def test_arrive_by_uses_the_live_time_when_leaving_soon(self):
        self.go_live()
        self.assertEqual(self.say(line="81", destination="Barrière", arrive_by="16:10"),
                         "Pour Barrière, prends le 81 de 15 h 58, tu arrives vers 16 h 09.")

    def test_arrive_by_too_late(self):
        self.assertEqual(self.say(line="81", destination="Barrière", arrive_by="15:50"),
                         "Pour Barrière, rien n'arrive avant 15 h 50. Le premier 81 est à 15 h 49, il arrive vers 16 h.")

    # other days
    def test_tomorrow_repeats_day_and_time(self):
        self.assertEqual(self.say(line="81", day="tomorrow", depart_after="17:30"),
                         "Demain après 17 h 30, le premier 81 est à 17 h 30 vers Barrière, et à 17 h 35 vers Montgomery.")
        self.assertTrue(self.say(destination="Barrière", day="tomorrow", arrive_by="16:10")
                        .startswith("Demain, pour Barrière, prends le 81 de 15 h 57"))

    def test_weekday_without_time_gives_the_first_ones(self):
        self.assertEqual(self.say(line="81", day="saturday"),
                         "Samedi, le premier 81 est à 6 h 05 vers Montgomery, et à 6 h 10 vers Barrière.")

    def test_holiday_uses_its_own_timetable(self):
        self.assertIn("à 6 h 05", self.say(line="81", day="friday"))  # 1 January

    def test_name_of_today_with_a_past_time_is_next_week(self):
        self.assertTrue(self.say(line="81", day="wednesday", depart_after="16:00").startswith("Après 16 h"))
        self.assertTrue(self.say(line="81", day="wednesday", depart_after="15:00").startswith("Mercredi 6 janvier après 15 h"))

    def test_beyond_the_timetable(self):
        self.now("2027-01-09 12:00")
        with self.assertRaisesRegex(t.UserError, "jusqu'au 10 janvier"):
            t.r_transport({"day": "monday"})

    # night
    def test_past_midnight_belongs_to_the_day_before(self):
        self.live = None
        self.now("2026-12-31 00:10")
        self.assertEqual(self.say(line="81"), "D'après l'horaire prévu, le 81 passe dans 10 minutes vers Barrière. "
                                              "Il n'y en a plus vers Montgomery.")

    def test_none_left_tonight(self):
        self.live = None
        self.now("2026-12-30 20:00")
        self.assertEqual(self.say(line="71"), "Il n'y a plus de 71 ce soir. Le premier demain est à 15 h 46 vers Delta, "
                                              "puis à 15 h 52.")

    def test_none_left_after_midnight(self):
        self.live = None
        self.now("2026-12-31 01:00")
        self.assertEqual(self.say(line="81"), "Il n'y a plus de 81 cette nuit. Le premier est à 5 h 10 vers Montgomery, "
                                              "et à 5 h 20 vers Barrière.")

    def test_after_midnight_asked_in_the_evening(self):
        self.now("2026-12-30 22:00")
        self.assertIn("à 0 h 20 vers Barrière", self.say(line="81", depart_after="00:15"))

    # refusals and questions
    def test_line_or_destination_not_served(self):
        for fields, words in (({"line": "99"}, "Le 99 ne passe pas"),
                              ({"line": "81", "destination": "Delta"}, "Le 81 ne va pas à Delta directement, mais le 71 y va"),
                              ({"destination": "Tombouctou"}, "pas de trajet direct vers Tombouctou"),
                              ({"mode": "metro"}, "pas de métro")):
            with self.assertRaisesRegex(t.UserError, words):
                t.r_transport(fields)

    def test_stib_spelling_and_other_line_for_a_destination(self):
        self.assertIn("pour Cimetière d'Ixelles, le 71", self.say(destination="cimetière d'Ixelles"))

    def test_unclear_fields_ask_one_question(self):
        for fields in ({"arrive_by": "16:00"}, {"depart_after": "cinq heures"}, {"depart_after": "25:00"},
                       {"depart_after": "16:00", "arrive_by": "17:00", "destination": "Delta"},
                       {"depart_after": "16:00", "in_minutes": "10"}, {"day": "après-demain"}, {"in_minutes": "bientôt"},
                       {"in_minutes": "10", "day": "tomorrow"}):
            r = t.r_transport(fields)
            self.assertTrue(r["ask"], fields)
            self.assertTrue(r["say"].endswith("?"))

    def test_nothing_set_up_yet(self):
        self.write(t.TIMETABLE_FILE, {})
        with self.assertRaisesRegex(t.UserError, "pas encore les horaires"):
            t.r_transport({})
        self.write(t.TRANSPORT_SETTINGS, {})
        with self.assertRaisesRegex(t.UserError, "ton arrêt"):
            t.r_transport({})


if __name__ == "__main__":
    unittest.main()
