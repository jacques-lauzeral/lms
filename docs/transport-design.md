# Public transport by voice — design

Status: **approved 2026-12-30**. Built and deployed 2026-12-30. Still to do: private settings
on the Pi, exposing to Assist, phrasing check with Gemini, voice tests.

Spec: the "Public transport" section of `tests/scenarios.md`.

This repo is public, so the household's real stop is never written here, in the tests or in the
tool descriptions. Examples use Flagey and tram 81.

## Goal

> — C'est quand le prochain 81 ?
> — Le 81 passe dans 3 minutes vers Montgomery, et dans 5 minutes vers Barrière.

> — Pour être à Barrière à 16 h 10, quel 81 je dois prendre ?
> — Prends celui de 15 h 57, tu arrives vers 16 h 08.

Scope: STIB, direct trips from the household's usual stop. Not in this version: trips with a
change, trips back to the stop, other operators, trains, disruption messages.

## Who does what (agreed 2026-12-30)

- **Gemini understands the sentence**, however it is phrased, and fills in fixed fields.
- **lms-tools does everything else**: real date, lookup, choice of the departure, French answer.
  It never interprets French time expressions.
- Gemini passes « samedi » as `saturday`, not as a date: no calendar arithmetic for the model.
- The answer always repeats the time, and the day when it isn't today, so a misunderstanding is
  heard at once.

### How Gemini knows what to do

Like the existing tools: Home Assistant sends Gemini the list of exposed scripts with each request,
with their descriptions and fields. The descriptions are the instructions; the fields are the format.

1. User: « Faut que je sois à Barrière pour quatre heures dix, je prends quel 81 ? »
2. Gemini replies with a tool call, not a sentence:
   `lms_transport {"line": "81", "destination": "Barrière", "arrive_by": "16:10"}`
3. Home Assistant runs the script, which calls
   `GET /transport?line=81&destination=Barrière&arrive_by=16:10` on lms-tools.
4. lms-tools returns `{"say": "Prends celui de 15 h 57, tu arrives vers 16 h 08."}`.
5. Gemini reads `say` out.

This guides the model but doesn't guarantee the right choice: hence the checks in lms-tools, the
time repeated in the answer, and the phrasing tests.

## The tool

HA script `lms_transport` ("Transport - Next departures"), route `GET /transport`. All fields are
optional.

| Field | Values | Example |
|---|---|---|
| `line` | line number | `81` |
| `mode` | `tram`, `bus`, `metro`; when no line is named (added while building) | « le prochain bus » → `bus` |
| `destination` | stop or terminus, in the user's words | `Barrière` |
| `day` | `today` (default), `tomorrow`, `monday` … `sunday` | « samedi » → `saturday` |
| `depart_after` | `HH:MM`, 24 h | « vers cinq heures et demie » → `17:30` |
| `arrive_by` | `HH:MM`, 24 h; needs `destination` | « pour 16 h » → `16:00` |
| `in_minutes` | number | « dans une petite demi-heure » → `30` |

Rules for the model, in the tool description:

- No time mentioned → leave the time fields empty (live times). Never invent one.
- « Cinq heures » → the likely half of the day (`17:00` in the afternoon).
- « Samedi matin, le premier bus » → `day=saturday`, `depart_after=05:00`.
- Never answer about times from memory: always call the tool, and read `say` back.

Rules in lms-tools:

- `depart_after`, `arrive_by` and `in_minutes` exclude each other. More than one, or a badly formed
  value → one short question (`ask: true`), never a guess.
- A weekday means the next one; today's own name means today, unless the time has passed.
- `depart_after` includes a departure at exactly that time; `arrive_by` an arrival at exactly that
  time.
- No line: all lines in `transport.json`, soonest first; « le prochain bus » keeps only the buses.

## Answers

- **No destination → both directions** (agreed 2026-12-30), one departure each; the next two
  when the line only leaves the stop in one direction. The two directions
  come from the timetable's direction, not from the name shown: some trips stop short, and then the
  real terminus is said.
- **With a destination** → that direction only, the next two departures. Any stop on the way counts,
  not just the terminus. Only trips that go there *after* the usual stop count.
- **`arrive_by`** → the last departure that arrives in time, with its arrival time.
- Under one minute → « arrive tout de suite ». Beyond 30 minutes → the clock time.
- When live times are unavailable → « D'après l'horaire prévu, … ».
- Nothing found → a plain sentence: « Il n'y a plus de 81 ce soir. Le premier demain est à … »;
  « Le 81 ne va pas à … directement. ».
- Stop names in normal case, from the French names in the STIB file (« Cimetière d'Ixelles », not
  « CIM. D'IXELLES »). User words are matched against both forms with the existing `closest(...)`.

## Data (checked 2026-12-30)

Source: Belgian Mobility open data portal, `https://data.belgianmobility.io`. Both addresses below
answered the work PC without a key; live times also answered from the Pi.

| | Live waiting times | Timetable (GTFS) |
|---|---|---|
| Address, under `https://api-management-discovery-production.azure-api.net/api` | `/datasets/stibmivb/rt/WaitingTimes?where=pointid="…"` | `/gtfs/feed/stibmivb/static` |
| Content | the next departures (two per line and direction when checked) | about 4 weeks (21 Dec – 17 Jan when checked) |
| Size | small once filtered by stop | 17 MB zip, `stop_times.txt` 102 MB unzipped |
| Refresh | on demand, kept 30 s | when the copy is older than today |

- **Terms** (in force 1 January 2026): CC BY 4.0; without an account 100 requests a day, 10 a
  minute. No account for now: one request per live question plus one download a day. If the limit
  is reached (HTTP 429), answer from the timetable. A free account raises it to 12,000 a day; its
  key goes in the `bmc-partner-key` header.
- **Attribution** required: « Source: STIB-MIVB – Open Data – [date] », in the README and the tool's
  JSON answer, not spoken.
- This is the address the portal publishes for use without an account. With a key, the address is
  `https://api.belgianmobility.io/api` instead (it refuses requests without one).

### Which source

| Question | Source |
|---|---|
| no time given | live, timetable if live fails |
| `in_minutes`, or a time covered by the live departures | live for the departure |
| any other time or day | timetable |
| `arrive_by` | timetable; if leaving soon, the departure is corrected with the live time |

A live departure has no trip number. Its arrival time is the live departure plus the planned travel
time of the nearest planned trip, hence « vers 16 h 08 ».

### On the Pi

- The Pi is switched off at night, so there is no fixed hour. At start-up, then every hour, lms-tools
  checks its copy: missing or older than today → refresh in the background. Questions asked meanwhile
  use the previous copy; if there is none yet: « Je n'ai pas encore les horaires, réessaie dans
  quelques minutes. ».
- Refresh: download the zip to disk, read
  `stop_times.txt` line by line without unzipping it, keep only the trips through the usual stop,
  and write `/var/lib/lms-tools/timetable.json`, replaced only when complete.
- Measured on the Pi (2026-12-30): 9 s including the download, 67 MB of memory at peak, a 76 KB file.
  The build (`lms-tools/timetable.py`) runs in a **separate short-lived process**, so that memory goes
  back to the system.
- If a refresh fails (no network yet, site down), the previous copy is kept and used while it covers
  the date; the next hourly check tries again.
- STIB days run past midnight (`25:10` = 1:10 the next day): just after midnight, yesterday's
  service is searched too. Exceptions come from `calendar_dates.txt`.

## Private settings

`/var/lib/lms-tools/transport.json`, on the Pi only, never in the repo:

```json
{"stop": "Flagey", "lines": ["81", "71"]}
```

`stop` covers every platform with that name. Platform numbers can carry a letter in the timetable
(`3572F`); the live feed only knows the number (`3572`). `deploy.sh` doesn't touch this file.
Without it, the tool answers « Je ne connais pas encore ton arrêt. ».

Gemini does see stop names said by the user or present in the answers.

## Tests

- **Offline** (small made-up timetable, simulated live feed): both directions; destination on the
  way, terminus and unknown; `depart_after`, `arrive_by` and `in_minutes`, including exact
  boundaries; tomorrow and weekdays; after midnight; calendar exceptions; short trips; live failure
  and 429; contradictory or malformed fields; missing settings; a copy from
  yesterday triggers a refresh, today's doesn't; a failed download keeps the old copy.
- **Phrasing**, against the real Gemini models (main and backup): a list of varied sentences with
  the expected fields, run by hand because it uses the free quota. Not part of the offline tests.
- **Voice**: every row of the "Public transport" section.

## Build steps

1. Timetable download and index, with tests; measure on the Pi.
2. `/transport` route with timetable, then live times, with tests.
3. HA script; deploy; user exposes `script.lms_transport` to Assist.
4. Phrasing check on both models, then voice tests.

## Approved 2026-12-30

1. The tool's fields.
2. Two departures when a destination is given, one per direction otherwise.
3. No STIB account for now.
