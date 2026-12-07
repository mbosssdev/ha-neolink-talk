"""Durchsage per Knopfdruck (Push-to-Talk) als Seite in der HA-Seitenleiste.

Ablauf: Knopf gedrueckt halten und sprechen -> loslassen -> die Aufnahme wird mit Start- und End-Gong
zu einer Datei zusammengefuegt, in /media/durchsage gespeichert und auf allen gewaehlten Lautsprechern
abgespielt: HA-Media-Player (S8 ueber Music Assistant, Tapo) und die Reolink ueber Neolink.
"""
import glob
import json
import os
import queue
import subprocess
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
MEDIA_DIR = "/media/durchsage"
WWW_DIR = "/homeassistant/www"
KEEP_FILES = 5
MAX_UPLOAD = 15 * 1024 * 1024  # 15 MB reichen fuer ueber eine Minute Sprache
INGRESS_CLIENTS = ("172.30.32.2", "127.0.0.1")  # HA-Ingress-Proxy (und lokal zum Testen)


class PushToTalk:
    def __init__(self, opts: dict, ha_request, jobs: "queue.Queue[dict]", log) -> None:
        self.opts = opts
        self.ha_request = ha_request
        self.jobs = jobs
        self.log = log

    # ---------- Ziele ----------
    def targets(self) -> list:
        result = []
        for entity_id in self.opts.get("ptt_players", []):
            name, is_mass = entity_id, False
            try:
                state = json.loads(self.ha_request(f"/api/states/{entity_id}"))
                attrs = state.get("attributes", {})
                name = attrs.get("friendly_name", entity_id)
                is_mass = attrs.get("app_id") == "music_assistant" or "mass_player_type" in attrs
            except Exception as err:  # noqa: BLE001
                self.log(f"Lautsprecher {entity_id} nicht gefunden: {err}")
            result.append({"id": entity_id, "name": name, "mass": is_mass})
        if self.opts.get("ptt_reolink", True):
            result.append({"id": "reolink", "name": "Reolink (Neolink)", "mass": False})
        defaults = self.opts.get("ptt_default", ["media_player.intercom"])
        for target in result:
            target["default"] = target["id"] in defaults
        return result

    # ---------- Audio bauen ----------
    def build_file(self, raw: bytes, gong: bool) -> str:
        os.makedirs(MEDIA_DIR, exist_ok=True)
        out = os.path.join(MEDIA_DIR, f"durchsage_{time.strftime('%Y%m%d_%H%M%S')}_{int(time.time() * 1000) % 1000:03d}.mp3")
        with tempfile.NamedTemporaryFile(suffix=".rec", delete=False) as tmp:
            tmp.write(raw)
            rec = tmp.name
        start = os.path.join(WWW_DIR, self.opts.get("ptt_gong_start", "gong_start.mp3"))
        end = os.path.join(WWW_DIR, self.opts.get("ptt_gong_end", "gong_schluss.mp3"))
        use_gong = gong and os.path.isfile(start) and os.path.isfile(end)

        fmt = "aresample=44100,aformat=sample_fmts=fltp:channel_layouts=mono"
        # Stimme: Brummen und Zischen weg, Lautstaerke angleichen, 0,3 s Luft davor und danach
        def voice(lead_ms: int) -> str:
            return (f"asetpts=N/SR/TB,highpass=f=120,lowpass=f=8000,dynaudnorm=f=150:g=15,{fmt},"
                    f"adelay={lead_ms}:all=1,apad=pad_dur=0.3,asetpts=N/SR/TB")
        if use_gong:
            cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                   "-i", start, "-i", rec, "-i", end, "-filter_complex",
                   f"[0:a]{fmt}[a0];[1:a]{voice(300)}[a1];[2:a]{fmt}[a2];[a0][a1][a2]concat=n=3:v=0:a=1,asetpts=N/SR/TB[out]",
                   "-map", "[out]", "-b:a", "128k", out]
        else:
            # ohne Gong 1 s Stille davor, damit Bluetooth-Lautsprecher den Anfang nicht verschlucken
            cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", rec,
                   "-af", voice(1300), "-b:a", "128k", out]
        try:
            subprocess.run(cmd, check=True, timeout=60)
        finally:
            os.unlink(rec)
        self.cleanup()
        return out

    def cleanup(self) -> None:
        files = sorted(glob.glob(os.path.join(MEDIA_DIR, "durchsage_*.mp3")))
        for old in files[:-KEEP_FILES]:
            try:
                os.unlink(old)
            except OSError:
                pass

    # ---------- Abspielen ----------
    def play(self, path: str, wanted: list) -> list:
        media_id = "media-source://media_source/local/durchsage/" + urllib.parse.quote(os.path.basename(path))
        started = []
        for target in self.targets():
            if target["id"] not in wanted:
                continue
            if target["id"] == "reolink":
                self.jobs.put_nowait({"file": path})
            else:
                data = {"entity_id": target["id"], "media_content_id": media_id, "media_content_type": "music"}
                if target["mass"]:
                    # Music Assistant: als Durchsage, ohne eigenen Vorgong (der Gong ist schon in der Datei)
                    data.update({"announce": True, "extra": {"use_pre_announce": False}})
                threading.Thread(target=self._call_play, args=(data,), daemon=True).start()
            started.append(target["name"])
        return started

    def _call_play(self, data: dict) -> None:
        try:
            self.ha_request("/api/services/media_player/play_media", data)
        except Exception as err:  # noqa: BLE001
            self.log(f"Abspielen auf {data['entity_id']} fehlgeschlagen: {err}")

    # ---------- Webserver ----------
    def serve(self, port: int) -> None:
        ptt = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, code: int, body: bytes, ctype: str) -> None:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def _json(self, code: int, obj: dict) -> None:
                self._send(code, json.dumps(obj).encode(), "application/json")

            def _allowed(self) -> bool:
                if self.client_address[0] in INGRESS_CLIENTS:
                    return True
                self._json(403, {"error": "Nur ueber Home Assistant erreichbar"})
                return False

            def do_GET(self):  # noqa: N802
                if not self._allowed():
                    return
                path = urllib.parse.urlparse(self.path).path
                if path in ("/", "/index.html"):
                    with open(os.path.join(HERE, "ptt.html"), "rb") as fh:
                        return self._send(200, fh.read(), "text/html; charset=utf-8")
                if path == "/config":
                    return self._json(200, {"targets": ptt.targets(), "gong": True})
                self._json(404, {"error": "Nicht gefunden"})

            def do_POST(self):  # noqa: N802
                if not self._allowed():
                    return
                url = urllib.parse.urlparse(self.path)
                if url.path != "/talk":
                    return self._json(404, {"error": "Nicht gefunden"})
                length = int(self.headers.get("Content-Length", 0))
                if length <= 0 or length > MAX_UPLOAD:
                    return self._json(400, {"error": "Aufnahme leer oder zu gross"})
                raw = self.rfile.read(length)
                query = urllib.parse.parse_qs(url.query)
                wanted = [t for t in query.get("targets", [""])[0].split(",") if t]
                gong = query.get("gong", ["1"])[0] == "1"
                if not wanted:
                    return self._json(400, {"error": "Kein Lautsprecher gewaehlt"})
                try:
                    path = ptt.build_file(raw, gong)
                    started = ptt.play(path, wanted)
                except subprocess.CalledProcessError:
                    return self._json(500, {"error": "Aufnahme konnte nicht umgewandelt werden"})
                except Exception as err:  # noqa: BLE001
                    ptt.log(f"Durchsage fehlgeschlagen: {err}")
                    return self._json(500, {"error": str(err)})
                ptt.log(f"Durchsage {os.path.basename(path)} auf: {', '.join(started)}")
                self._json(200, {"ok": True, "played_on": started})

            def log_message(self, fmt, *args):
                pass

        self.log(f"Durchsage-Seite (Ingress) auf Port {port}")
        ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
