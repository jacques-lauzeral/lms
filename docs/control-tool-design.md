# `control` tool — playback control (design proposal)

Status: **proposal, not yet approved**. Nothing here is implemented.

Spec: the "Playback control" section of `tests/scenarios.md`.

## Why

A live test on 2026-12-28 from the phone (Google AI pipeline) showed the six intent-level tools
cover *what* to play but nothing about *how* it's playing. With no tool for volume, pause, stop,
skip or "what's playing", the model improvises:

- « Baisse le volume au minimum » → it called `play("France Culture")` again (restarting the
  station), then `recent`, then answered « Désolé, je ne peux pas régler le volume car je ne
  détecte pas le lecteur… ». This is the "it can't reach the radio" complaint: the Radio was
  connected the whole time.
- « Stop » → it called `play("stop")`; nothing matched, so `play` fell back to a YouTube search
  and played "Spice Girls – Stop" on the Radio.

## Options considered

1. **Expose `media_player.radio` to Assist** and let Home Assistant's built-in intents
   (`HassSetVolume`, `HassMediaPause`, …) handle it. No code, but it gives the model a second,
   competing way to play things (built-in "search and play" vs `lms_play`), the answers are HA's
   generic phrasing, and it only covers players HA knows as media players.
2. **One new lms-tools tool, `control`** — recommended. Same pattern as the other six: one
   intent-level tool, ready-made French `say`, offline tests, default player Radio.

## The tool

`control(action, value=None, player=None)` → HA script `lms_control` ("LMS - Control playback"),
route `GET /control`.

| `action` | `value` | LMS JSON-RPC | `say` (examples) |
|---|---|---|---|
| `volume_down` | optional step, default 10 | `mixer volume -N` | « J'ai baissé le son. » |
| `volume_up` | optional step, default 10 | `mixer volume +N` | « J'ai monté le son. » |
| `volume_set` | 0–100, or `min` / `max` / `half` | `mixer volume N` | « Le son est à 30. » / « Le son est au plus bas. » |
| `mute` / `unmute` | — | `mixer muting 1/0` | « C'est coupé. » / « Le son est revenu. » |
| `stop` | `target`: `device` / `content` / unset | see "Stopping" below | « En pause. » / « J'arrête. » / « La radio est en veille. » |
| `resume` | — | `pause 0` | « C'est reparti. » |
| `next` / `previous` | — | `playlist index +1/-1` | « Morceau suivant : *titre*. » |
| `status` | — | `status - 1` | « Sur la radio : France Culture, *titre*. » / « Rien ne passe. » |

### Stopping (agreed 2026-12-28)

The verb doesn't matter (« arrête », « stop », « coupe », « suspends », « mets en pause » all mean
the same); the **object** decides:

- « …la radio » (the device) → `stop` + `power 0`: standby.
- « …le programme / le podcast / l'émission » (the content) → `pause 1`: can resume.
- No object → best effort: a live station → `stop` (resuming live is meaningless); a podcast,
  album or YouTube → `pause 1`.

Behaviour rules:

- **Never wakes a player.** Today `get_player()` always sends `power 1`; `control` gets a
  `wake=False` variant. Volume on a Radio in standby is still applied (it takes effect next time)
  and answered with « La radio est éteinte. » plus the new level. `pause`/`next` on a stopped
  player answers « Rien ne passe en ce moment. ».
- **`min` is 0** (agreed 2026-12-28). Default step for up/down: 10.
- **Volume clamped to 0–100**, bounds answered plainly (« Le son est déjà au maximum. »).
- **`next`/`previous` on a live station** → « C'est une radio en direct, il n'y a pas de
  suivant. » (detected from the current item being a station/stream with no playlist after it).
  "Next *episode* of a podcast" stays out of scope (phase 3, « la suivante »).
- **`status`** returns the station/album/episode name plus LMS's current title when it differs
  (radio stations expose the programme name there). Replaces relying on the local
  Speech-to-Phrase phrase, which the AI pipeline never reaches.
- Disconnected player → the existing « n'est pas connecté » message, unchanged.

## Safety net in `play`

`play` gets a guard: if `what` normalizes to a bare control word (« stop », « arrête », « pause »,
« coupe », « silence », « plus fort », « moins fort », …) it runs the matching `control` action
instead of resolving it as a title. The tool descriptions should prevent this, but the 2026-12-28
log shows the model does send it, and playing a random YouTube song is the worst outcome.

## Tool description (for the model)

« Controls what's currently playing on a player: volume (up, down, set, minimum, maximum), mute,
pause, resume, stop, skip to next/previous track, or say what's playing. Use this for any request
about the sound or the current playback — never call play for these. Player defaults to Radio. »

`lms_play`'s description gains one line: « Not for volume, pause, stop or skipping — use
control. »

## Tests (offline, simulated LMS)

One test per action, plus: standby player not woken; volume clamping at both ends; `min` = 0;
`next` on a station; `play("stop")` routes to `control` and doesn't search YouTube; disconnected
player message.

## Deploy and verify

1. Tests pass → `scripts/deploy.sh lms-tools` then `ha`.
2. Expose `script.lms_control` to Assist (manual, in the UI).
3. Voice-test every row of "Playback control" in `tests/scenarios.md` from the phone and flip
   statuses.

## Open decisions for approval

1. ~~Tool vs exposing the Radio~~ — agreed: new `control` tool.
2. ~~What `stop` does~~ — agreed: the object decides (see "Stopping").
3. ~~Volume minimum/step~~ — agreed: `min` = 0, step 10.
4. ~~Orphaned `script.youtube_*` entities~~ — removed by the user in the HA UI, 2026-12-28.
