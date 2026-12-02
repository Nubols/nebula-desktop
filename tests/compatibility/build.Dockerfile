ARG BASE=ubuntu:22.04@sha256:0a9887931b0e38af2e3487ed39e29436b0535c4f3f52e57745baaf79d1898956
FROM ${BASE} AS build
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y && \
    apt-get install -y --no-install-recommends build-essential pkg-config curl wget file \
    ca-certificates libssl-dev libgtk-3-dev libwebkit2gtk-4.1-dev \
    libayatana-appindicator3-dev librsvg2-dev libxdo-dev patchelf python3 xdg-utils
COPY --from=rust-tool /bin/ /opt/rust/bin/
COPY --from=rust-tool /lib/ /opt/rust/lib/
COPY --from=bun-tool /bun /usr/local/bin/bun
ENV PATH=/opt/rust/bin:$PATH CARGO_BUILD_JOBS=2 RUSTFLAGS="-C target-cpu=x86-64"
ENV LDAI_RUNTIME_FILE=/root/.cache/tauri/runtime-x86_64
WORKDIR /workspace/nubols-desktop
COPY . .
COPY --from=runtime /nubols /workspace/nubols-agent/nubols
COPY --from=runtime /manifest.json /workspace/nubols-agent/manifest.json
COPY --from=runtime /notices/ /workspace/nubols-agent/notices/
RUN python3 tests/compatibility/runtime_notice_config.py
RUN bun install --frozen-lockfile && bun scripts/verify-release.ts && bun test && bun run lint && \
    python3 tests/compatibility/fetch_packaging_tools.py
RUN --mount=type=cache,target=/root/.cargo/registry \
    --mount=type=cache,target=/root/.cargo/git \
    --mount=type=cache,id=nubols-desktop-jammy-target,target=/workspace/nubols-desktop/src-tauri/target,sharing=locked \
    rm -rf src-tauri/target/release/bundle && \
    bun x --no-install tauri build --config src-tauri/tauri.linux.conf.json --ci -- --locked && \
    python3 tests/compatibility/preserve_appimage_runtime.py && \
    mkdir -p /out/runtime && cp src-tauri/target/release/nubols-desktop /out/Nubols && \
    cp /workspace/nubols-agent/nubols /out/runtime/nubols && \
    mkdir -p /out/runtime/notices && cp -r /workspace/nubols-agent/notices /out/runtime/notices/nubols-agent && \
    cp src-tauri/target/release/bundle/deb/*.deb /out/ && \
    cp src-tauri/target/release/bundle/appimage/*.AppImage /out/ && \
    cp release/linux-packaging-tools.json /out/packaging-tools.json && \
    dpkg-query -W > /out/build-packages.txt && \
    rustc --version > /out/toolchain.txt && bun --version >> /out/toolchain.txt
FROM scratch AS artifact
COPY --from=build /out/ /

# The first public release has no historical public Desktop package. Compile a
# distinct predecessor version to exercise real package upgrade/downgrade and
# retained current-format data; never label it historical migration coverage.
FROM build AS fixture-build
RUN python3 tests/compatibility/bootstrap_fixture.py --root /workspace/nubols-desktop > /fixture.json
RUN --mount=type=cache,target=/root/.cargo/registry \
    --mount=type=cache,target=/root/.cargo/git \
    --mount=type=cache,id=nubols-desktop-jammy-target,target=/workspace/nubols-desktop/src-tauri/target,sharing=locked \
    rm -rf src-tauri/target/release/bundle && \
    bun x --no-install tauri build --config src-tauri/tauri.linux.conf.json --bundles deb --ci -- --locked && \
    mkdir /out-fixture && cp src-tauri/target/release/bundle/deb/*0.0.0-fixture*.deb /out-fixture/predecessor.deb && \
    cp /fixture.json /out-fixture/fixture.json
FROM scratch AS fixture-artifact
COPY --from=fixture-build /out-fixture/ /
