# The sigrok protocol decoders, which judge what the chip puts on its wires. See test/outside.py.
FROM ubuntu:24.04
RUN apt-get update && apt-get install -y --no-install-recommends sigrok-cli python3 && rm -rf /var/lib/apt/lists/*
