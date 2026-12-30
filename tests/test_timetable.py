"""Offline tests for the STIB timetable: a small made-up file, no network."""
import contextlib
import datetime
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile

os.environ.setdefault("STATE_DIRECTORY", tempfile.mkdtemp(prefix="lms-tools-test-"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lms-tools"))
import lms_tools as t  # noqa: E402
import timetable as tt  # noqa: E402

TODAY = datetime.date(2026, 12, 30)  # a Wednesday
WEEK = "monday,tuesday,wednesday,thursday,friday,saturday,sunday"
FILES = {
    "stops.txt": "stop_id,stop_name\n1,FLAGEY\n1F,FLAGEY\n2,BARRIERE\n3,CIM. D'IXELLES\n4,MONTGOMERY\n5,BAILLI\n",
    "routes.txt": "route_id,route_short_name,route_type\nr81,81,0\nr71,71,3\n",
    "translations.txt": "table_name,field_name,language,translation,field_value\n"
                        "stops,stop_name,fr,Flagey,FLAGEY\nstops,stop_name,nl,Flagey,FLAGEY\n"
                        "stops,stop_name,fr,Barrière,BARRIERE\nstops,stop_name,nl,Bareel,BARRIERE\n"
                        "stops,stop_name,fr,Cimetière d'Ixelles,CIM. D'IXELLES\n"
                        "stops,stop_name,fr,Montgomery,MONTGOMERY\n",
    "trips.txt": "route_id,service_id,trip_id,trip_headsign,direction_id\n"
                 "r81,week,a,BARRIERE,1\nr81,week,b,BARRIERE,1\nr81,sat,c,MONTGOMERY,0\n"
                 "r71,week,loop,CIM. D'IXELLES DÉVIÉ MARCHÉ,0\nr71,week,ends,FLAGEY,1\nr71,week,late,NAVETTE,0\n"
                 "r71,other,far,BARRIERE,0\n",
    "calendar.txt": f"service_id,{WEEK},start_date,end_date\n"
                    "week,1,1,1,1,1,0,0,20261228,20270103\nsat,0,0,0,0,0,1,0,20261228,20270103\n"
                    "other,1,1,1,1,1,1,1,20261201,20270301\n",
    "calendar_dates.txt": "service_id,date,exception_type\nweek,20270101,2\nsat,20270101,1\n",
    "feed_info.txt": "feed_publisher_name,feed_version\nSTIB,v1\n",
    "stop_times.txt": "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
                      "a,15:50:00,15:50:00,4,1\na,15:57:00,15:57:30,1,2\na,16:02:00,16:02:00,5,3\na,16:08:00,16:08:00,2,4\n"
                      # Same trip later, rows out of order.
                      "b,16:15:00,16:15:00,2,4\nb,16:04:00,16:04:00,1,2\nb,16:09:00,16:09:00,5,3\n"
                      "c,10:00:00,10:00:00,1,1\nc,10:14:00,10:14:00,4,2\n"
                      # Starts and ends at the usual stop, on two platforms at the start.
                      "loop,08:00:00,08:00:00,1,1\nloop,08:01:00,08:01:00,1F,2\nloop,08:13:00,08:13:00,3,3\nloop,08:30:00,08:30:00,1,4\n"
                      "ends,09:00:00,09:00:00,3,1\nends,09:12:00,09:12:00,1,2\n"
                      "late,25:10:00,25:10:00,1,1\nlate,25:20:00,25:20:00,5,2\n"
                      "far,07:00:00,07:00:00,5,1\nfar,07:05:00,07:05:00,2,2\n",
}


def make_zip(path, **changes):
    with zipfile.ZipFile(path, "w") as z:
        for name, content in {**FILES, **changes}.items():
            z.writestr(name, content)


class TestBuild(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="timetable-")
        self.zip = os.path.join(self.dir, "stib.zip")

    def build(self, stop="Flagey", **changes):
        make_zip(self.zip, **changes)
        return tt.build(self.zip, stop, TODAY)

    def pattern(self, table, terminus):
        found = [p for p in table["patterns"] if p["terminus"] == terminus]
        self.assertEqual(len(found), 1, found)
        return found[0]

    def test_trips_with_the_same_route_are_grouped(self):
        p = self.pattern(self.build(), "Barrière")
        self.assertEqual((p["line"], p["mode"], p["direction"], p["platform"]), ("81", "tram", "1", "1"))
        self.assertEqual(p["stops"], [["Bailli", 5], ["Barrière", 11]])  # nothing before the usual stop
        self.assertEqual(p["departures"], {"week": [15 * 60 + 57, 16 * 60 + 4]})

    def test_loop_leaves_once_and_diversion_text_is_dropped(self):
        p = self.pattern(self.build(), "Cimetière d'Ixelles")
        self.assertEqual(p["platform"], "1F")
        self.assertEqual(p["departures"], {"week": [8 * 60 + 1]})
        self.assertEqual(p["stops"], [["Cimetière d'Ixelles", 12], ["Flagey", 29]])

    def test_trips_ending_at_or_avoiding_the_stop_are_left_out(self):
        table = self.build()
        self.assertEqual(sorted(p["terminus"] for p in table["patterns"]),
                         ["Bailli", "Barrière", "Cimetière d'Ixelles", "Montgomery"])
        self.assertNotIn("other", {s for p in table["patterns"] for s in p["departures"]})

    def test_after_midnight_and_unknown_terminus(self):
        p = self.pattern(self.build(), "Bailli")  # « NAVETTE » is no stop: last stop of the trip
        self.assertEqual(p["departures"], {"week": [25 * 60 + 10]})

    def test_days_with_exceptions(self):
        table = self.build()
        self.assertEqual(table["days"]["2026-12-31"], ["week"])
        self.assertEqual(table["days"]["2027-01-01"], ["sat"])  # New Year's Day runs like a Saturday
        self.assertEqual(table["days"]["2027-01-02"], ["sat"])
        self.assertEqual((table["start"], table["end"]), ("2026-12-28", "2027-01-02"))

    def test_stop_is_found_by_either_name(self):
        for name in ("cimetiere d'ixelles", "CIM. D'IXELLES"):
            self.assertEqual(self.build(name)["patterns"][0]["line"], "71")

    def test_names_link_stib_spelling_to_french(self):
        self.assertEqual(self.build()["names"]["BARRIERE"], "Barrière")

    def test_unknown_stop_and_ungrouped_file_are_refused(self):
        with self.assertRaises(ValueError):
            self.build("Nulle part")
        with self.assertRaises(ValueError):
            self.build(**{"stop_times.txt": FILES["stop_times.txt"] + "a,17:00:00,17:00:00,3,5\n"})


class TestRefresh(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="timetable-")
        self.target = os.path.join(self.dir, "timetable.json")
        self._saved = (tt.download, t.TRANSPORT_SETTINGS, t.TIMETABLE_FILE, t._now, t.subprocess.run)
        t.TRANSPORT_SETTINGS = os.path.join(self.dir, "transport.json")
        t.TIMETABLE_FILE = self.target
        t._now = lambda: datetime.datetime(2026, 12, 30, 9, 0)

    def tearDown(self):
        tt.download, t.TRANSPORT_SETTINGS, t.TIMETABLE_FILE, t._now, t.subprocess.run = self._saved

    def write(self, path, obj):
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(obj, fh)

    def test_refresh_writes_the_table_and_cleans_up(self):
        tt.download = make_zip
        tt.refresh("Flagey", self.target, TODAY)
        self.assertEqual(os.listdir(self.dir), ["timetable.json"])
        with open(self.target, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["built"], "2026-12-30")

    def test_failed_download_keeps_the_old_copy(self):
        self.write(self.target, {"old": True})

        def broken(path):
            with open(path, "wb") as fh:
                fh.write(b"half a file")

        tt.download = broken
        with self.assertRaises(zipfile.BadZipFile):
            tt.refresh("Flagey", self.target, TODAY)
        self.assertEqual(os.listdir(self.dir), ["timetable.json"])
        with open(self.target, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), {"old": True})

    def test_when_a_refresh_is_needed(self):
        self.assertFalse(t._timetable_outdated())  # no stop configured: nothing to do
        self.write(t.TRANSPORT_SETTINGS, {"stop": "Flagey"})
        self.assertTrue(t._timetable_outdated())  # no copy yet
        self.write(self.target, {"stop": "Flagey", "built": "2026-12-29"})
        self.assertTrue(t._timetable_outdated())
        self.write(self.target, {"stop": "Flagey", "built": "2026-12-30"})
        self.assertFalse(t._timetable_outdated())
        self.write(t.TRANSPORT_SETTINGS, {"stop": "Bailli"})
        self.assertTrue(t._timetable_outdated())  # the household changed stop

    def test_failed_process_is_reported_not_raised(self):
        t.subprocess.run = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "Traceback\nURLError: no network\n")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertFalse(t._refresh_timetable())
        self.assertIn("no network", out.getvalue())


if __name__ == "__main__":
    unittest.main()
