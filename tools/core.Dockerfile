# A small stand-in for the big design image, with Verilator and cocotb only. core.yaml builds it on GitHub under the name that
# bench_i2c.sh and bench_usb.sh ask for. Versions as in drawn.yaml.
FROM ubuntu:26.04
ARG ARCH=x64
ARG SUM=935fb0e620bffd4f59a9e117dc839195fd1f3e938354ede72e161779ea552c24
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl g++ make perl python3 python3-venv python3-dev zlib1g-dev && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL --retry 3 -o /tmp/suite.tgz https://github.com/YosysHQ/oss-cad-suite-build/releases/download/2026-12-29/oss-cad-suite-linux-$ARCH-20261229.tgz \
 && echo "$SUM  /tmp/suite.tgz" | sha256sum -c && tar xzf /tmp/suite.tgz -C /opt && rm /tmp/suite.tgz
COPY requirements.txt /tmp/requirements.txt
RUN python3 -m venv /opt/py && /opt/py/bin/pip install --no-cache-dir -r /tmp/requirements.txt
# The scripts start a login shell, and that sets PATH again. The suite comes last: only Verilator is taken from it.
RUN echo 'export PATH=/opt/py/bin:$PATH:/opt/oss-cad-suite/bin' > /etc/profile.d/tools.sh
