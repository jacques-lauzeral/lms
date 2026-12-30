#!/bin/sh
# Déploie un composant sur le Pi et redémarre ce qu'il faut.
# Usage : scripts/deploy.sh lms-tools | ha | compose | podrelay | all
#   lms-tools : service lms-tools (sauvegarde d'abord les abonnements podcasts LMS)
#   ha        : outils Home Assistant (packages/*.yaml, custom_components/friendly_assist) + redémarrage de HA
#   compose   : compose.yaml (conteneurs HA et voix) + docker compose up -d
#   podrelay  : relay.py + redémarrage de podrelay
set -e
PI=${PI:-jacques@192.168.0.241}
cd "$(dirname "$0")/.."
STAGE=/tmp/home-audio-deploy
ssh "$PI" "rm -rf $STAGE && mkdir -p $STAGE"

deploy_lms_tools() {
  scp lms-tools/lms_tools.py lms-tools/timetable.py lms-tools/lms-tools.service "$PI:$STAGE/"
  ssh -t "$PI" "set -e
    sudo cp /var/lib/squeezeboxserver/prefs/plugin/podcast.prefs ~/podcast.prefs.\$(date +%Y%m%d-%H%M%S).bak
    sudo install -d /opt/lms-tools
    sudo install -m 755 $STAGE/lms_tools.py /opt/lms-tools/lms_tools.py
    sudo install -m 644 $STAGE/timetable.py /opt/lms-tools/timetable.py
    sudo install -m 644 $STAGE/lms-tools.service /etc/systemd/system/lms-tools.service
    sudo systemctl daemon-reload && sudo systemctl enable --now lms-tools && sudo systemctl restart lms-tools
    sleep 2 && curl -s http://127.0.0.1:8765/health; echo"
}

deploy_ha() {
  scp homeassistant/packages/*.yaml "$PI:$STAGE/"
  scp -r homeassistant/custom_components/friendly_assist tests/ha/check_friendly_assist.py "$PI:$STAGE/"
  # The add-on is tried on the installed Home Assistant version, then the configuration is checked:
  # no restart if either fails.
  ssh -t "$PI" "set -e
    docker exec homeassistant rm -rf /tmp/fa && docker exec homeassistant mkdir /tmp/fa
    docker cp -q $STAGE/friendly_assist homeassistant:/tmp/fa/
    docker cp -q $STAGE/check_friendly_assist.py homeassistant:/tmp/fa/
    docker exec homeassistant timeout 60 python3 /tmp/fa/check_friendly_assist.py > $STAGE/check.log 2>&1 \\
      || { tail -n 30 $STAGE/check.log; exit 1; }
    tail -n 1 $STAGE/check.log
    sudo install -d /opt/homeassistant/ha-config/packages /opt/homeassistant/ha-config/custom_components/friendly_assist
    sudo install -m 644 $STAGE/*.yaml /opt/homeassistant/ha-config/packages/
    sudo install -m 644 $STAGE/friendly_assist/*.py $STAGE/friendly_assist/*.json /opt/homeassistant/ha-config/custom_components/friendly_assist/
    docker exec homeassistant python3 -m homeassistant --script check_config -c /config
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
