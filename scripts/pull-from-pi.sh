#!/bin/sh
# Rapatrie dans le dépôt les fichiers dont le Pi est la référence (podrelay, compose.yaml, automatisations).
# lms-tools et packages/lms_tools.yaml ont le DÉPÔT pour référence : ils ne sont rapatriés qu'avec --all
# (pour comparer avec ce qui tourne : scripts/pull-from-pi.sh --all puis git diff, puis git checkout).
# Usage : scripts/pull-from-pi.sh [--all]        (PI=jacques@192.168.0.241 par défaut)
set -e
PI=${PI:-jacques@192.168.0.241}
cd "$(dirname "$0")/.."

scp "$PI:podrelay/relay.py" podrelay/relay.py
scp "$PI:podrelay/README-workaround.md" podrelay/README-workaround.md 2>/dev/null || true
scp "$PI:podrelay/podrelay.service" podrelay/ 2>/dev/null || \
  ssh "$PI" 'systemctl cat podrelay | grep -v "^#"' > podrelay/podrelay.service
scp "$PI:/opt/homeassistant/compose.yaml" homeassistant/compose.yaml
ssh "$PI" 'sudo cat /opt/homeassistant/ha-config/automations.yaml' > homeassistant/automations.yaml
if [ "$1" = "--all" ]; then
  scp "$PI:/opt/lms-tools/lms_tools.py" lms-tools/lms_tools.py
  scp "$PI:/etc/systemd/system/lms-tools.service" lms-tools/lms-tools.service
  ssh "$PI" 'sudo cat /opt/homeassistant/ha-config/packages/lms_tools.yaml' > homeassistant/packages/lms_tools.yaml
fi

echo "Fait. Vérifiez avec : git status && git diff"
