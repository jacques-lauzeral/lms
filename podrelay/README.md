# podrelay

Relais HTTP/1.1 qui contourne l'erreur **426 Upgrade Required** de Radio France pour LMS.
Tourne sur le Pi : `~/podrelay/relay.py`, service `podrelay.service`, port 9080.

Les fichiers réels (`relay.py`, `README-workaround.md`) sont récupérés depuis le Pi par :

    scripts/pull-from-pi.sh

Réglages importants (lignes 5-6 de `relay.py`) :

    BIND, PORT = "0.0.0.0", 9080
    PUBLIC = "192.168.0.241:%d" % PORT

Voir `docs/architecture.md`, section podrelay, pour la raison (lecture directe des MP3 par la Radio).
