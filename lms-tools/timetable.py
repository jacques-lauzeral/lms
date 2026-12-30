#!/usr/bin/env python3
"""
STIB timetable for lms-tools (docs/transport-design.md): downloads the public file and keeps only
the trips through the household's usual stop.

Run as a separate process by lms-tools, so that the memory used goes back to the system:
  timetable.py <settings file> <timetable file>

Source: STIB-MIVB – Open Data (CC BY 4.0), https://data.belgianmobility.io

Timetable file:
  stop, built (YYYY-MM-DD), start/end (period covered), version
  names     {name written by STIB: French name}, for stops and termini
  days      {YYYY-MM-DD: [service ids running that day]}
  patterns  trips with the same line, direction, stops and travel times, from the usual stop on:
            {line, mode, direction, terminus, stops: [[name, minutes from the usual stop]...],
             platform, departures: {service id: [minutes after midnight; may exceed 24 h]}}
"""
import csv
import datetime
import io
import json
import os
import re
import shutil
import sys
import unicodedata
import urllib.request
import zipfile

# Address published for use without an account: 100 requests a day, 10 a minute.
API = os.environ.get("STIB_API", "https://api-management-discovery-production.azure-api.net/api")
GTFS_URL = API + "/gtfs/feed/stibmivb/static"
UA = "lms-tools/1.0"
MODES = {"0": "tram", "1": "metro", "3": "bus"}  # GTFS route_type
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def _norm(s):
    s = unicodedata.normalize("NFKD", str(s or ""))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def download(path):
    req = urllib.request.Request(GTFS_URL, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as r, open(path, "wb") as fh:
        shutil.copyfileobj(r, fh)


def _rows(z, name):
    """Rows read one by one, straight from the zip."""
    if name not in z.namelist():
        return
    with z.open(name) as fh:
        yield from csv.DictReader(io.TextIOWrapper(fh, "utf-8-sig", newline=""))


def _minutes(hhmmss):
    h, m = hhmmss.split(":")[:2]
    return int(h) * 60 + int(m)


def _iso(yyyymmdd):
    return datetime.datetime.strptime(yyyymmdd, "%Y%m%d").date()


def _days(z, services):
    """{date: services running}, limited to the given services; exceptions applied."""
    days = {}
    for c in _rows(z, "calendar.txt"):
        if c["service_id"] not in services:
            continue
        day, end = _iso(c["start_date"]), _iso(c["end_date"])
        while day <= end:
            if c[WEEKDAYS[day.weekday()]] == "1":
                days.setdefault(day.isoformat(), set()).add(c["service_id"])
            day += datetime.timedelta(days=1)
    for x in _rows(z, "calendar_dates.txt"):
        if x["service_id"] in services:
            day = days.setdefault(_iso(x["date"]).isoformat(), set())
            (day.add if x["exception_type"] == "1" else day.discard)(x["service_id"])
    return {d: sorted(s) for d, s in sorted(days.items())}


def _trips(z):
    """(trip id, [(sequence, stop id, minutes)...]) for each trip, holding one trip at a time."""
    current, stops, seen = None, [], set()
    for x in _rows(z, "stop_times.txt"):
        if x["trip_id"] != current:
            if current is not None:
                yield current, sorted(stops)
            current, stops = x["trip_id"], []
            if current in seen:
                raise ValueError("stop_times.txt is no longer grouped by trip")
            seen.add(current)
        at = x["departure_time"] or x["arrival_time"]
        if at.strip():
            stops.append((int(x["stop_sequence"]), x["stop_id"], _minutes(at)))
    if current is not None:
        yield current, sorted(stops)


def _terminus(headsign, last_stop, names):
    """French name of the terminus. « GRAND-PLACE DÉVIÉ MARCHÉ » (diverted) -> « Grand-Place »."""
    if headsign in names:
        return names[headsign]
    starts = [n for n in names if headsign.startswith(n + " ")]
    return names[max(starts, key=len)] if starts else last_stop


def build(zip_path, stop, today):
    with zipfile.ZipFile(zip_path) as z:
        french = {x["field_value"]: x["translation"] for x in _rows(z, "translations.txt")
                  if x["table_name"] == "stops" and x["field_name"] == "stop_name" and x["language"] == "fr"}
        raw = {x["stop_id"]: x["stop_name"] for x in _rows(z, "stops.txt")}
        names = {n: french.get(n) or n.title() for n in raw.values()}
        usual = {i for i, n in raw.items() if _norm(stop) in (_norm(n), _norm(names[n]))}
        if not usual:
            raise ValueError(f"no stop named {stop!r} in the STIB file")
        lines = {x["route_id"]: (x["route_short_name"], MODES.get(x.get("route_type"), "")) for x in _rows(z, "routes.txt")}
        info = {x["trip_id"]: (x["route_id"], x["direction_id"], x["trip_headsign"], x["service_id"])
                for x in _rows(z, "trips.txt")}
        patterns, services = {}, set()
        for trip, stops in _trips(z):
            for i, (_, sid, leaves) in enumerate(stops):
                # Leaves the usual stop: neither the end of the trip nor a second platform just after.
                if sid not in usual or i + 1 == len(stops) or stops[i + 1][1] in usual:
                    continue
                route, direction, headsign, service = info[trip]
                rest = tuple((names[raw[s]], at - leaves) for _, s, at in stops[i + 1:])
                key = (lines[route], direction, _terminus(headsign, rest[-1][0], names), sid, rest)
                patterns.setdefault(key, {}).setdefault(service, set()).add(leaves)
                services.add(service)
        if not patterns:
            raise ValueError(f"no departures from {stop!r} in the STIB file")
        days = _days(z, services)
        feed = next(_rows(z, "feed_info.txt"), {})
    used = {k[2] for k in patterns} | {n for k in patterns for n, _ in k[4]}
    return {
        "stop": stop, "built": today.isoformat(), "start": min(days), "end": max(days),
        "version": feed.get("feed_version", ""),
        "names": {r: n for r, n in names.items() if n in used},
        "days": days,
        "patterns": [{"line": line, "mode": mode, "direction": direction, "terminus": terminus, "platform": platform,
                      "stops": [list(s) for s in rest],
                      "departures": {s: sorted(m) for s, m in deps.items()}}
                     for ((line, mode), direction, terminus, platform, rest), deps in patterns.items()]}


def refresh(stop, target, today=None):
    """Replaces the target only once the new timetable is complete."""
    archive, tmp = target + ".zip", target + ".tmp"
    try:
        download(archive)
        table = build(archive, stop, today or datetime.date.today())
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(table, fh, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, target)
        return table
    finally:
        for f in (archive, tmp):
            if os.path.exists(f):
                os.remove(f)


def main(settings, target):
    os.nice(10)  # playback and answers come first
    with open(settings, encoding="utf-8") as fh:
        stop = json.load(fh)["stop"]
    table = refresh(stop, target)
    print(f"timetable: {len(table['patterns'])} patterns, {table['start']} to {table['end']}", flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:3])
