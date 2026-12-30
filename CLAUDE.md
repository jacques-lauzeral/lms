# CLAUDE.md — home-audio project context

Also read `docs/architecture.md` (architecture, ports, troubleshooting). That file is still in
French and due for translation (see "Known conflicts with these guidelines" below).

## Language

- All project work is in English: code, comments, commit messages, docs, CLAUDE.md, README, and
  our conversation.
- The only French in the project is what the voice assistant actually says to the household, and
  the French phrases it must understand (example utterances, `say` strings, TTS output).

## UX first

- Users speak naturally, as to a person. They don't know programme names, technical terms, or how
  the system is built. Not everyone in the household is an engineer.
- The assistant must cope with vague, approximate, or incomplete requests; ask at most **one**
  short clarifying question; and answer briefly in plain French with no jargon (never: feed, RSS,
  preset, entity, LMS, player ID).
- Every feature is specified as example utterances first (`tests/scenarios.md`), then designed,
  then built. A feature is done when those utterances work by voice.

## Way of working

- Design before code for anything non-trivial: propose, user approves, then implement.
- Offline tests for every tool behaviour; run them before every deploy.
- Ask the user before any action that modifies LMS (podcasts, favourites, settings) or podrelay
  outside an approved plan.
- Commit after each working step, with a clear English message.

## Environment

- **Pi**: Raspberry Pi 5, 4 GB, Debian 12 (Raspberry Pi OS 64-bit), fixed IP **192.168.0.241**,
  user `jacques`, access via `ssh jacques@192.168.0.241` (SSH key). `sudo` asks for a password:
  use `ssh -t` for commands that need sudo.
- **Work PC**: Ubuntu. The repo lives here; deploy with `scripts/deploy.sh`.
- **Pi RAM is limited** (~2 GB free): no heavy processes on the Pi, no browser left open.
- The user writes in French or English; text visible to the user and to the voice assistant is in
  **French** (see "Language" above).

## Components

- **LMS** (Lyrion 9, native package, `lyrionmusicserver.service`, :9000). A single server.
  Players: **Radio** (Squeezebox Radio, kitchen, `00:04:20:26:b9:f1`), Salon, Cinéma, Salle à
  manger. Library: a few dozen albums. The 4 "preprogrammed" stations are the Radio's **presets**
  (`playerpref presets ?`); there are no classic LMS favourites for them.
  Podcast subscriptions: `/var/lib/squeezeboxserver/prefs/plugin/podcast.prefs`.
- **podrelay** (`~/podrelay/relay.py`, `podrelay.service`, :9080): works around Radio France's
  **426 Upgrade Required**. `/feed?url=` rewrites episodes to `/audio?url=`. Listens on `0.0.0.0`
  and advertises `192.168.0.241:9080`, because the Radio reads **MP3 directly** (127.0.0.1 would
  mean the Radio itself); M4A files are transcoded by LMS.
- **lms-tools** (`lms-tools/lms_tools.py`, Python standard library only, :8765): JSON API for the
  Home Assistant scripts, plus OPML menus and YouTube audio for the Radio. Only `/yt/audio`,
  `/yt/menu.opml`, `/yt/show.opml` are reachable from the local network; everything else is
  Pi-only. State lives in `/var/lib/lms-tools/` (systemd DynamicUser).
- **Home Assistant** (Docker, `/opt/homeassistant/`, host network, :8123) + Wyoming containers:
  Speech-to-Phrase, Whisper (`base-int8`, fr), Piper (`fr_FR-pierre-medium`, built by
  `scripts/make-pierre-voice.py`), openWakeWord.
  Integrations: Squeezebox (192.168.0.241), Wyoming ×4, Google Generative AI (free tier, preferred
  assistant), Radio Browser, Google Cast.
  Voice assistant "Google AI" uses our add-on `custom_components/friendly_assist` ("Assistant maison",
  configured in `packages/voice_assistant.yaml`) for conversation, speech recognition and voice (rewrites
  « 16 h 48 » etc. before Piper reads it, `spoken.py`): Gemini
  first, then a second Gemini model, then a plain French sentence.
  AI agent tools = scripts in `homeassistant/packages/lms_tools.yaml`, calling lms-tools via
  `rest_command.lms_tools`. **Every new script must be exposed to Assist** (manually, in the UI).
- **yt-dlp** and **Deno** in `/usr/local/bin` (Deno is required by yt-dlp for YouTube).

## Decisions made (don't undo without discussing)

- LMS is never modified directly via file: lms-tools goes through the JSON-RPC API and, for
  podcasts, through the **Podcasts plugin settings form** (resubmitting all current settings).
  Removing a podcast only checks the "remove" box on the row whose text matches the feed address;
  on any ambiguity, refuse.
- Podcasts added by the assistant go **into LMS** (visible on the Radio). Radio France feeds are
  always registered **via podrelay**. Search order: Apple Podcasts, feed found via Apple, else
  fyyd, else the podcast's radiofrance.fr page.
- **YouTube is a separate space** (not inside the Podcasts app) but with the same ergonomics:
  entries (search/playlist/channel) in `youtube.json`, an LMS favourite "YouTube" → OPML menu on
  the Radio, assistant tools symmetric to the podcast tools, plus immediate playback.
- Default player: **Radio**. Short answers, no HTML, in French.
- No exposing Home Assistant to the Internet; mobile apps have no external URL.

## Known conflicts with these guidelines (not yet resolved)

- **Language**: the whole codebase is currently French — code, docstrings, `README.md`,
  `docs/architecture.md`, `podrelay/README*.md`, and all 20 Home Assistant script IDs/comments in
  `homeassistant/packages/lms_tools.yaml` (e.g. `radio_lister_favoris`, `podcast_ne_plus_suivre`,
  `youtube_lancer_episode`). Needs translation; renaming the exposed script entity IDs is a
  Home-Assistant-visible change (they're exposed to Assist), so treat it as a change to propose
  and get approved first, not a pure text edit.
- **Tool design**: `lms_tools.yaml` currently exposes ~20 narrow CRUD-style tools (one per
  list/play/add/remove action per domain) instead of the recommended handful of intent-level tools
  (`play`, `find`, `whats_on`, `my_library`, `follow`/`unfollow`, `recent`). This mirrors the
  system's internal structure rather than how people talk, and needs a redesign — to be proposed
  before building.
- **Server-side resolution**: `lms_tools.py` does fuzzy matching per domain (`closest(...)`) but
  has no cross-source resolver, no confidence score, and no "up to two alternatives" shape; it
  just returns a match or refuses on ambiguity.
- **Ready-made French sentences**: tool responses are plain JSON/short text, not a `{"say": "..."}`
  field generated by lms-tools; French phrasing currently lives in the Home Assistant script
  templates, not centralized in the service.
- **Confirmation flow**: destructive actions (e.g. `podcast_ne_plus_suivre` / `/podcasts/remove`)
  refuse on ambiguity but have no two-step `confirm=true` pattern.
- **Conversational memory / room awareness**: listening history done (`docs/history-design.md`);
  still no "last item per room" and no per-room default player beyond the global default).
- **`tests/scenarios.md`**: does not exist yet; tests are unit tests over HTTP routes, not
  utterance-driven scenarios.

## Working rules

- Run the tests (`python3 -m unittest discover -s tests -v`) before every deploy; add a test for
  each new behaviour. The tests simulate LMS, YouTube, and the directories.
- Source of truth: the **repo** for lms-tools and `packages/lms_tools.yaml`; the **Pi** for
  podrelay, `compose.yaml`, and the automations (`scripts/pull-from-pi.sh` before editing them).
  `--all` also pulls lms-tools, for comparison only.
- Deploy with `scripts/deploy.sh <component>`; it backs up `podcast.prefs` and `relay.py`.
- Verify on the real system after deploying (curl on `127.0.0.1:8765`, `journalctl -u lms-tools`,
  player state via LMS JSON-RPC, `/var/log/squeezeboxserver/server.log`).
- Never commit `.env`, tokens, or keys.

## Useful commands (on the Pi)

```bash
curl -s http://127.0.0.1:8765/health
curl -s -X POST -H 'Content-Type: application/json' \
  -d '{"id":1,"method":"slim.request","params":["00:04:20:26:b9:f1",["status","-",1,"tags:u"]]}' \
  http://127.0.0.1:9000/jsonrpc.js
sudo tail -n 30 /var/log/squeezeboxserver/server.log
docker compose -f /opt/homeassistant/compose.yaml logs --tail 50 homeassistant
sudo yt-dlp -U
```

## State as of 2026-12-13

- Working: local and AI voice, stations/presets, music, podcasts (list, details, episodes, play,
  search, add to LMS), playback of Radio France MP3 and M4A on the Radio, YouTube space (Radio
  favourite created, menu + 7 tools exposed to Assist, audio playback verified). YouTube audio is
  transcoded to MP3 by `ffmpeg` (`/yt/audio`): the fragmented DASH/AAC stream returned by yt-dlp is
  not decoded by the Squeezebox (symptom: "0 Kbps", no sound).
- Deployed and exposed to Assist, **not yet tested by voice**: removing a followed podcast
  (`podcast_ne_plus_suivre`).
- Pending ideas: Chromecast (Google Cast integration done; Auvio/Arte live not feasible, Arte
  replays possible), LMS Cast Bridge plugin.
