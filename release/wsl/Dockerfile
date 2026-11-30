# Nebula's WSL 2 image for Windows Desktop: Ubuntu with only what the agent
# needs at run time. The agent binary itself is not baked in; the app runs the
# one it ships, so an app update also updates the agent.
FROM ubuntu:24.04@sha256:SET_BY_BUILD_SCRIPT
ARG DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
 && apt-get install -y --no-install-recommends bash ca-certificates curl git libcurl4t64 libssl3t64 less nano \
 && rm -rf /var/lib/apt/lists/* \
 && (userdel --remove ubuntu 2>/dev/null || true) \
 && useradd --create-home --shell /bin/bash --uid 1000 nebula
COPY wsl.conf /etc/wsl.conf
