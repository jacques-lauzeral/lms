#!/usr/bin/env python3
import urllib.request, urllib.parse, urllib.error, re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BIND, PORT = "0.0.0.0", 9080
PUBLIC = "192.168.0.241:%d" % PORT
UA = "Mozilla/5.0"

def upstream(url, extra=None):
    h = {"User-Agent": UA}
    if extra: h.update(extra)
    return urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=30)

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def _url(self):
        p = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(p.query)
        u = q.get("url", [None])[0]
        return p.path, (urllib.parse.unquote(u) if u else None)
    def do_GET(self):
        path, url = self._url()
        if not url: return self.send_error(400, "missing url")
        if path == "/feed": return self._feed(url)
        if path == "/audio": return self._audio(url)
        self.send_error(404)
    def _feed(self, feed_url):
        try: raw = upstream(feed_url).read()
        except Exception as e: return self.send_error(502, str(e))
        text = raw.decode("utf-8", "replace")
        def repl(m):
            wrapped = "http://%s/audio?url=%s" % (PUBLIC, urllib.parse.quote(m.group(2), safe=""))
            return m.group(1) + wrapped + m.group(3)
        text = re.sub(r'(<enclosure\b[^>]*\burl=")([^"]+)(")', repl, text, flags=re.I)
        body = text.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers(); self.wfile.write(body)
    def _audio(self, audio_url):
        extra = {}
        rng = self.headers.get("Range")
        if rng: extra["Range"] = rng
        try: up = upstream(audio_url, extra)
        except urllib.error.HTTPError as e: return self.send_error(e.code)
        except Exception as e: return self.send_error(502, str(e))
        clen = up.headers.get("Content-Length")
        self.send_response(up.status)
        self.send_header("Content-Type", up.headers.get("Content-Type", "audio/mp4"))
        cr = up.headers.get("Content-Range")
        if cr: self.send_header("Content-Range", cr)
        self.send_header("Accept-Ranges", "bytes")
        if clen: self.send_header("Content-Length", clen)
        else:
            self.send_header("Connection", "close"); self.close_connection = True
        self.end_headers()
        try:
            while True:
                chunk = up.read(65536)
                if not chunk: break
                self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError): pass
        finally: up.close()

if __name__ == "__main__":
    ThreadingHTTPServer((BIND, PORT), Handler).serve_forever()
