# Neolink Talk

Spielt Text-to-Speech und Audio-Dateien über den Lautsprecher einer Reolink-Kamera ab.
Nutzt dafür `neolink talk` und die Kamera-Daten aus deinem bestehenden Neolink-Add-on
(`/addon_configs/a14d3924_neolink/neolink.toml`), du musst also nichts doppelt eintragen.

## Installation

1. Den Ordner `neolink_talk` (mit `config.yaml`, `Dockerfile`, `server.py`) nach `/addons/neolink_talk/`
   auf deinen Home-Assistant-Pi kopieren, z. B. über das Samba- oder SSH-Add-on.
2. Einstellungen → Add-ons/Apps → Store → oben rechts ⋮ → „Nach Updates suchen“.
3. Unter „Lokale Apps“ erscheint **Neolink Talk** → Installieren. Der erste Build dauert auf dem Pi einige Minuten.
4. Im Reiter „Konfiguration“ bei `camera` den Namen der Kamera aus deiner `neolink.toml` eintragen
   (leer lassen = erste Kamera in der Datei).
5. Starten und das Log prüfen. Dort steht, welche Kameras gefunden wurden.

## Benutzung aus Home Assistant

Am einfachsten über ein Event, das geht direkt aus jedem Skript und jeder Automation, ohne YAML-Konfiguration:

```yaml
- event: neolink_talk
  event_data:
    message: "Hallo, hier spricht die Kamera."   # oder: url: "/local/gong_start.mp3"
    volume: 1.0                                  # optional
```

Zusätzlich läuft lokal auf dem Pi ein kleiner Webdienst unter `http://127.0.0.1:8099`.

- `POST /say` mit `{"message": "Hallo"}` spricht einen Text (TTS-Engine aus den Optionen)
- `POST /play` mit `{"url": "/local/gong_start.mp3"}` spielt eine Datei
- `GET /` zeigt Status, gefundene Kameras und das letzte Ergebnis

Optional in jedem Aufruf: `"camera"`, `"volume"` (0–4, Standard 1.0), bei `/say` auch `"engine"`.

## Durchsage per Knopfdruck (ab 0.3.0)

In der Seitenleiste erscheint **„Durchsage“**: Knopf gedrückt halten, sprechen, loslassen.
Die Aufnahme wird mit Start- und End-Gong (`/config/www/gong_start.mp3` und `gong_schluss.mp3`)
zu einer Datei zusammengefügt, in `/media/durchsage` gespeichert (die letzten 5 bleiben)
und auf allen gewählten Lautsprechern abgespielt.

- `ptt_players`: Media-Player aus Home Assistant (Music-Assistant-Player bekommen die Datei als Durchsage)
- `ptt_reolink`: die Reolink-Kamera über Neolink mit anbieten
- `ptt_default`: welche Lautsprecher beim ersten Öffnen ausgewählt sind (`reolink` für die Kamera)
- Das Mikrofon funktioniert im Browser nur über HTTPS (z. B. Cloudflare-Adresse oder die HA-App).

## Eigener Neolink-Build

Ab Version 0.2.0 baut das Add-on Neolink beim Installieren selbst und spielt dabei
`talk-multi-stream-mode.patch` ein. Neuere Reolink-Firmware (z. B. E1 Zoom v3.2) meldet bei
`TalkAbility` mehrere `audioStreamMode`-Einträge, und das unveränderte Neolink bricht dann mit
„does not support talk“ ab. Der Build dauert auf einem Raspberry Pi 5 etwa 20–40 Minuten.

## Hinweise

- Neolink selbst wird nicht mehr weiterentwickelt. Wenn eine Kamera-Firmware etwas ändert, kann es aufhören zu funktionieren.
- Akku-Kameras müssen erst aufwachen, die Durchsage kann deshalb ein paar Sekunden verzögert kommen.
- `lead_silence_ms` setzt Stille vor den Ton, damit der Anfang nicht verschluckt wird.
