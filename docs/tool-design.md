# Tool design — intent-level API (phase 2 proposal)

Status: **proposal, not yet approved**. Nothing here is implemented. Once approved, phase 4
(`work-plan.md`) rewrites `lms_tools.py` and `lms_tools.yaml` against this contract.

Goal: replace the ~20 narrow scripts in `homeassistant/packages/lms_tools.yaml` with a handful of
intent-level tools that match how people talk, not how the code is organized, per CLAUDE.md's UX
guidelines. Every row in `tests/scenarios.md` is the acceptance test for this design.

## The tool set

| Tool | Replaces | Covers |
|---|---|---|
| `play` | `favorites/play`, `music/play`, `podcasts/play`, `yt/play`, `yt/playnow` | Anything playable: station, album, podcast episode, YouTube episode, raw YouTube search/link |
| `find` | `favorites`, `music/albums`, `music/artists`, `music/genres`, `podcasts/search`, `yt/search` + **new** cross-show episode search | Discovery: "what do we have", "search for...", "is there an episode about..." |
| `my_library` | `podcasts`, `yt/shows` + **new** new/unheard tracking | Subscriptions and their freshness: what I follow, what's new, what I haven't heard |
| `follow` | `podcasts/add`, `yt/add` | Subscribe to a podcast or YouTube entry |
| `unfollow` | `podcasts/remove`, `yt/remove` | Unsubscribe, with a hard two-step confirmation |
| `recent` | — (new) | What was played, where, when |

Six tools, down from twenty. `whats_on` (station schedules, from the original Claude.ai
recommendation) is **dropped from this round** — see "Explicitly out of scope" below.

Every tool's HTTP response gains a `say` field: a ready-made short French sentence. The Home
Assistant script just does `set_conversation_response: "{{ r.content.say }}"` — phrasing moves
out of the YAML templates and into one place, lms-tools, which is also where the French-only
boundary CLAUDE.md draws actually lives.

## Shared resolver contract

All tools that take a free-text target (`what`, `query`) go through one resolver instead of each
building its own ad-hoc fallback chain. It reuses the existing `norm()`/`find()`/`difflib`
matching, just run across sources instead of one list at a time:

```
resolve(query, sources) -> {
    "match":        best hit, or None,
    "alternatives": up to 2 other plausible hits (different source or close score),
    "confidence":   "exact" | "fuzzy" | "none",
    "source":       which source the match came from (station/album/podcast/youtube),
}
```

`sources` is an ordered list of callables, each returning candidates tagged with their source.
Exact name match anywhere wins outright. Otherwise, score every source's fuzzy match and compare:
a single clear winner (meaningfully closer than the next) is picked automatically; a near-tie
across sources or a weak match surfaces `alternatives` and drops `confidence` to `"fuzzy"` or
`"none"`.

The **caller** (the tool, e.g. `play`) decides what to do with the resolver's answer:
- `confidence: "exact"` → act immediately.
- `confidence: "fuzzy"` with a clear winner → act, and say which one was picked (so a wrong guess
  is easy to correct: "Je mets *X*. " not a silent assumption).
- `confidence: "fuzzy"` with close alternatives, or `"none"` → return a question instead of
  acting: `{"say": "Tu veux dire X ou Y ?", "ask": true}`. This is the "ask at most one short
  clarifying question" rule from CLAUDE.md, enforced structurally instead of relying on the model
  to remember it.

This replaces the current pattern where each route (`r_favorites_play`, `r_music_play`,
`r_podcast_play`, `r_yt_play`, `r_yt_playnow`) independently raises `UserError` on "not found" with
no alternatives and no cross-source fallback.

## Tool-by-tool

### `play(what, player=None, episode=None)`

Resolves `what` against, in order: stations (presets + LMS favourites), music library (album/
artist/genre match via `albums()`/`lookup()`), followed podcasts (by show name; `episode` picks
which one, default most recent — same semantics as today), followed YouTube entries (same), and —
only if nothing else matches and `what` looks like a search term or a YouTube URL — falls back to
"play now" semantics (today's `yt/playnow`: search YouTube, play the first hit, don't save it).

Response: `{"say": "Je mets Kind of Blue.", "playing": "Kind of Blue", "player": "Radio", "source": "music"}`.

Closes: all ✅ rows under Stations/Music/Podcasts/YouTube "play X" scenarios, unchanged behaviour.
Does **not** close the "mood" or "genre with no title" rows — see "Explicitly out of scope".

### `find(query, scope="auto")`

`scope` ∈ `auto | stations | music | followed | internet`, default `auto` tries them in that order
and returns whichever has hits (stations and music are local/instant; followed and internet cost
network calls, so they're only tried if the cheap ones are empty or the caller asks for them
explicitly).

- `stations`: today's `/favorites` list, optionally filtered by `query`.
- `music`: today's `/music/albums` + `/music/artists` + `/music/genres`, unified under one text
  query instead of four separate `artist=`/`composer=`/`genre=`/`q=` fields.
- `followed`: **new** — searches episode titles/descriptions across all followed podcasts (recent
  episodes, bounded — e.g. last 30 per show, not the full archive) and YouTube entries' episode
  titles. This is what closes the "is there an episode about Nietzsche in a podcast I follow"
  scenarios.
- `internet`: today's `/podcasts/search` (Apple/fyyd) + `/yt/search`, merged into one numbered
  result list instead of two separate ones.

Results are stored server-side as the new shared "last search" context (replacing the separate
`_last_search` / `_yt_last` globals with one, tagged by source) so `follow`/`play` can reference
"the first one" regardless of which scope produced it.

Response: `{"say": "J'ai trouvé 3 résultats : ...", "results": [...], "nombre": 3}`.

Closes: podcast/YouTube search rows (✅ already, now unified), and the two cross-show-search ❌
rows from `tests/scenarios.md`.

### `my_library(what="followed", kind="all")`

`what` ∈ `followed | new | unheard`, `kind` ∈ `all | podcast | youtube`.

- `followed`: today's `/podcasts` + `/yt/shows`, merged.
- `new` / `unheard`: **new**, needs a small state addition — see "Needs a spike" below.

Closes: "qu'est-ce que je n'ai pas encore écouté", "il y a du nouveau sur mes podcasts".

### `follow(what, kind="auto")` / `unfollow(what, kind="auto", confirm=false)`

`kind` picks podcast vs. YouTube when it matters; `auto` resolves it: a YouTube URL/channel/
playlist link, or a target that was just surfaced by a `find(scope="internet")` YouTube result,
means YouTube; otherwise it's treated as a podcast (matches today's default — podcasts are the
"main" subscription type, YouTube is the separate space per CLAUDE.md's existing decision).

`unfollow` enforces the two-step confirmation structurally instead of relying on the tool
description telling the model to ask first:

```
unfollow("la Terre au carré")
  -> resolves target, does NOT remove it
  -> {"say": "Tu veux vraiment ne plus suivre La Terre au carré ?",
      "ask": true, "pending_unfollow": "La Terre au carré"}

unfollow("la Terre au carré", confirm=true)
  -> re-resolves the same name (idempotent, no token to lose) and removes it
  -> {"say": "C'est fait, je ne suis plus La Terre au carré."}
```

No confirmation token is threaded through the model; it just calls the tool again with the same
name and `confirm=true` after the user says yes. Simpler to get right for a small model than
carrying session state.

Closes: both ⚠️ confirmation rows in `tests/scenarios.md`, turning a soft (model-remembered)
confirmation into a hard one.

### `recent(player=None, limit=10)`

**Needs a spike before this is finalized** — LMS may already track "recently played" natively
(the architecture notes mention a "Récemment joués" menu already existing for Radio France
episodes pre-podrelay, which implies LMS has *some* built-in recent-history browsing). If so,
`recent` should read and reformat that instead of lms-tools inventing its own history log. If LMS's
native history doesn't cover podcast/YouTube playback cleanly (likely, since those are played via
raw stream URLs), the fallback is a small JSON log lms-tools appends to on every successful `play`
call (what, where, when), capped at some N entries. This is the one tool in this design I can't
fully spec without that spike — flagging it rather than guessing at an LMS JSON-RPC command I'm
not sure exists.

Closes: "qu'est-ce que j'écoutais hier soir" scenario.

## Needs a spike (before/alongside phase 4, not blocking approval of the rest)

- **LMS native recently-played**: does a JSON-RPC query already expose play history usable for
  `recent`, including non-LMS-native streams (podcast episodes via podrelay, YouTube audio)? If
  yes, reuse it. If not, build the minimal log described above.
- **"New"/"unheard" tracking for `my_library`**: lightest viable version — store, per followed
  show, the last episode id/date seen at last check (for "new") and a set of played episode ids
  (for "unheard", populated automatically whenever `play` successfully starts an episode). No
  separate UI for this; it's maintained implicitly by normal use.

## Explicitly out of scope for this round

- **`whats_on` (station schedules)**: dropped from the original 6-tool recommendation. Nothing in
  `tests/scenarios.md` asks for "what's playing on France Inter at 6pm tomorrow", and there's no
  schedule data source anywhere in the current system — building it now would be speculative.
  "What's playing right now" is already handled locally (Speech-to-Phrase reading
  `media_player.radio` state), outside lms-tools entirely. Revisit if a real need shows up.
- **Mood-based requests** ("joue quelque chose de calme"): no mood/tag metadata exists anywhere in
  the library or podcast/YouTube data. This is a product scope question, not a tool-design gap —
  needs your call on whether it's worth tagging content for, deferred until decided.
- **Conversational memory / room awareness** (phase 3 in `work-plan.md`): "remets ça", "la
  suivante", per-room default player. This design's shared "last search" context is a prerequisite
  building block, but per-room "last played" memory and room-to-player mapping are their own
  phase.

## Scenario coverage after this design

Every ✅ row in `tests/scenarios.md` keeps working under the new tools (regression check for phase
4). Of the ❌/⚠️ rows:
- Closed by this design: cross-show episode search, both soft→hard confirmations, "what's new" /
  "haven't heard", "what did I listen to yesterday" (pending the `recent` spike).
- Still open after this design (phase 3 or explicit non-goal): "remets ça", "la suivante", room
  awareness without an explicit room name, mood-based requests, "mets une radio" with no name at
  all (this one actually *is* in scope — it's exactly the "ask one clarifying question" path the
  resolver now supports; `tests/scenarios.md` should flip this row to ✅ once implemented).

## Open decisions for approval

1. Drop `whats_on` from v1 (above) — agree?
2. Fold music catalog browsing (albums/artists/genres) into `find(scope="music")` instead of
   keeping it separate — agree, or do you want music browsing kept as its own tool?
3. `follow`/`unfollow` default-domain heuristic (YouTube link/context → YouTube, else podcast) —
   agree, or should the household just always say "sur YouTube" explicitly and skip the heuristic?
4. OK to spike the LMS-native-history question as part of phase 4 implementation rather than
   blocking this design doc on it?
