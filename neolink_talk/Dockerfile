FROM quantumentangledandy/neolink:latest

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg python3 python3-websocket ca-certificates \
 && rm -rf /var/lib/apt/lists/*

COPY server.py /server.py

ENTRYPOINT []
CMD ["python3", "-u", "/server.py"]
