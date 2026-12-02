# Linux release coordinator

The coordinator runs the complete release pipeline:
prepare, source checks, Agent build/qualification, Desktop build/qualification,
reporting, then a separate approved publication of unchanged artifacts.

Qualification covers the packaged Agent in distro containers and real kernels,
and every Desktop format in Ubuntu 22.04/24.04 under real X11/Wayland sessions.
The full pipeline has been exercised locally, including separate publication
to a disposable download store and installation through its served installer.
This does not authorize public publication or certify native Windows/macOS.

Qualification always belongs to one manifest and its unchanged artifact bytes.
Use that candidate's verified `report.md` and `report.json` as evidence; a prior
successful run does not qualify newer source revisions. An explicitly limited
run remains incomplete, never qualified. GitHub Actions remains a manual wrapper
and is not dispatched by local execution.

## Pin a candidate without freezing development

Commit the coordinator and the product changes intended for the candidate.
Generate its manifest outside all source checkouts:

~~~sh
python3 scripts/linux_release.py init \
  --repositories /home/jorge \
  --manifest /tmp/nubols-linux-manifest.json
~~~

The manifest records full Agent, Frontend and Desktop Git revisions, package
versions, the immutable UI archive checksum, build-image digests, release-contract
checksums and the actual Bun/Rust toolchain versions and executable checksums.
The coordinator itself must belong to the pinned Desktop revision. There is no
automatic version bump, tag, push, service restart or CI dispatch.

Development can continue in the original checkouts, including uncommitted work.
Preparation clones committed snapshots into the candidate directory; it never
copies dirty working-tree files, local environments, credentials or build trees.
Git history stays in the private candidate workspace for history scanning, not
in the distribution assets.

~~~sh
python3 scripts/linux_release.py prepare \
  --repositories /home/jorge \
  --manifest /tmp/nubols-linux-manifest.json \
  --candidate /tmp/nubols-linux-candidate

# Explicitly run just the source stage while the full coordinator is completed:
python3 scripts/linux_release.py run \
  --candidate /tmp/nubols-linux-candidate --until source

python3 scripts/linux_release.py report --candidate /tmp/nubols-linux-candidate
~~~

The full entry point is prepare plus resumable qualification:

~~~sh
python3 scripts/linux_release.py qualify \
  --repositories /home/jorge \
  --manifest /tmp/nubols-linux-manifest.json \
  --candidate /tmp/nubols-linux-candidate
~~~

It must not report success until all four real Desktop OS/session combinations
pass and all required evidence has been collected. Reports identify incomplete stages.

## WSL 2 checks for each release

After Linux qualification, run the WSL check from PowerShell 7 on x64 Windows
with WSL 2 and Docker in the build distro. Use the same retained candidate for
both steps. Copy the runner to a local Windows folder if your execution policy
treats the WSL share as remote.

~~~powershell
$runner = Join-Path $env:TEMP 'nubols-check-wsl2-release.ps1'
Copy-Item '\wsl.localhost\Ubuntu\home\jorge\nubols-desktop\scripts\check-wsl2-release.ps1' $runner
$candidate = '/home/jorge/release-candidates/nubols-beta/candidate'
wsl.exe -d Ubuntu --exec python3 "$candidate/sources/nubols-desktop/scripts/linux_release.py" run --candidate $candidate
if ($LASTEXITCODE -ne 0) { throw 'Linux qualification failed.' }
& $runner -Candidate $candidate -StateRoot 'D:\NebulaReleaseChecks'
~~~

For each candidate, the runner verifies the Linux evidence and tests the exact
Agent archive on fresh Ubuntu 22.04 and 24.04 WSL 2 distributions. It checks
a fresh install of the candidate, local chat with a fixture provider, and an
upgrade from the bundled older fixture followed by rollback and session recovery.
The fixture serves the release files locally.

Keep the state root across runs. The runner verifies and reuses receipts for
the same candidate, test script, distro image, Windows build and WSL version.
Failed attempts retain their logs and are retried on the next run. Use
`-Ubuntu 24.04` to retry a single distro or `-Force` to refresh passing
evidence, including after a dependency update. Review `evidence.json` for the
guest kernel, installed package versions, and installer results. The temporary
guest is removed after each attempt. The guest uses the
[WSL tar import format](https://learn.microsoft.com/en-us/windows/wsl/use-custom-distro).
Run these steps locally for each new candidate. The WSL evidence covers the Agent
CLI. The Windows Desktop installer still needs its own clean Windows checks.

## Immutable outputs and retries

Existing manifests and candidate directories are never overwritten. One process
holds the candidate lock. Every successful stage records output checksums and
file modes. Resuming verifies source revisions, clean checkouts, contracts,
toolchains and completed outputs before skipping any work.

A failed stage gets a new attempt directory, preserving its earlier failure
logs. Successful earlier stages are not rebuilt. A changed source/toolchain,
manifest, coordinator, artifact or evidence file requires a new candidate rather
than silently reusing results. Reports remain specific to the recorded bytes.

Cancellation gives child commands a cleanup grace period before terminating them.
Direct Docker checks also record their own container IDs and remove those
containers explicitly: stopping the Docker client alone can leave a check running.
Cleanup errors fail the run; they never turn an interrupted stage into a pass.

Agent is built once for the candidate and tested unchanged in distro userlands
and booted kernels. Desktop receives that qualified Agent as an explicit input.
The combined manifest is the assembly authority; a mismatch with Desktop's
legacy runtime-release pin remains visible in the builder report. The standalone
legacy installer workflow is not silently repointed to an unpublished runtime.

Desktop qualification must cover both Ubuntu 22.04 and 24.04 under actual X11
and Wayland sessions. Package installation, AppImage/extraction/portable launch,
authenticated runtime access, UI chat, terminals, native integration, process
cleanup, retained state and upgrade/rollback are required. Xvfb, resolved shared
libraries, or an API-only smoke cannot satisfy that gate.

UI chat, native file picking/image paste/external links, terminal use, process
cleanup and reopened data are tested separately for Debian, FUSE AppImage,
extracted AppImage and portable packages in every OS/session combination.
Certificates require the complete behavior set for each format; a combined
list of checks from different formats cannot hide missing coverage.

The Desktop builder's `--with-upgrade-fixture` option also compiles a distinctly
versioned `0.0.0-fixture` predecessor with the same pinned Agent/UI. It stays
outside distributable artifacts and is never published. Since this is the first
public release, it exercises real package transitions and retention of the
current data format; it is not historical schema-migration evidence. Later
releases must add real previous-release fixtures for that claim.

Desktop VM runs use non-root sessions on virtual hardware, a private COW disk,
and disposable homes. UI typing, paste and terminal input travel through QEMU's
virtual keyboard. The model fixture is guest-local; no paid provider is called.
Native file dialogs, image clipboard ownership and the external URL handler use
the guest's actual desktop services. Exact package bytes are exercised through
Debian installation, FUSE AppImage launch, extraction and portable launch.
Desktop's Linux image-paste fallback uses GTK's clipboard on the application's
own display connection, including Wayland compositors without data-control
extensions or XWayland. GTK is already a Desktop dependency; this does not add
a clipboard dependency to the standalone Agent.

For harness development, `tests/compatibility/desktop_vm.py --probe` runs one
OS/session cell and always emits probe-only evidence. Optional `--extended`,
`--native`, `--formats` and `--transitions` exercise more checks without promoting
the probe to qualification. Without `--probe`, the command requires the clean
build and compiled predecessor, runs the entire matrix, and creates its
qualification certificate only after every cell passes. Failed runs retain
diagnostics/progress and do not create a qualified certificate.

## Local security tools

The source stage uses checksum-pinned Trivy and Gitleaks archives from
release/security-tools.json. Verified tools stay in the candidate's cache;
no host-system installation is performed. A changed archive or cached executable
is rejected before execution. Dependency and vulnerability databases may change;
scanner output is retained as timestamped evidence rather than a claim that
dependencies will remain secure indefinitely.

The source stage runs the declared repositories' tests/builds, LLVM checks,
profiling smoke, dependency audits, secret-history and filesystem scans, and an
isolated Clang build. Agent source checks run in their digest-pinned SDK
container, so LLVM 18 need not be installed on the development host. Frontend
and Desktop checks require the documented host Bun/Rust/native SDK prerequisites.
It verifies that the selected UI archive matches the
compiled Frontend source. No model credentials or paid provider requests belong
in these fixtures.

## Manual GitHub wrapper

The Linux release qualification workflow calls the same qualify command. It
requires an explicitly configured self-hosted Linux/X64 runner labelled
nubols-release, with Docker, /dev/kvm, the pinned Bun/Rust tools and source-check
dependencies available. The manifest is supplied as JSON through the manual
workflow input, not interpolated as shell code.

Private Agent/Frontend checkouts require a NUBOLS_RELEASE_READ_TOKEN Actions
secret with read-only Contents access to those two repositories. Checkout
credentials are not persisted. Setup and dispatch are separate user actions;
this coordinator never creates a runner or triggers hosted jobs.

Set the repository variable `NUBOLS_RELEASE_STORE` to an absolute persistent
directory on that runner, owned by its user with mode `0700`, outside the Actions
workspace and runner temporary directory. Candidates and manifests are retained
there by manifest checksum. This preserves the exact qualified packages after
job cleanup, so later approval/publication does not require rebuilding them.
The same manifest can resume its retained candidate. The store also contains
private source history and must not be exposed as a public download directory.

The wrapper uploads only summary metadata and logs with three-day retention,
not private Git histories or VM disks. Final artifact publication remains a
separate, explicitly approved step and must never rebuild qualified packages.
Package bytes remain in the runner's persistent store; they are not uploaded
to paid Actions artifact storage. Manage retention there explicitly after
publication and backup, rather than deleting unpublished qualified candidates.

## Publication of unchanged artifacts

The publication command only accepts a fully qualified candidate. It rechecks
the source pins, toolchain, recorded evidence and package bytes. Review its plan:

~~~sh
python3 scripts/linux_publish.py plan --candidate /tmp/nubols-linux-candidate
~~~

The output lists each published path and checksum, plus exact generated metadata.
No files are uploaded by this command. After explicit approval of that plan,
use its SHA-256 in the separate operation:

~~~sh
python3 scripts/linux_publish.py publish \
  --candidate /tmp/nubols-linux-candidate \
  --destination /path/to/download-store \
  --approve-plan APPROVED_PLAN_SHA256
~~~

The implemented backend is a filesystem download store, suitable for a local
preview or a server/mounted store. A static web host serves its `current/` tree.
This command does not configure the web server, SSH to a host, create GitHub
releases, rebuild packages, or dispatch Actions. Server access and activation
must follow the deployment procedure and user approval.

Artifacts are copied into an isolated snapshot and verified before one atomic
`current` symlink replacement activates packages and metadata together. The
store keeps prior versions and snapshots. A previously published version cannot
be changed to different bytes; a failed copy leaves the live pointer untouched.
Existing snapshots are checked against their receipts before reuse. Agent paths
match the installer's `releases/agent/vVERSION/` and `latest.txt` contract;
Desktop packages and checksums live under `releases/desktop/vVERSION/`.
`releases/linux.json` connects both products to the qualified manifest.

Publication tests use disposable directories and synthetic artifacts; they do
not establish release qualification or authorize remote publication.

For a separate publication host, export a private transfer bundle on the
qualification machine:

~~~sh
python3 scripts/linux_publish.py export \
  --candidate /tmp/nubols-linux-candidate \
  --output /path/to/new-private-publication-bundle
~~~

Export revalidates qualification and copies only the selected distributable
files and exact planned metadata. It excludes Git histories, SDKs, test homes,
VM disks and private build logs. Transfer the bundle using the approved server
access procedure, and use the publisher scripts from the qualified source
revision on the destination host. That host needs Python and filesystem access,
not Bun, Rust or the source repositories:

~~~sh
python3 scripts/linux_publish.py plan --bundle /path/to/publication-bundle
python3 scripts/linux_publish.py publish \
  --bundle /path/to/publication-bundle \
  --destination /path/to/download-store \
  --approve-plan APPROVED_PLAN_SHA256
~~~

Use the plan checksum approved on the qualification machine. A bundle's own
JSON/checksum is not an approval or independent proof of qualification. Even
if someone replaces its metadata and recomputes that checksum, the previously
approved plan must still match. The plan also pins the publisher version.
Every uploaded byte is checked before activation; nothing is rebuilt. Keep the
transfer bundle outside the served download tree.

### Bundled Agent notices

The Desktop builder verifies the qualified Agent archive checksum and copies its
`LICENSE`, `THIRD_PARTY_NOTICES.md` and `licenses/` files into
`runtime/notices/nubols-agent/`. These notices apply to the bundled Agent and its
third-party code. They do not assign a license to the Desktop host or shared UI.
The builder compares every notice file with the original archive in the Debian
package, AppImage, portable archive and upgrade fixture. Missing or changed
notices stop packaging. The Desktop manifest records their source archive and
individual checksums.
