# Listening history — design

Status: **approved 2026-12-30**. Stage 1 (questions by date, replay) deployed; stage 2 (LMS
listener, resuming) deployed. Both voice-tested the same day.

Spec: the "Listening history" section of `tests/scenarios.md`.

## Goal

> — Avant-hier, j'ai écouté quoi comme podcasts ?
> — Deux : « Titre A », de l'émission X, le matin, et « Titre B », de l'émission Y, le soir. Tu veux
> en reprendre un ?
> — Ah oui, celui du matin.
> — Je mets « Titre A ».

Stage 1 replays from the beginning; stage 2 resumes where listening stopped (see "Resuming at the
saved position").

## What exists today (checked on the Pi, 2026-12-30)

- **lms-tools `history.json`**: last 200 plays *started by the assistant*, each with date, type,
  title and player. No show, no audio address. `recent` can't filter by date or type, and doesn't
  return the date.
- **LMS Podcasts plugin, "recently played"**: last 50 episodes with title, address and duration,
  but **no date**, so it can't answer "avant-hier".

## Decisions agreed in discussion

1. The history is **our own**, kept by lms-tools. LMS is not queried for past plays, and technical
   logs (`journalctl`, `server.log`) are not used.
2. **One file**: extend `history.json`; no second events file.
3. Plays shorter than **2 minutes** are false starts and are ignored in answers.
4. "Le matin" is **5:00–14:00** and "l'après-midi" is **12:00–20:00**: parts of the day overlap on
   purpose, so something played at 13:00 is found either way.

## Recording

### Entry

| Field | Example | Note |
|---|---|---|
| `id` | `412` | new; increasing, never reused |
| `at` | timestamp | exists |
| `kind` | `podcast` / `music` / `station` / `youtube` / `unknown` | `unknown` is new |
| `name` | episode, album or station | exists |
| `show` | podcast/YouTube show, or album artist | new |
| `url` | address given to LMS, without `podcast://`; `album:<id>` for music | new; compared by its original address, podrelay removed |
| `player` | `Radio` | exists |
| `origin` | `assistant` / `device` | new |
| `listened` | seconds actually played | new, stage 2 |
| `position` | seconds into the episode where listening stopped; podcasts only | new, stage 2 |
| `duration` | episode length in seconds, when LMS knows it | new, stage 2 |

Entries are kept **90 days** (instead of the last 200). Existing entries stay valid with the new
fields missing; they get an `id` on first load.

### Listening to LMS

A background thread in lms-tools stays connected to LMS and receives its playback notifications
(new track, pause, stop), reconnecting if LMS restarts. This is what captures plays started from
the Radio's buttons and menus, and what measures `listened`.

- **No double entry**: when the assistant starts something, `_log_play` writes the entry. A
  notification for the same player and address within a few seconds completes that entry.
- **Albums**: one entry per album, not per track.
- **Stations**: one entry per listening session, not one per programme or song title change.
- **Pause then resume** continues the same entry.

### Saving the position (podcasts)

Notifications alone aren't enough: when something else is started or the Radio is switched off, the
position may already be gone, and a power cut may send nothing. So:

- **Ping**: while something is playing, lms-tools asks LMS for the position every **30 seconds**
  (stations and albums too: it's the only way to notice that the Radio was switched off). It is written to `history.json` about **once a minute**, to spare the SD card.
- **Pause**: the exact position is saved immediately.
- The same ping measures `listened`, used by the 2-minute rule.

At worst, about a minute of position is lost.

### What LMS really sends (captured on the Radio, 2026-12-30)

| Action on the Radio | LMS sends | Consequence |
|---|---|---|
| Preset | a burst of about 10 messages, « newsong » last, up to 8 s later | only « newsong » starts an entry |
| Podcast from the menu | address prefixed with `podcast://` | prefix removed |
| Pause | exact position, at once | saved |
| Resume | « newsong » again, twice | same item: same entry |
| Album, next track | album ID with each track | same album: same entry |
| YouTube menu | title ending in « (56 min) » | duration removed |
| Switch off | **nothing**; still "play", power on, time frozen, only `player_connected` is 0 | detected by the ping |

Just before « newsong », LMS shows the new item with the previous one's time: positions are ignored
until then.

### Finding the type of a play started on the device

| LMS address matches | `kind` |
|---|---|
| a preset or favourite station | `station` |
| podrelay, or an episode of a followed feed | `podcast` |
| lms-tools `/yt/audio` | `youtube` |
| a library track | `music` |
| nothing | `unknown` |

`unknown` entries are only mentioned when the question has no type, never as podcasts.

## Tools

No new tool: `recent` and `play` are extended.

### `recent(when=None, kind=None, show=None, player=None, limit=10)`

- `when` is passed as the user said it; **lms-tools computes the dates**, not the model. Supported:
  « aujourd'hui », « tout à l'heure » (= today), « hier », « avant-hier », « il y a N jours », a weekday (the last one past),
  « cette semaine », « la semaine dernière », or a `YYYY-MM-DD` date, each optionally with
  « matin », « après-midi » or « soir »; also « ce matin », « cet après-midi », « ce soir ».
- Parts of the day: morning 5:00–14:00, afternoon 12:00–20:00, evening 18:00–2:00 the next day.
  In answers, a play in an overlap (12:00–14:00, 18:00–20:00) is described by its time (« vers
  13 heures », « vers 19 heures ») rather than by a part of the day.
- A day runs from 2:00 to 2:00, so listening after midnight belongs to the evening before.
- A `when` that isn't understood gets a short question back, never an unfiltered list.
- The same item played several times in the period is returned once (latest play). Entries with no
  `listened` (older ones) are kept.
- `say` names at most three items, with show and part of the day, and ends with « Tu veux en
  reprendre un ? » when they can be replayed. Nothing found: « Je n'ai rien noté pour avant-hier. »
- Each result returns `id`, `name`, `show`, `kind`, `player` and a readable day and time.

**`resume=true`** (added after two live tests on 2026-12-30 where the model found the episode, then
never called `play`): find and start in **one call**. One match → played, at its saved position.
Several → « … Lequel veux-tu ? ». No period or show given → the last item played, stations excluded.
`player` is then where to play, not a filter. The field is required, so the model has to choose.

### `play(..., history_id=None)`

- Replays that exact entry, on the requested player or the default one. `what` becomes optional
  when `history_id` is given.
- Older entry with no address: look the title up in followed shows; if it isn't found, say so.
  **Never fall back to a YouTube search** here.

### Resuming at the saved position

- `play(history_id)` on a podcast restarts **15 seconds before** the saved position. Answer:
  « Je reprends *titre* là où tu en étais. »
- **Less than 2 minutes left** → the episode counts as finished and restarts from the beginning:
  « Je mets *titre*. » Same when no position was saved.
- The position belongs to the episode, not the player: stop in the kitchen, resume in the living
  room. If the episode was played several times, the latest position counts.
- lms-tools must **wait until the episode is really playing** before jumping (LMS `status`: playing,
  time above 0, `can_seek`, duration known), and check that the jump took effect. If it didn't, the
  episode plays from the beginning.
- Since 2026-12-30 this happens **in the background, after the answer** (waiting took about 8 s). So a
  failed jump has already been announced as « Je reprends… »: accepted by the user; it is logged
  (`journalctl -u lms-tools`, « resume: »). Another episode started meanwhile cancels the jump.

Tested on the Radio, 2026-12-30, with LMS `time <seconds>`: works with a direct feed and through
podrelay. A jump sent right after `playlist play` is silently ignored; the episode was ready after
about 2 seconds. Positions are those reported by LMS, not confirmed by ear.

### Choosing "celui-là"

The model does this from the results in the conversation: one result → that one; « celui du matin »
or « celui sur l'Empire ottoman » → the matching `id`; still ambiguous → one short question. The tool
descriptions say so, and tell the model never to read an `id` aloud.

« Reprends » alone stays `control(resume)`: un-pause what's loaded on the player.

## Limits

- Plays started on the device are only known from the day the listener is deployed.
- Positions exist only for episodes played after stage 2 is deployed.
- A moment of the beginning may be heard before the jump.
- YouTube always restarts from the beginning: its audio is converted on the fly.
- The history belongs to the household: it can't tell who was listening.

## To check first

1. ~~Which LMS notifications arrive, with which details~~ — done, see "What LMS really sends".
2. That the assistant's follow-up question keeps the conversation open on the voice device, so
   « celui du matin » reaches the model with the previous exchange.

## Build order

1. **Questions by date**: new `recent` filters, IDs, extra fields and `play(history_id)`, using
   assistant-started plays. Useful on its own.
2. **LMS listener**: plays started on the device, listening time, the 2-minute rule, saved positions
   and resuming.

Each stage: offline tests → deploy lms-tools and the Home Assistant scripts → voice-test the
scenarios. Both scripts are already exposed to Assist.

## Tests (offline, simulated LMS and clock)

- Every `when` form, including 13:00 (morning and afternoon) and 19:00 (afternoon and evening), an evening past midnight, a clock change, and nonsense.
- Filters by type, show and player; duplicates; false starts; `unknown` entries.
- Old-format file loads; 90-day clean-up; IDs never reused.
- `play(history_id)`: normal, unknown ID, older entry without address, no YouTube fallback.
- Listener: assistant play recorded once, album as one entry, station title changes, pause/resume,
  reconnection.
- Position: pinged only while a podcast plays, saved on pause, kept when something else starts.
- Resume: waits for playback, 15 seconds back (never below 0), nearly finished, no position, another
  player, jump that doesn't take effect.

## Decisions approved 2026-12-30

1. Evening 18:00–2:00 (overlaps the afternoon until 20:00).
2. 90 days of history.
3. Until stage 2, « reprends celui-là » restarts the episode from the beginning.
4. Saved positions: ping every 30 seconds, written about once a minute, saved on pause; resume 15
   seconds earlier; under 2 minutes left counts as finished.
