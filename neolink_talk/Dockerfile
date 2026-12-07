# Neolink selbst bauen, mit einem kleinen Fix fuer neuere Reolink-Firmware
# (TalkAbility mit mehreren <audioStreamMode>-Eintraegen, z. B. E1 Zoom v3.2).
# Neolink: https://github.com/QuantumEntangledAndy/neolink (AGPL-3.0)
FROM docker.io/rust:slim-bookworm AS build
ARG NEOLINK_COMMIT=6e05e7844b5b50f89787d30bffcbbd3471bfcfde

# hadolint ignore=DL3008
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      git build-essential openssl libssl-dev ca-certificates \
      libgstrtspserver-1.0-dev libgstreamer1.0-dev libgtk2.0-dev \
      protobuf-compiler libglib2.0-dev \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /src
RUN git clone https://github.com/QuantumEntangledAndy/neolink.git . \
 && git checkout "${NEOLINK_COMMIT}"
COPY talk-multi-stream-mode.patch /src/
RUN git apply talk-multi-stream-mode.patch \
 && cargo build --release --bin neolink

# Laufzeit: offizielles Neolink-Image (hat alle GStreamer-Bibliotheken), nur das Programm wird ersetzt
FROM quantumentangledandy/neolink:latest
COPY --from=build /src/target/release/neolink /usr/local/bin/neolink

# hadolint ignore=DL3008
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg python3 python3-websocket ca-certificates \
 && rm -rf /var/lib/apt/lists/*

COPY server.py ptt.py ptt.html /

ENTRYPOINT []
CMD ["python3", "-u", "/server.py"]
