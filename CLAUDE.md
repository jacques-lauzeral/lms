# CLAUDE.md — contexte du projet home-audio

Lire aussi `docs/architecture.md` (architecture, ports, dépannage).

## Environnement

- **Pi** : Raspberry Pi 5, 4 Go, Debian 12 (Raspberry Pi OS 64 bits), IP fixe **192.168.0.241**,
  utilisateur `jacques`, accès `ssh jacques@192.168.0.241` (clé ssh). `sudo` demande un mot de passe :
  utiliser `ssh -t` pour les commandes avec sudo.
- **PC de travail** : Ubuntu. Le dépôt vit ici ; on déploie avec `scripts/deploy.sh`.
- **RAM du Pi limitée** (~2 Go libres) : pas de processus lourds sur le Pi, pas de navigateur laissé ouvert.
- L'utilisateur écrit en français ou en anglais ; textes visibles par lui et par l'assistant vocal en **français**.

## Composants

- **LMS** (Lyrion 9, paquet natif, `lyrionmusicserver.service`, :9000). Un seul serveur.
  Lecteurs : **Radio** (Squeezebox Radio, cuisine, `00:04:20:26:b9:f1`), Salon, Cinéma, Salle à manger.
  Bibliothèque : quelques dizaines d'albums. Les 4 stations « préprogrammées » sont les **presets**
  de la Radio (`playerpref presets ?`), il n'y a pas de favoris LMS classiques.
  Abonnements podcasts : `/var/lib/squeezeboxserver/prefs/plugin/podcast.prefs`.
- **podrelay** (`~/podrelay/relay.py`, `podrelay.service`, :9080) : contourne le **426 Upgrade Required**
  de Radio France. `/feed?url=` réécrit les épisodes en `/audio?url=`. Écoute sur `0.0.0.0` et publie
  `192.168.0.241:9080`, car la Radio lit les **MP3 directement** (127.0.0.1 = la Radio elle-même) ;
  les M4A sont transcodés par LMS.
- **lms-tools** (`lms-tools/lms_tools.py`, bibliothèque standard Python uniquement, :8765) : API JSON
  pour les scripts Home Assistant + menus OPML et audio YouTube pour la Radio. Seuls `/yt/audio`,
  `/yt/menu.opml`, `/yt/show.opml` sont accessibles depuis le réseau local ; le reste est réservé au Pi.
  État dans `/var/lib/lms-tools/` (DynamicUser systemd).
- **Home Assistant** (Docker, `/opt/homeassistant/`, réseau hôte, :8123) + conteneurs Wyoming :
  Speech-to-Phrase, Whisper (`base-int8`, fr), Piper (`fr_FR-siwis-medium`), openWakeWord.
  Intégrations : Squeezebox (192.168.0.241), Wyoming ×4, Google Generative AI (offre gratuite,
  assistant préféré), Radio Browser, Google Cast.
  Outils de l'agent IA = scripts de `homeassistant/packages/lms_tools.yaml`, appelant lms-tools via
  `rest_command.lms_tools`. **Chaque nouveau script doit être exposé à Assist** (à la main, dans l'UI).
- **yt-dlp** et **Deno** dans `/usr/local/bin` (Deno est requis par yt-dlp pour YouTube).

## Décisions prises (ne pas défaire sans en parler)

- LMS n'est jamais modifié directement par fichier : lms-tools passe par l'API JSON-RPC et, pour les
  podcasts, par le **formulaire de réglages du plugin Podcasts** (en renvoyant tous les réglages actuels).
  La suppression d'un podcast ne coche que la case dont la ligne contient l'adresse du flux ; en cas
  d'ambiguïté, refuser.
- Podcasts ajoutés par l'assistant = **dans LMS** (visibles sur la Radio). Flux Radio France toujours
  enregistrés **via podrelay**. Recherche : Apple Podcasts, flux retrouvé via Apple, sinon fyyd, sinon la
  page radiofrance.fr du podcast.
- **YouTube = espace à part** (pas dans l'app Podcasts) mais avec la même ergonomie : entrées
  (recherche/playlist/chaîne) dans `youtube.json`, favori LMS « YouTube » → menu OPML sur la Radio,
  outils assistant symétriques des outils podcast, plus lecture immédiate.
- Lecteur par défaut : **Radio**. Réponses courtes, sans HTML, en français.
- Pas d'exposition de Home Assistant à Internet ; les apps mobiles n'ont pas d'URL externe.

## Règles de travail

- Lancer les tests (`python3 -m unittest discover -s tests -v`) avant tout déploiement ; ajouter un test
  pour chaque comportement nouveau. Les tests simulent LMS, YouTube et les annuaires.
- Référence : le **dépôt** pour lms-tools et `packages/lms_tools.yaml` ; le **Pi** pour podrelay, `compose.yaml`
  et les automatisations (`scripts/pull-from-pi.sh` avant de les modifier). `--all` rapatrie aussi lms-tools,
  pour comparer seulement.
- Déployer avec `scripts/deploy.sh <composant>` ; il sauvegarde `podcast.prefs` et `relay.py`.
- Vérifier sur le vrai système après déploiement (curl sur `127.0.0.1:8765`, journal
  `journalctl -u lms-tools`, état du lecteur via JSON-RPC LMS, `/var/log/squeezeboxserver/server.log`).
- Ne jamais committer `.env`, jetons ou clés.

## Commandes utiles (sur le Pi)

```bash
curl -s http://127.0.0.1:8765/health
curl -s -X POST -H 'Content-Type: application/json' \
  -d '{"id":1,"method":"slim.request","params":["00:04:20:26:b9:f1",["status","-",1,"tags:u"]]}' \
  http://127.0.0.1:9000/jsonrpc.js
sudo tail -n 30 /var/log/squeezeboxserver/server.log
docker compose -f /opt/homeassistant/compose.yaml logs --tail 50 homeassistant
sudo yt-dlp -U
```

## État au 13/12/2026

- Fonctionne : voix locale et IA, stations/presets, musique, podcasts (lister, détails, épisodes, lire,
  rechercher, ajouter dans LMS), lecture des MP3 et M4A Radio France sur la Radio, espace YouTube
  (favori Radio créé, menu + 7 outils exposés à Assist, lecture audio vérifiée). L'audio YouTube est
  transcodé en MP3 par `ffmpeg` (`/yt/audio`) : le flux DASH/AAC fragmenté renvoyé par yt-dlp n'est
  pas décodé par la Squeezebox (symptôme : « 0 Kbps », pas de son).
- Déployé et exposé à Assist, **pas encore testé par la voix** : retrait d'un podcast suivi
  (`podcast_ne_plus_suivre`).
- Idées en attente : Chromecast (intégration Google Cast faite ; Auvio/Arte live non réalisables,
  Arte replays possibles), plugin LMS Cast Bridge.
