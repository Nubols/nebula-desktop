#!/bin/sh
# Builds the WSL image bundled with Windows Desktop:
#   release/wsl/nebula-rootfs.tar.gz  (imported with `wsl --import`)
#   release/wsl/nebula-rootfs.version (a new value makes installed apps re-import)
# Needs Docker. Pin the Ubuntu base by digest for reproducible images:
#   UBUNTU_DIGEST=sha256:... scripts/build-wsl-image.sh
set -eu
cd "$(dirname "$0")/../release/wsl"
digest=${UBUNTU_DIGEST:-}
if test -z "$digest"; then
    docker pull ubuntu:24.04 >/dev/null
    digest=$(docker image inspect --format '{{index .RepoDigests 0}}' ubuntu:24.04 | sed 's/.*@//')
fi
case "$digest" in sha256:*) ;; *) echo "invalid UBUNTU_DIGEST: $digest" >&2; exit 1 ;; esac
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
sed "s/@sha256:SET_BY_BUILD_SCRIPT/@$digest/" Dockerfile > "$work/Dockerfile"
cp wsl.conf "$work/wsl.conf"
image=nebula-wsl-build:$$
docker build --quiet --tag "$image" "$work" >/dev/null
container=$(docker create "$image")
docker export "$container" | gzip -9n > "$work/nebula-rootfs.tar.gz"
docker rm "$container" >/dev/null
docker image rm "$image" >/dev/null
mv "$work/nebula-rootfs.tar.gz" nebula-rootfs.tar.gz
# The version changes whenever the image's inputs change.
{ printf '%s\n' "$digest"; cat Dockerfile wsl.conf; } | sha256sum | cut -c1-16 > nebula-rootfs.version
printf 'Built release/wsl/nebula-rootfs.tar.gz (%s), version %s\n' "$(du -h nebula-rootfs.tar.gz | cut -f1)" "$(cat nebula-rootfs.version)"
