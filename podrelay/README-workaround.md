# Podcast HTTP/1.1 relay — workaround for LMS "426 Upgrade Required"

## Problem
Radio France's CDN (proxycast.radiofrance.fr) stopped accepting HTTP/1.0
requests (~July 2026), returning "426 Upgrade Required". LMS's remote
scanner (Slim::Utils::Scanner::Remote) fetches podcast episode URLs over
HTTP/1.0, so playback failed with a burst of noise / 426 errors.
Confirmed: curl --http1.0 -> 426, curl (1.1) -> 302/200 on the same URL.
Not fixed in LMS 9.1.1 or 9.2.0 dev (scanner path still uses HTTP/1.0).

## Workaround
A small local relay (~/podrelay/relay.py) run as a systemd service
(podrelay.service) listens on 127.0.0.1:9080 and does two things:
  - /feed?url=<FEED>  : fetches the RSS feed over HTTP/1.1 and rewrites
                        every <enclosure> URL to point back at /audio
  - /audio?url=<FILE> : fetches the episode over HTTP/1.1 (follows the 302)
                        and streams it to LMS over localhost, where 426
                        cannot occur. Supports Range requests (seeking).

Each podcast feed in LMS is subscribed via the wrapper:
    http://127.0.0.1:9080/feed?url=<ORIGINAL_FEED_URL>

Original (unwrapped) feed URLs are listed in ~/podrelay/original-feeds.txt

## Related config
- ~/podrelay/relay.py                         : the relay
- /etc/systemd/system/podrelay.service        : autostart
- /etc/squeezeboxserver/custom-convert.conf   : ffmpeg AAC->FLAC @48kHz
    (separate fix for a "metallic sound" AAC-LC 48kHz decode issue;
     uses $FILE$ + faad-free ffmpeg path. Keep this regardless.)

## How to UNDO once LMS fixes the scanner HTTP/1.0 -> 1.1 bug
Track the fix: forums.lyrion.org (search "426 Upgrade Required" /
Scanner::Remote / HTTP.pm keep-alive). When a build ships the fix:
  1. Update LMS to that build.
  2. In LMS Settings > Advanced > Podcasts, replace each wrapped feed URL
     with its original (see original-feeds.txt) — i.e. drop the
     "http://127.0.0.1:9080/feed?url=" prefix.
  3. Verify a Radio France podcast plays with no 426.
  4. Disable the relay:
       sudo systemctl disable --now podrelay.service
  5. (Optional) remove ~/podrelay and /etc/systemd/system/podrelay.service
Leave custom-convert.conf in place — it fixes a different (audio) issue.
