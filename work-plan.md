# Work plan — voice UX redesign

Tracks the work agreed on 2026-12-13 to align the project with the guidelines in `CLAUDE.md`
(English-only, UX-first, intent-level tools). See CLAUDE.md § "Known conflicts with these
guidelines" for the gap analysis this plan addresses.

Status legend: `[ ]` not started · `[~]` in progress · `[x]` done.

## 1. Scenarios — [~] in progress

Write `tests/scenarios.md`: example household utterances (French), grouped by domain, covering
what already works today and the gaps/ideas below. This is the spec phase 2's design answers to.

- [x] Local fixed-phrase utterances (Speech-to-Phrase, no AI)
- [x] Radio / stations / presets utterances
- [x] Music (albums, artists, genres) utterances
- [x] Podcast utterances (list, details, episodes, play, search, add, remove)
- [x] YouTube utterances (entries, episodes, play, search, immediate play, add/remove)
- [x] Cross-cutting utterances the current design can't handle: vague requests ("quelque chose de
      calme"), relative references ("la suivante", "remets ça"), unfollow confirmation, "qu'est-ce
      que je n'ai pas encore écouté"
- [ ] Confirm by actual voice test the two rows marked ❓/⚠️ as "local phrase, to verify" (pause/mute)
- [ ] Review with user, treat as frozen spec for phase 2

## 2. Tool design (intent-level API) — [~] proposal written, awaiting approval

Design doc at `docs/tool-design.md`, proposed before any code: collapse ~20 narrow scripts into
intent-level tools, add server-side cross-source resolution, `say` field, confirmation flow.
**Needs explicit approval before implementation starts.**

- [x] Draft tool list and signatures: `play`, `find`, `my_library`, `follow`/`unfollow`, `recent`
      (dropped `whats_on` — see doc; music browsing folded into `find`)
- [x] Define the resolver contract: best match + up to two alternatives + confidence, across
      presets/library/podcasts/YouTube
- [x] Define the `say` field convention (every tool response carries a ready-made French sentence)
- [x] Define the two-step `confirm=true` pattern for destructive actions
- [x] Walk the scenarios from phase 1 against the design on paper, fix gaps (see "Scenario
      coverage after this design" in the doc)
- [ ] Resolve the 4 open decisions listed at the end of `docs/tool-design.md`
- [ ] User approval

## 3. Conversational memory & room awareness

Scope TBD at phase 2 design time — may fold into phase 2 or land as its own phase after the core
tools exist.

- [ ] Last item played/mentioned per room
- [ ] Listening history ("ce que j'écoutais hier", "pas encore écouté")
      — design approved (`docs/history-design.md`); stage 1 (questions by date, replay) deployed
      and voice-tested 2026-12-30; stage 2 (plays started on the Radio itself, resuming at the saved
      position) deployed and voice-tested 2026-12-30
- [ ] Per-room default player (currently: single global default, the Radio)
- [ ] Per-show podcast feed-quality override: let the household flag "ça ne ressemble pas à un
      épisode de cette émission" (e.g. Radio France cross-promo items spliced into a feed, whose
      `<link>` isn't a subpath of the channel's `<link>`, as observed on "Avec philosophie"),
      turning on a persisted per-show `strict_links` filter going forward. Mirrors the per-show
      `filter` field already used for YouTube entries in `youtube.json`. Needs: the assistant
      knowing which show "that" refers to (conversational context, see above), and a small write
      path in lms-tools to toggle the flag — likely piggybacking on `follow` (update-if-already-
      followed) rather than a new tool.

## 4. Implementation — [~] deployed and exposed, scenario walkthrough still open

Depends on phase 2 approval (given).

- [x] Rewrite `lms-tools/lms_tools.py` routes to match the approved tool design (6 routes:
      `/play`, `/find`, `/my_library`, `/follow`, `/unfollow`, `/recent`; translated to English
      throughout except user-facing `say`/error text)
- [x] Rewrite `homeassistant/packages/lms_tools.yaml` scripts (6 English script IDs, replacing
      the 20 French ones; entity IDs and aliases both prefixed `lms_`/"LMS - " to avoid colliding
      with other packages' generic script names)
- [x] Update `tests/test_lms_tools.py` to match the new routes/behaviour
- [x] Run full test suite before deploy — 33 tests, all passing
- [x] Deploy via `scripts/deploy.sh` (`lms-tools` then `ha`) — done 2026-12-13
- [x] Re-expose the 6 new scripts to Assist — done
- [x] Verify on the real system — `/health` ok, `/find?scope=stations`, `/my_library`, `/recent`
      all correct, old routes (e.g. `/favorites`) correctly gone
- [x] Quick textual smoke test from phone — all 6 tools reachable, no errors
- [ ] Full voice walkthrough against every row in `tests/scenarios.md`, updating its ✅/⚠️/❌
      statuses — the smoke test exercised reachability, not each scenario's exact behaviour yet

## 4b. Playback control tool — [x] deployed and voice-tested

Found by a live phone test on 2026-12-28: "the assistant can't reach the radio" was the model
covering for a missing capability (volume/pause/stop/skip/status), not a connection problem.
Also: Google AI TTS free quota (10/day) made replies hang ~2 min → Google AI pipeline TTS switched to local Piper (fr_FR-siwis-medium, Wyoming 127.0.0.1:10200).
Google STT then failed with 503 (overloaded) → STT briefly switched to local Whisper (Wyoming 127.0.0.1:10300), but its recognition was poor (base-int8),
so STT is back on Google; Whisper stays installed as a manual fallback.

- [x] Scenarios added to `tests/scenarios.md` ("Playback control")
- [x] Design: `docs/control-tool-design.md`
- [x] User approval of the 4 open decisions
- [x] Implement `/control` + `play` safety net + tests (49 tests passing)
- [x] Deploy, expose `script.lms_control`, voice-test (volume min/25, pause, resume, standby, status)
- [x] Voice-test mute/unmute, « plus fort », « passe au suivant » on a station
- [x] Voice-test « passe au suivant » during an album (plus previous, « passe deux morceaux »)

## 5. Translation to English

Mechanical pass, partly folded into phase 4 (anything rewritten there is written in English
directly).

- [ ] `lms-tools/lms_tools.py` comments/docstrings not already rewritten in phase 4
- [ ] `README.md`
- [ ] `docs/architecture.md`
- [ ] `podrelay/README.md`, `podrelay/README-workaround.md`
- [ ] `homeassistant/automations-voix.yaml` (rename/translate if not superseded by phase 4)

## 6. Scenario-driven regression testing

Follow-up once phases 1–4 land.

- [ ] Script that sends the French phrases from `tests/scenarios.md` to Home Assistant's
      conversation API
- [ ] Record which tool(s) got called and what was said back
- [ ] Flag regressions when a tool-description or prompt change is made

## Notes

- Phase order is 1 → 2 → (3 ‖ 4-prep) → 4 → 5 → 6, but 5 can run opportunistically in parallel
  wherever it doesn't touch files phase 4 is about to rewrite anyway (no point translating a
  script ID that's about to be replaced).
- Any action that modifies LMS, podrelay, or exposed Home Assistant config outside this approved
  plan still requires asking first, per CLAUDE.md.

## 6. Voice assistant: robustness, speed, natural speech

Add-on `homeassistant/custom_components/friendly_assist` (config: `packages/voice_assistant.yaml`).

- [x] Plain sentence instead of Gemini's technical errors; backup model for speech and answers
- [x] Tool's sentence spoken at once; backup recognition asked after 2 s; « Un instant. » after 3 s
- [x] Speed, second round (closed by the user 2026-12-30). Measured 2026-12-30 on 5 requests, from end of sentence to answer decided:
      3.4 to 4.8 s, and one at 10.8 s (both recognitions slow). « Un instant » came every time.
      Google 3.1 took 2.3–2.5 s or failed; the 3.5 backup about 1 s once asked, but 7.5 s in the
      slow case. With `speech_patience: 1` (17:06-17:10, 10
      requests): recognition typically 2.0 s instead of 2.6 s, the backup winning 5 times out of 9; both
      overloaded once. Now the worst waits are the AI's answer: 27.3 s once, 7.4 s with an Internet search. To consider: 3.5 first; the device's end-of-speech setting
      on "aggressive" (2.5 to 7.6 s between wake-up and end of sentence)
- [x] An AI that gives no sign of life for 5 s (`agent_patience`) is dropped for the backup, never once
      it has spoken or started a tool; each tool's time is logged. Proven 2026-12-30 17:20: Gemini dropped
      after 5.0 s, the backup answered in 2.0 s
- [x] « Un instant » replaced an answer that had just begun (1 time out of 30, 2026-12-30 17:22): it is
      now cancelled at the answer's first word. Deployed 17:29
- [x] Resuming a podcast answered late (8.6 to 25.6 s in `lms_recent`: it waited for playback, jumped,
      checked). Now answers at once and jumps in the background. Deployed 2026-12-30 17:32; first
      resume: 4.8 s in the tool, 7.4 s in all
- [ ] « La Première » went to a YouTube search: it wasn't among the stations. Added 2026-12-30 as an LMS
      favourite (`http://radios.rtbf.be/laprem1ere-128.mp3`), which `play` treats as a station.
      Voice test: plays, but only on the third try (the AI chose « previous », then « resume »). Name
      explained in the tool descriptions; to deploy and re-test. Known limit: « La Première symphonie de… » would match the station
- [x] Natural reading of times (« 16 h 48 » heard as « 16 heures 48 »), degrees and « n° »
      (`spoken.py`, `voice.py`): in use since 2026-12-30 17:06; a
      temperature given by Gemini confirmed by ear
- [ ] Hear the apology on a simulated Gemini failure (postponed by the user)
