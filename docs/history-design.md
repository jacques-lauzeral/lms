# Listening history — design

Status: **approved 2026-12-30**. Stage 1 (questions by date, replay) implemented; stage 2 (LMS
listener) not started.

Spec: the "Listening history" section of `tests/scenarios.md`.

## Goal

> — Avant-hier, j'ai écouté quoi comme podcasts ?
> — Deux : « Titre A », de l'émission X, le matin, et « Titre B », de l'émission Y, le soir. Tu veux
> en reprendre un ?
> — Ah oui, celui du matin.
> — Je mets « Titre A ».

Out of scope for now: restarting at the position where listening stopped (see "Later").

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
| `url` | original address (not the podrelay one); album ID for music | new |
| `player` | `Radio` | exists |
| `origin` | `assistant` / `device` | new |
| `listened` | seconds actually played | new |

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
  « aujourd'hui », « hier », « avant-hier », « il y a N jours », a weekday (the last one past),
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

### `play(..., history_id=None)`

- Replays that exact entry, on the requested player or the default one. `what` becomes optional
  when `history_id` is given.
- Older entry with no address: look the title up in followed shows; if it isn't found, say so.
  **Never fall back to a YouTube search** here.

### Choosing "celui-là"

The model does this from the results in the conversation: one result → that one; « celui du matin »
or « celui sur l'Empire ottoman » → the matching `id`; still ambiguous → one short question. The tool
descriptions say so, and tell the model never to read an `id` aloud.

« Reprends » alone stays `control(resume)`: un-pause what's loaded on the player.

## Limits

- Plays started on the device are only known from the day the listener is deployed.
- The history belongs to the household: it can't tell who was listening.

## To check first

1. Which LMS notifications arrive, with which details, for each case: podcast from the Radio's
   menu, preset button, album, YouTube menu. Playing these makes sound on the Radio.
2. That the assistant's follow-up question keeps the conversation open on the voice device, so
   « celui du matin » reaches the model with the previous exchange.

## Build order

1. **Questions by date**: new `recent` filters, IDs, extra fields and `play(history_id)`, using
   assistant-started plays. Useful on its own.
2. **LMS listener**: plays started on the device, listening time, the 2-minute rule.

Each stage: offline tests → deploy lms-tools and the Home Assistant scripts → voice-test the
scenarios. Both scripts are already exposed to Assist.

## Tests (offline, simulated LMS and clock)

- Every `when` form, including 13:00 (morning and afternoon) and 19:00 (afternoon and evening), an evening past midnight, a clock change, and nonsense.
- Filters by type, show and player; duplicates; false starts; `unknown` entries.
- Old-format file loads; 90-day clean-up; IDs never reused.
- `play(history_id)`: normal, unknown ID, older entry without address, no YouTube fallback.
- Listener: assistant play recorded once, album as one entry, station title changes, pause/resume,
  reconnection.

## Later

Resuming at the saved position: `listened` isn't enough (it isn't a position), so this needs a
`position` field and a check that the Radio can jump inside a podcast, directly and via podrelay.

## Decisions approved 2026-12-30

1. Evening 18:00–2:00 (overlaps the afternoon until 20:00).
2. 90 days of history.
3. Until positions are supported, « reprends celui-là » restarts the episode from the beginning.
