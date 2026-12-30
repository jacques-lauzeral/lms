# home-audio

Audio et assistant vocal sur un Raspberry Pi 5 : Lyrion Music Server (LMS), Home Assistant avec voix
locale et agent IA, podrelay (podcasts Radio France), lms-tools (outils de l'assistant : radios,
musique, podcasts, YouTube).

Architecture détaillée, ports, dépannage : [`docs/architecture.md`](docs/architecture.md).

## Organisation

| Dossier | Contenu | Déployé sur le Pi dans |
|---|---|---|
| `lms-tools/` | service Python + unité systemd | `/opt/lms-tools/`, `/etc/systemd/system/` |
| `podrelay/` | relais HTTP/1.1 pour Radio France | `~/podrelay/` |
| `homeassistant/` | `compose.yaml`, `packages/lms_tools.yaml` (outils Assist) | `/opt/homeassistant/` |
| `scripts/` | `deploy.sh`, `pull-from-pi.sh` | — |
| `tests/` | tests hors ligne de lms-tools | — |
| `docs/` | architecture et exploitation | — |

## Démarrage

```bash
ssh-copy-id jacques@192.168.0.241        # une fois : plus de mot de passe ssh
scripts/pull-from-pi.sh                  # récupère podrelay, compose.yaml et les automatisations du Pi
git diff                                 # vérifier, puis committer
```

## Travailler

```bash
python3 -m unittest discover -s tests -v # tests (aucun accès au Pi nécessaire)
scripts/deploy.sh lms-tools              # ou : ha | compose | podrelay | all
```

Après `deploy.sh ha` : exposer les nouveaux scripts à Assist (Paramètres > Assistants vocaux > Exposer).

## Secrets

Rien de secret dans le dépôt : le jeton Home Assistant reste dans `/opt/homeassistant/.env` sur le Pi
(modèle : `homeassistant/.env.example`). La clé Google AI est stockée par Home Assistant lui-même.

## Sources de données

Horaires et temps d'attente : Source: STIB-MIVB – Open Data – mis à jour chaque jour
([data.belgianmobility.io](https://data.belgianmobility.io), CC BY 4.0).
