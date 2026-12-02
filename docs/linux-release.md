# Linux Desktop release gate

Desktop has a separate release gate from Agent: GTK/WebKitGTK, packaging and
real desktop integration must also work. Use the
[unified release coordinator](linux-pipeline.md) for the complete source,
Agent, Desktop and publication flow. The controlled build targets Ubuntu 22.04;
qualification tests Ubuntu 22.04/24.04 under both X11 and Wayland. The older
local `bundle-linux.sh` helper still builds on the developer's system.
Do not infer broader Desktop support from the Agent matrix or an AppImage.

## Controlled candidate build

Run from this repository on Linux with Docker, Python 3, binutils, dpkg-deb,
Bun and Rust installed:

```sh
python3 tests/compatibility/build.py \
  --agent-artifact /path/to/qualified-agent/artifact \
  --qualification /path/to/agent-qualification.json \
  --output /tmp/nubols-desktop-candidate
```

The builder uses a digest-pinned Ubuntu 22.04 image with patched packages.
It records the actual Rust/Bun versions, Bun checksum, source revision,
UI archive checksum, Agent provenance, build packages and output checksums.
Rust targets baseline x86-64. Build tools stay in the build environment.
AppImage helpers are checked against `release/linux-packaging-tools.json` before
execution. Shell plugins use commit URLs; binary release URLs also require exact
checksums. A changed or missing upstream asset fails the build. Retain these
verified helper bytes alongside release provenance before promoting a release.
The supplied host Rust toolchain is copied into that environment; no host
libraries or host object files are used. Do not describe a versioned toolchain
as reproducible unless its recorded version and bytes are retained.

The qualified Agent is an explicit input. It is not rebuilt, and the sibling
Agent checkout is never modified. The exported portable copy and the Agent
inside both Debian and AppImage packages must match its qualified checksum.
AppImage's dependency tool rewrites ELF files, including resources; the builder
restores the qualified Agent afterward and invokes only the output plugin to
repackage it. The final AppImage is extracted and checked without FUSE.
This command leaves the existing private-release pin in `release/runtime.json`
unchanged. The unified Linux manifest is the authority for its qualified
Agent/UI assembly. The separate Windows/private-runtime workflow still consumes
the legacy pin; promoting a different Agent through that workflow requires
updating its pin and immutable asset separately.

Only explicit source inputs enter the Docker context. Git history, user homes,
credentials, build directories, node_modules and old UI archives are excluded.
Outputs and Docker caches stay outside Git. `--allow-dirty` permits local
experiments; their manifest remains dirty and they cannot be promoted.

The command builds candidates, not releases: `built-not-qualified` is deliberate.
No artifact is uploaded, installed or advertised as supported by this command.
Outputs include a Debian package, AppImage, portable archive and SHA256SUMS.

Check Debian dependency resolution and library loading in clean Ubuntu userlands:

```sh
python3 tests/compatibility/install.py \
  --candidate /tmp/nubols-desktop-candidate \
  --output /tmp/nubols-desktop-install-evidence
```

This installs the exact package through apt with only its declared dependencies,
checks Desktop's shared libraries and executes the bundled Agent as an ordinary
user. It does not launch the GUI or substitute for the VM checks below.

## Required qualification and boundaries

- Inspect all package contents and ELF/library requirements, then install the
  same package bytes in clean systems with only declared dependencies.
- Retain verified AppImage helper assets and the recorded Rust/Bun toolchains
  before reproducible release promotion; checksums do not ensure upstream retention.
- Boot Ubuntu 22.04 and 24.04 VMs; test real X11 and Wayland sessions, runtime
  authentication, provider setup, file pickers, clipboard images, terminals,
  resize, links and close/reopen behavior. Synthetic credentials only.
- Test AppImage normal launch and its no-FUSE extraction fallback, plus Debian
  package installation, upgrade/rollback and preservation of workspace data.
- An Xvfb startup smoke is useful but cannot certify compositor, GPU, clipboard
  or native desktop integration. Do not disable WebKit or Agent sandboxing to
  make a compatibility check pass.
- Add Debian/Fedora desktop VM evidence before claiming support there.
- The manual Linux workflow invokes the same coordinator. Retain its exact
  runtime/UI pins, checksums and package/license notices before promotion.
- Verify release hosting and the served Agent installer before distribution.
  The publication path is tested against a disposable local store; configuring
  public hosting and uploading there remain separately authorized operations.

### Local candidate packaging before compatibility qualification

For private manual installer testing, `tests/compatibility/build.py` accepts
`--agent-release /path/to/agent-release/release.json` instead of
`--qualification /path/to/qualification.json`. These modes are mutually
exclusive. Candidate mode still checks clean Agent source identity, binary and
archive checksums, pinned UI integrity and bundled runtime/notices. Its output
remains `built-not-qualified` and records the Agent evidence as a local
candidate. It does not produce or replace a compatibility certificate. Do not
publish these packages as platform-qualified releases.

The AppImage runtime helper is pinned to an upstream release asset ID and
SHA-256 in `release/linux-packaging-tools.json`. Fetching an asset through the
GitHub API uses the binary response type. A rolling upstream URL changing is
never a reason to disable checksum verification.
