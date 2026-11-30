ARG BASE=ubuntu:24.04@sha256:68ee22004a9109b44973313b02ff7b1de250f1de0f5ecb628d73f579aaff33ac
FROM ${BASE}
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y && \
    apt-get install -y --no-install-recommends build-essential make git python3 \
    curl ca-certificates libcurl4-openssl-dev libssl-dev \
    clang-18 clang-format-18 clang-tidy-18 binutils && \
    rm -rf /var/lib/apt/lists/*
