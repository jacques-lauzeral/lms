# Raspberry Pi — audio et assistant vocal

Pi 5 (4 Go, Debian 12), IP **192.168.0.241** (à réserver dans la box).
Utilisateur : `jacques`. Mise en place le 13/12/2026.

## Vue d'ensemble

```
Téléphone (app Home Assistant, Assist)
        │
        ▼
Home Assistant (Docker, :8123) ── Speech-to-Phrase / Whisper / Piper / openWakeWord (Docker)
        │  agent IA : Google Gemini (offre gratuite) + 12 scripts « outils »
        ▼
lms-tools (systemd, :8765) ──► LMS (natif, :9000) ──► lecteurs Squeezebox
        │                              │
        ├── flux Radio France ──► podrelay (systemd, 0.0.0.0:9080) ──► Radio France
        └── YouTube (yt-dlp + Deno) : menus OPML et audio relayé pour la Radio
```

| Composant | Type | Port | Emplacement |
|---|---|---|---|
| Lyrion Music Server | paquet Debian, `lyrionmusicserver.service` | 9000, 9090, 3483 | `/var/lib/squeezeboxserver/` |
| podrelay | `podrelay.service` | 9080 (réseau local) | `~/podrelay/relay.py` |
| lms-tools | `lms-tools.service` | 8765 (Pi ; réseau local pour `/yt/audio` et les menus OPML) | `/opt/lms-tools/lms_tools.py` |
| yt-dlp, Deno | binaires | — | `/usr/local/bin/yt-dlp`, `/usr/local/bin/deno` |
| Home Assistant | Docker (`homeassistant`) | 8123 | `/opt/homeassistant/` |
| Speech-to-Phrase | Docker | 10301 (Pi seulement) | idem |
| Whisper | Docker | 10300 (Pi seulement) | idem |
| Piper | Docker | 10200 (Pi seulement) | idem |
| openWakeWord | Docker | 10400 (Pi seulement) | idem |

Lecteurs LMS : **Radio** (Squeezebox Radio, cuisine, `00:04:20:26:b9:f1`), Salon, Cinéma, Salle à manger.

## LMS

- Bibliothèque (quelques dizaines d'albums) et abonnements podcasts : sur ce serveur uniquement.
- Les 4 stations préprogrammées sont les **presets** de la Squeezebox Radio (pas des favoris LMS).
- Abonnements podcasts : `/var/lib/squeezeboxserver/prefs/plugin/podcast.prefs`.
- Les podcasts Radio France sont enregistrés **via podrelay** :
  `http://127.0.0.1:9080/feed?url=<flux Radio France>`.

## podrelay

Contourne l'erreur **426 Upgrade Required** de Radio France (LMS parle HTTP/1.0).
Voir `~/podrelay/README-workaround.md`.

- `/feed?url=…` : relit le flux et réécrit chaque épisode en `/audio?url=…`.
- `/audio?url=…` : relaie le fichier audio.

**Réglages (lignes 5-6 de `relay.py`) :**
```python
BIND, PORT = "0.0.0.0", 9080          # écoute aussi sur le réseau local
PUBLIC = "192.168.0.241:%d" % PORT    # adresse mise dans les épisodes réécrits
```
Pourquoi : la Squeezebox Radio lit les **MP3** elle-même et va chercher le flux directement.
`127.0.0.1` désignerait alors la Radio, d'où « connection reset ». Les **M4A** sont transcodés
par LMS (faad → flac), donc récupérés par le Pi.

**Si l'IP du Pi change** : modifier la ligne 6, puis `sudo systemctl restart podrelay`.
Ancienne version : `~/podrelay/relay.py.bak`.

Les entrées « Récemment joués » enregistrées avant podrelay pointent encore directement vers
Radio France (erreur 426). Passer par Podcasts → podcast → épisode, ou vider ces entrées.

## lms-tools

Petit service Python (bibliothèque standard uniquement) qui traduit les demandes de l'assistant
en commandes LMS. Sources : `~/lms-tools/`. Installé dans `/opt/lms-tools/`.

| Route | Rôle |
|---|---|
| `/favorites`, `/favorites/play?name=&player=` | stations (presets + favoris LMS) ; nom ou n° de preset |
| `/music/albums?artist=&composer=&genre=&q=` | albums |
| `/music/artists?role=composer`, `/music/genres` | artistes, compositeurs, genres |
| `/music/play?album=&artist=&player=` | lancer un album |
| `/podcasts`, `/podcasts/info?podcast=` | podcasts suivis, détails |
| `/podcasts/episodes?podcast=&limit=` | derniers épisodes |
| `/podcasts/play?podcast=&episode=&player=` | lancer un épisode (1 = le plus récent) |
| `/podcasts/search?q=` | recherche Internet (Apple Podcasts) |
| `/podcasts/add?n=` | ajouter un résultat de recherche (ou une adresse de flux) **dans LMS** |
| `/podcasts/remove?podcast=` | retirer un podcast de LMS |
| `/yt/shows`, `/yt/episodes`, `/yt/play` | entrées YouTube, épisodes, lecture |
| `/yt/search`, `/yt/playnow` | recherche YouTube, lecture immédiate |
| `/yt/add`, `/yt/remove`, `/yt/menu` | gérer les entrées, créer le favori « YouTube » |

- Lecteur par défaut : **Radio** (`DEFAULT_PLAYER` dans `lms-tools.service`).
- Adresse du flux d'un podcast : Apple, sinon annuaire **fyyd**, sinon page **radiofrance.fr**.
- Les flux Radio France sont lus et ajoutés à LMS **via podrelay** automatiquement.
- L'ajout passe par le formulaire de la page de réglages Podcasts de LMS (les autres réglages
  sont renvoyés tels quels).

Test rapide :
```bash
curl -s http://127.0.0.1:8765/health; echo
curl -s http://127.0.0.1:8765/favorites; echo
journalctl -u lms-tools -n 30 --no-pager
```

**Mettre à jour** : `scripts/deploy.sh lms-tools` (depuis le dépôt, sur le PC).

### Espace YouTube

- Entrées (émissions) dans `/var/lib/lms-tools/youtube.json` : recherche YouTube, playlist ou chaîne.
  Pour une recherche, seuls les titres contenant le nom de l'entrée sont gardés.
- Sur la Radio : **Favoris → YouTube** (favori LMS de type lien vers `http://127.0.0.1:8765/yt/menu.opml`,
  créé par `curl http://127.0.0.1:8765/yt/menu`) → entrées → épisodes.
- L'audio passe par `http://192.168.0.241:8765/yt/audio?id=…` : l'adresse YouTube réelle est
  obtenue par yt-dlp au moment de la lecture (elle expire après quelques heures).
- **Entretien** : `sudo yt-dlp -U` quand YouTube casse la lecture ; Deno se met à jour par `sudo deno upgrade`.

## Home Assistant

- Dossier : `/opt/homeassistant/` (`compose.yaml`, `.env` avec le jeton de Speech-to-Phrase,
  `ha-config/` = configuration).
- Outils de l'assistant : `ha-config/packages/lms_tools.yaml` (1 `rest_command` + 20 scripts),
  chargé par `homeassistant: packages: !include_dir_named packages` dans `configuration.yaml`.
- Intégrations : Squeezebox (`192.168.0.241`), Wyoming ×4, Google Generative AI, Radio Browser.
- Assistants vocaux :
  - **local** : Speech-to-Phrase + Piper, phrases fixes, réponse immédiate ;
  - **IA** : Whisper + Gemini + Piper, « préférer le traitement local » activé.
- Les **scripts doivent être exposés** à Assist (Paramètres → Assistants vocaux → Exposer).
- Automatisations vocales : « relance la radio », « qu'est-ce qui passe sur la radio ».

**Après modification de `lms_tools.yaml`** : `scripts/deploy.sh ha`, puis exposer tout nouveau script.

**Après ajout ou renommage d'appareils/zones** : `docker compose restart speech-to-phrase`.

**Mise à jour de Home Assistant** :
```bash
cd /opt/homeassistant && docker compose pull && docker compose up -d
```

## Sauvegardes et retour arrière

- Abonnements podcasts : `~/podcast.prefs.*.bak` (copie faite à chaque `deploy.sh lms-tools`).
- podrelay : `~/podrelay/relay.py.bak`.
- Home Assistant : tout est dans `/opt/homeassistant/` (ou Paramètres → Système → Sauvegardes).
- Retirer lms-tools : `sudo systemctl disable --now lms-tools && sudo rm -r /opt/lms-tools /etc/systemd/system/lms-tools.service`.
- Retirer Home Assistant : `cd /opt/homeassistant && docker compose down`, puis supprimer le dossier.
  LMS n'est pas concerné.

## Dépannage

| Symptôme | Cause / remède |
|---|---|
| 426 Upgrade Required | épisode lu sans podrelay (souvent « Récemment joués ») |
| « connection reset » sur un MP3 | `PUBLIC` de podrelay ≠ IP du Pi ; redémarrer LMS si le flux est en cache |
| « je ne connais pas cet appareil » | entité non exposée ou nom différent ; redémarrer Speech-to-Phrase |
| l'IA dit ne pas avoir d'outil | script non exposé à Assist, ou instructions de l'agent à compléter |
| lecteur barré dans Médias | lecteur déconnecté de LMS |
| `permission denied ... docker.sock` | nouvelle session nécessaire (groupe `docker`) |
