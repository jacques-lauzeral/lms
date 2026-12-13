#!/bin/sh
# Déploie un composant sur le Pi et redémarre ce qu'il faut.
# Usage : scripts/deploy.sh lms-tools | ha | compose | podrelay | all
#   lms-tools : service lms-tools (sauvegarde d'abord les abonnements podcasts LMS)
#   ha        : outils Home Assistant (packages/lms_tools.yaml) + redémarrage de HA
#   compose   : compose.yaml (conteneurs HA et voix) + docker compose up -d
#   podrelay  : relay.py + redémarrage de podrelay
set -e
PI=${PI:-jacques@192.168.0.241}
cd "$(dirname "$0")/.."
STAGE=/tmp/home-audio-deploy
ssh "$PI" "rm -rf $STAGE && mkdir -p $STAGE"

deploy_lms_tools() {
  scp lms-tools/lms_tools.py lms-tools/lms-tools.service "$PI:$STAGE/"
  ssh -t "$PI" "set -e
    sudo cp /var/lib/squeezeboxserver/prefs/plugin/podcast.prefs ~/podcast.prefs.\$(date +%Y%m%d-%H%M%S).bak
    sudo install -d /opt/lms-tools
    sudo install -m 755 $STAGE/lms_tools.py /opt/lms-tools/lms_tools.py
    sudo install -m 644 $STAGE/lms-tools.service /etc/systemd/system/lms-tools.service
    sudo systemctl daemon-reload && sudo systemctl enable --now lms-tools && sudo systemctl restart lms-tools
    sleep 2 && curl -s http://127.0.0.1:8765/health; echo"
}

deploy_ha() {
  scp homeassistant/packages/lms_tools.yaml "$PI:$STAGE/"
  ssh -t "$PI" "set -e
    sudo install -d /opt/homeassistant/ha-config/packages
    sudo install -m 644 $STAGE/lms_tools.yaml /opt/homeassistant/ha-config/packages/lms_tools.yaml
    cd /opt/homeassistant && docker compose restart homeassistant"
  echo "Pensez à exposer les nouveaux scripts à Assist (Paramètres > Assistants vocaux > Exposer)."
}

deploy_compose() {
  scp homeassistant/compose.yaml "$PI:$STAGE/"
  ssh -t "$PI" "set -e
    sudo install -m 644 $STAGE/compose.yaml /opt/homeassistant/compose.yaml
    cd /opt/homeassistant && docker compose config --quiet && docker compose up -d"
}

deploy_podrelay() {
  scp podrelay/relay.py "$PI:$STAGE/"
  ssh -t "$PI" "set -e
    cp ~/podrelay/relay.py ~/podrelay/relay.py.\$(date +%Y%m%d-%H%M%S).bak
    cp $STAGE/relay.py ~/podrelay/relay.py
    sudo systemctl restart podrelay && sleep 1 && systemctl is-active podrelay"
}

case "$1" in
  lms-tools) deploy_lms_tools ;;
  ha)        deploy_ha ;;
  compose)   deploy_compose ;;
  podrelay)  deploy_podrelay ;;
  all)       deploy_lms_tools; deploy_ha ;;
  *) echo "Usage : $0 lms-tools | ha | compose | podrelay | all"; exit 1 ;;
esac
