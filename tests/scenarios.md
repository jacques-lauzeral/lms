# Voice scenarios

Example household utterances (French — what the assistant must actually understand) with the
behaviour expected today and the gaps the redesign (`work-plan.md` phase 2) needs to close. This
file is the spec: a feature is done when its utterances work by voice, and the phase 2 tool
design is walked against every scenario here before implementation starts.

Status legend:
- ✅ works today, cleanly
- ⚠️ works today but awkward/fragile (see note)
- ❌ doesn't work today (gap, to be closed by the redesign)

Each scenario: utterance → expected short French answer → status/note.

## Local fixed phrases (Speech-to-Phrase, no AI)

These bypass lms-tools entirely; listed for completeness since they're part of the voice surface.

| Utterance | Expected answer | Status |
|---|---|---|
| « Relance la radio » / « Remets la radio » | *(plays)* « C'est reparti » | ✅ |
| « Qu'est-ce qui passe sur la radio ? » | « Sur la radio : *titre*, *artiste*. » | ✅ |
| « Mets en pause » / « Coupe le son » | — | ❌ through the AI pipeline (2026-12-28): the Radio's media player isn't exposed to Assist, so no built-in intent applies — see "Playback control" below |

## Stations / presets

| Utterance | Expected answer | Status |
|---|---|---|
| « Quelles radios est-ce qu'on a ? » | Short list of preset/favourite names | ✅ |
| « Mets France Inter » | « Je mets France Inter. » *(plays on Radio)* | ✅ |
| « Mets France Inter dans le salon » | « Je mets France Inter dans le salon. » | ✅ |
| « Mets FIP » (name said slightly off, e.g. « fipe ») | plays the closest match | ✅ — fuzzy match tolerates accents/case/typos |
| « Mets La Première » (also « la première », « La Première RTBF ») | « Je mets La Première. » *(RTBF, live)* | ✅ — voice-tested 2026-12-30, once the station was named in the tool descriptions |
| « Mets une radio » (no name at all) | should ask which one | ❌ — current tool requires a station name; no "ask one clarifying question" fallback |

## Music

| Utterance | Expected answer | Status |
|---|---|---|
| « Quels albums de Beethoven on a ? » | Short album list | ✅ |
| « Quels compositeurs on a ? » | Short list | ✅ |
| « Joue l'album Kind of Blue » | « Je mets Kind of Blue. » | ✅ |
| « Joue Kind of Blue de Miles Davis » (disambiguation by artist) | plays the right one | ✅ |
| « Joue un album de jazz » (genre only, no title) | should pick/suggest one | ❌ — `music/play` requires an album title; no "pick something from this genre" path |
| « Joue quelque chose de calme » (mood, no genre/title) | should pick/suggest something, or ask | ❌ — no mood/tag data at all; needs a product decision, not just a tool fix |

## Podcasts

| Utterance | Expected answer | Status |
|---|---|---|
| « Quels podcasts je suis ? » | Short list | ✅ |
| « Donne-moi les derniers épisodes de la Terre au carré » | Numbered short list | ✅ |
| « Lance le dernier épisode d'Avec philosophie » | « Je mets *titre* d'Avec philosophie. » | ✅ |
| « Il y a un épisode sur Nietzsche dans Avec philosophie ? » | Finds and names the matching episode(s) | ❌ — only plays by exact/approximate title or number, no search over episode titles/descriptions within a show |
| « Est-ce qu'il y a un épisode sur Nietzsche dans un des podcasts que je suis ? » | Searches across all followed shows | ❌ — no cross-show search at all today (this is exactly the `find` intent from the redesign) |
| « Cherche un podcast sur l'histoire de France » | Numbered list of matches | ✅ |
| « Abonne-moi au premier » (right after a search) | « Je t'abonne à *nom*. » | ✅ — relies on server-side "last search" state, which already works, but is a single global slot (not per-room/per-user) |
| « Abonne-moi à ce podcast » (referring to something just *played*, not searched) | should resolve "that one" | ❌ — no "last thing played/mentioned" memory, only "last search results" |
| « Je ne veux plus suivre la Terre au carré » | Should ask confirmation, then act on a yes | ⚠️ — tool description tells the model to confirm first, but it's a soft instruction, not an enforced two-step `confirm=true`; nothing stops a model from skipping the question |
| « Qu'est-ce que je n'ai pas encore écouté ? » | List of unheard episodes across followed shows | ❌ — no listening history (`my_library` / `recent` gap) |
| « Il y a du nouveau sur mes podcasts ? » | List of new episodes since last check | ❌ — same gap |
| « Ça ne ressemble pas à un épisode d'Avec philosophie » (flagging a cross-promo item spliced into the RSS feed, e.g. a `<link>` that isn't a subpath of the channel's) | Assistant offers to filter that show's episode list to true subpaths going forward, and remembers the choice | ❌ — observed on "Avec philosophie"; needs a per-show `strict_links` override (phase 3) plus knowing which show "that" refers to |

## YouTube

| Utterance | Expected answer | Status |
|---|---|---|
| « Qu'est-ce qu'on a sur YouTube ? » | Short list of entries | ✅ |
| « Donne les épisodes d'Énigmes et aventures » | Numbered short list | ✅ |
| « Lance le dernier épisode d'Énigmes et aventures » | « Je mets *titre*. » | ✅ |
| « Lance l'épisode Flic-Flac » | plays that episode | ✅ |
| « Cherche sur YouTube une vidéo sur les trous noirs » | Numbered list of matches | ✅ |
| « Joue tout de suite la vidéo sur les trous noirs » | plays the first match immediately, without saving it | ✅ |
| « Ajoute la chaîne de [X] à mes émissions YouTube » | « C'est ajouté. » | ✅ |
| « Enlève Énigmes et aventures de mes émissions » | Should ask confirmation, then act | ⚠️ — same soft-confirmation gap as podcasts |

## Playback control (volume, pause, stop, what's playing)

Found by a live test on 2026-12-28 (phone, Google AI pipeline): no tool covers any of these, so
the model improvises — it re-played France Culture, called `recent`, then apologised as if it
couldn't reach the Radio; "stop" sent to `play` started a YouTube search and played a song called
"Stop". Design: `docs/control-tool-design.md`.

| Utterance | Expected answer | Status |
|---|---|---|
| « Baisse le son » / « Moins fort » / « C'est trop fort » | « J'ai baissé le son. » *(one step down)* | ✅ — « moins fort » voice-tested 2026-12-28 |
| « Baisse le volume de la radio au minimum » | « Le son est au minimum. » *(volume 0)* | ✅ — voice-tested 2026-12-28 |
| « Monte le son » / « Plus fort » | « J'ai monté le son. » | ✅ — « plus fort » voice-tested 2026-12-28 |
| « Mets le son à moitié » / « Mets le volume à 30 » | « Le son est à 30. » | ✅ — voice-tested 2026-12-28 (« monte le volume à 25 % ») |
| « Coupe le son » / « Remets le son » | « C'est coupé. » / « Le son est revenu. » | ✅ — voice-tested 2026-12-28 |
| « Mets en pause » / « Reprends » | « En pause. » / « C'est reparti. » | ✅ — « reprends » voice-tested 2026-12-28 |
| « Arrête la radio » / « Stop » | « J'arrête. » *(stops, Radio goes to standby)* | ✅ — « arrête la radio » → standby, « arrête le programme en cours » → pause; voice-tested 2026-12-28 |
| « Passe au suivant » (during an album) | « Morceau suivant : *titre*. » | ✅ — voice-tested 2026-12-28, incl. previous and « passe deux morceaux » (two parallel next calls, titles correct) |
| « Passe au suivant » (during a live station) | « C'est une radio en direct, il n'y a pas de suivant. » | ✅ — voice-tested 2026-12-28 |
| « Qu'est-ce qui passe ? » / « C'est quoi cette musique ? » | « Sur la radio : France Culture, *titre de l'émission*. » | ✅ — voice-tested 2026-12-28 |
| « Baisse le son » while nothing is playing / Radio in standby | « La radio est éteinte. » *(volume still changed, Radio not woken)* | ❌ |

## Cross-cutting (context, memory, rooms)

| Utterance | Expected answer | Status |
|---|---|---|
| « Remets ça » (repeat the last thing played in this room) | replays it | ❌ — no per-room "last played" memory |
| « La suivante » (next episode/track after what's playing) | plays the next one | ❌ — no notion of "next" relative to current context |
| « Mets France Inter ici » from a future kitchen satellite with no explicit room named | plays on that room's player | ❌ — no room-to-player mapping yet; today there's one global default player (the Radio) and an explicit `lecteur` field |

## Listening history

Design: `docs/history-design.md`. Implemented and deployed; ❌ rows below only lack a voice test.

| Utterance | Expected answer | Status |
|---|---|---|
| « Avant-hier, j'ai écouté quoi comme podcasts ? » | « Deux : *titre A*, de *l'émission X*, le matin, et *titre B*, de *l'émission Y*, le soir. Tu veux en reprendre un ? » | ✅ — voice-tested 2026-12-30 |
| then « Ah oui, celui du matin » | « Je mets *titre A*. » *(plays that exact episode)* | ✅ — voice-tested 2026-12-30 (one result, « reprends celui-là ») |
| then « Ah oui, reprends celui-là » (several results) | « Celui du matin ou celui du soir ? » | ❌ |
| « Reprends le podcast que j'écoutais hier matin » (other things played since) | « Je mets *titre*. » | ✅ — voice-tested 2026-12-30 with « avant-hier », in a single call (`resume=true`) |
| « Qu'est-ce que j'écoutais hier soir ? » | Names the item, and where if not on the Radio | ❌ |
| « Reprends le podcast d'hier matin » (stopped halfway, other things played since) | « Je reprends *titre* là où tu en étais. » | ✅ — voice-tested 2026-12-30 with « tout à l'heure » (M4A episode, resumed after France Culture); not yet with an older day |
| « J'ai écouté quoi mardi ? » (nothing recorded) | « Je n'ai rien noté pour mardi. » | ❌ |
| Same questions, for something started with the Radio's own buttons or menus | Same answers | ✅ — 2026-12-30: podcast started from the Radio's menu, resumed by voice |

## Public transport

Design: `docs/transport-design.md` (deployed, private settings still missing on the Pi; ❌ until voice-tested). The repo is public: Flagey and tram 81
stand in for the household's real stop and lines. Times are examples.

| Utterance | Expected answer | Status |
|---|---|---|
| « C'est quand le prochain 81 ? » | « Le 81 passe dans 3 minutes vers Montgomery, et dans 5 minutes vers Barrière. » *(live, both directions)* | ❌ |
| « Le prochain bus ? » (no line) | The household's bus lines only, soonest first | ❌ |
| « Je vais à Montgomery, c'est quand le prochain ? » | That direction only, next two departures | ❌ |
| « Quel est le premier tram 81 après 16 h ? » | « Après 16 h, le premier 81 est à 16 h 03 vers Montgomery, et à 16 h 04 vers Barrière. » | ❌ |
| « Pour être à Barrière à 16 h 10, quel 81 je dois prendre ? » | « Prends celui de 15 h 57, tu arrives vers 16 h 08. » | ❌ |
| « Faut que je sois à Barrière pour quatre heures dix, je prends quel 81 ? » (same request, said differently) | Same answer | ❌ |
| « Un 81 dans une petite demi-heure ? » | Departures from 30 minutes on | ❌ |
| « Demain vers cinq heures et demie, il y a un 81 ? » | « Demain après 17 h 30, … » *(the day and time are repeated)* | ❌ |
| « Samedi matin, le premier 81 ? » | « Samedi, le premier 81 est à … » | ❌ |
| « Le prochain 81 ? » late at night, none left | « Il n'y a plus de 81 ce soir. Le premier demain est à … » | ❌ |
| « Quel 81 pour aller à [stop the line doesn't serve] ? » | « Le 81 ne va pas à … directement. » | ❌ |
| Live times unavailable | « D'après l'horaire prévu, … » | ❌ |

## When the AI service is unavailable

| Situation | Expected answer | Status |
|---|---|---|
| Any request while Gemini answers 503, quota exceeded or no Internet | « Désolé, je n'arrive pas à répondre pour le moment. Réessaie dans quelques minutes. » — never the technical error | ❌ — `friendly_assist` add-on, tested outside the voice pipeline |
| Main Gemini model overloaded, backup model available | the normal answer, from the backup | ❌ — backup (Gemini 3.5 Flash-Lite) created and working on its own, 2026-12-30; automatic switch not yet seen with a real overload |
| Gemini fails after it has started something | what was done (« Je mets France Inter. »); never done a second time | ❌ — tested with fake AIs only |
| Google speech recognition overloaded, backup available | understood by the backup, without repeating | ✅ — 2026-12-30 16:31, real 503: understood by the backup (Gemini 3.5 Flash-Lite) about 1 s after Google gave up |
| No answer 3 seconds after the end of the sentence (voice device) | « Un instant. », then the answer | ✅ — voice-tested 2026-12-30 |
| No speech recognition understands | « Désolé, je n'ai pas compris. Réessaie dans un instant. » | ❌ — tested with fake engines only |

## Notes for phase 2 design

- Everything marked ✅ today is implemented as one of the ~20 narrow scripts in
  `homeassistant/packages/lms_tools.yaml`; the redesign must keep all of it working under the new
  intent-level tools — this file is the regression check for that.
- The ❌ rows are exactly the gaps CLAUDE.md's "Known conflicts" section calls out: cross-source
  `find`, `say`-driven disambiguation with one clarifying question, hard two-step confirmation,
  conversational memory, and room awareness. "Mood"-based requests (« quelque chose de calme »)
  are a separate product question — there's no mood/tag metadata anywhere — and should be
  explicitly scoped in or out during phase 2 rather than assumed.
- The two ❓/⚠️ local-phrase rows should be confirmed by an actual voice test before phase 2 design,
  so the design doesn't accidentally duplicate something Home Assistant already handles natively.
