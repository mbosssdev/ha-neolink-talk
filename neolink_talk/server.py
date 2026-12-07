#!/usr/bin/env python3
"""Neolink Talk: kleiner Webserver, der Audio ueber `neolink talk` an eine Reolink-Kamera schickt.

Endpunkte (JSON):
  GET  /          -> Status und Kameras aus der Neolink-Konfiguration
  POST /say       -> {"message": "...", "engine": "tts.xyz", "volume": 1.0, "camera": "Name"}
  POST /play      -> {"url": "http://... oder /local/datei.mp3", "volume": 1.0, "camera": "Name"}

Auftraege laufen nacheinander in einer Warteschlange, damit die Kamera nie zwei Mal gleichzeitig spricht.
"""
import json
import os
import queue
import shutil
import subprocess
import threading
import tomllib
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

OPTIONS_FILE = "/data/options.json"
SUPERVISOR_CORE = "http://supervisor/core"
TOKEN = os.environ.get("SUPERVISOR_TOKEN", "")
TALK_TIMEOUT = 180  # Sekunden, falls die Kamera haengt

with open(OPTIONS_FILE, encoding="utf-8") as f:
    OPTS = json.load(f)

NEOLINK = shutil.which("neolink") or "/usr/local/bin/neolink"
jobs: "queue.Queue[dict]" = queue.Queue(maxsize=10)
last_result = {"status": "idle"}


def log(msg: str) -> None:
    print(f"[neolink_talk] {msg}", flush=True)


def cameras() -> list:
    try:
        with open(OPTS["neolink_config"], "rb") as fh:
            cfg = tomllib.load(fh)
        return [c.get("name") for c in cfg.get("cameras", []) if c.get("name")]
    except Exception as err:  # noqa: BLE001
        log(f"Konnte Neolink-Konfiguration nicht lesen: {err}")
        return []


def ha_request(path: str, data: dict | None = None) -> bytes:
    req = urllib.request.Request(
        SUPERVISOR_CORE + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"},
        method="POST" if data is not None else "GET",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def fetch_audio(job: dict) -> bytes:
    if job.get("file"):  # nur intern von der Durchsage-Seite gesetzt
        with open(job["file"], "rb") as fh:
            return fh.read()
    if job.get("message"):
        engine = job.get("engine") or OPTS["tts_engine"]
        answer = json.loads(ha_request("/api/tts_get_url", {"engine_id": engine, "message": job["message"]}))
        return ha_request(answer["path"])
    url = job["url"]
    # /local/... und /media/local/... direkt aus den Ordnern lesen: der Supervisor-Proxy laesst nur /api/... durch
    for prefix, folder in (("/local/", "/homeassistant/www"), ("/media/local/", "/media")):
        if url.startswith(prefix):
            path = os.path.realpath(os.path.join(folder, urllib.parse.unquote(url[len(prefix):])))
            if not path.startswith(folder + os.sep):
                raise RuntimeError(f"Ungueltiger Pfad: {url}")
            with open(path, "rb") as fh:
                return fh.read()
    if url.startswith("/"):
        return ha_request(url)
    with urllib.request.urlopen(url, timeout=30) as resp:
        return resp.read()


def talk(job: dict) -> None:
    global last_result
    camera = job.get("camera") or OPTS["camera"] or (cameras() or [None])[0]
    if not camera:
        raise RuntimeError("Keine Kamera angegeben und keine in neolink.toml gefunden")
    volume = float(job.get("volume", OPTS["volume"]))
    audio = fetch_audio(job)
    log(f"Spreche auf '{camera}' ({len(audio)} Bytes, Lautstaerke {volume})")

    lead = int(OPTS.get("lead_silence_ms", 500))
    ffmpeg = subprocess.Popen(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", "pipe:0",
         "-af", f"adelay={lead}:all=1,apad=pad_dur=0.5",
         "-ac", "1", "-ar", "16000", "-f", "wav", "pipe:1"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
    )
    neolink = subprocess.Popen(
        [NEOLINK, "talk", camera, "-c", OPTS["neolink_config"],
         f"--volume={volume}", "-m", "-i", "fdsrc fd=0"],
        stdin=ffmpeg.stdout,
    )
    ffmpeg.stdout.close()  # neolink besitzt jetzt die Pipe
    ffmpeg.stdin.write(audio)
    ffmpeg.stdin.close()
    try:
        code = neolink.wait(timeout=TALK_TIMEOUT)
    except subprocess.TimeoutExpired:
        neolink.kill()
        ffmpeg.kill()
        raise RuntimeError("neolink talk hat zu lange gebraucht und wurde abgebrochen")
    ffmpeg.wait()
    if code != 0:
        raise RuntimeError(f"neolink talk endete mit Fehlercode {code}")
    last_result = {"status": "ok", "camera": camera}
    log("Fertig")


def worker() -> None:
    global last_result
    while True:
        job = jobs.get()
        try:
            last_result = {"status": "speaking"}
            talk(job)
        except Exception as err:  # noqa: BLE001
            last_result = {"status": "error", "error": str(err)}
            log(f"Fehler: {err}")
        finally:
            jobs.task_done()


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: dict) -> None:
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):  # noqa: N802
        self._send(200, {"cameras": cameras(), "queue": jobs.qsize(), "last": last_result})

    def do_POST(self):  # noqa: N802
        try:
            length = int(self.headers.get("Content-Length", 0))
            job = json.loads(self.rfile.read(length) or b"{}")
            job.pop("file", None)
        except (ValueError, AttributeError):
            return self._send(400, {"error": "Ungueltiges JSON"})
        if self.path == "/say" and not job.get("message"):
            return self._send(400, {"error": "'message' fehlt"})
        if self.path == "/play" and not job.get("url"):
            return self._send(400, {"error": "'url' fehlt"})
        if self.path not in ("/say", "/play"):
            return self._send(404, {"error": "Nur /say und /play"})
        try:
            jobs.put_nowait(job)
        except queue.Full:
            return self._send(503, {"error": "Warteschlange voll"})
        self._send(202, {"queued": True, "position": jobs.qsize()})

    def log_message(self, fmt, *args):  # leiser als Standard
        log(fmt % args)


def event_listener() -> None:
    """Hoert auf das HA-Event `neolink_talk`, damit Skripte ohne rest_command/YAML sprechen koennen.

    Beispiel in einem Skript:
      - event: neolink_talk
        event_data: {message: "Hallo"}          # oder {url: "/local/gong_start.mp3"}
    """
    import time

    import websocket  # python3-websocket

    while True:
        try:
            ws = websocket.create_connection("ws://supervisor/core/websocket", timeout=60)
            json.loads(ws.recv())  # auth_required
            ws.send(json.dumps({"type": "auth", "access_token": TOKEN}))
            if json.loads(ws.recv()).get("type") != "auth_ok":
                raise RuntimeError("Anmeldung bei Home Assistant fehlgeschlagen")
            ws.send(json.dumps({"id": 1, "type": "subscribe_events", "event_type": "neolink_talk"}))
            ws.settimeout(None)
            log("Warte auf Home-Assistant-Events 'neolink_talk'")
            while True:
                msg = json.loads(ws.recv())
                if msg.get("type") != "event":
                    continue
                job = dict(msg["event"].get("data") or {})
                job.pop("file", None)  # Dateipfade nur von der Durchsage-Seite, nicht von aussen
                if not job.get("message") and not job.get("url"):
                    log("Event ohne 'message' oder 'url' ignoriert")
                    continue
                try:
                    jobs.put_nowait(job)
                except queue.Full:
                    log("Warteschlange voll, Event verworfen")
        except Exception as err:  # noqa: BLE001
            log(f"Event-Verbindung getrennt ({err}), neuer Versuch in 10 s")
            time.sleep(10)


if __name__ == "__main__":
    threading.Thread(target=worker, daemon=True).start()
    threading.Thread(target=event_listener, daemon=True).start()
    from ptt import PushToTalk

    ptt = PushToTalk(OPTS, ha_request, jobs, log)
    threading.Thread(target=ptt.serve, args=(int(OPTS.get("ptt_port", 8098)),), daemon=True).start()
    port = int(OPTS.get("port", 8099))
    log(f"Gestartet auf Port {port}, Kameras: {cameras()}, neolink: {NEOLINK}")
    # Nur lokal erreichbar: HA laeuft auf demselben Pi, das restliche Netzwerk kommt nicht ran.
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
