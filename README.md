# Nubols Desktop

A desktop window for [Nubols Agent](https://github.com/Nubols/nebula-agent):
conversations, files, terminals, agent settings and usage in one place.
Your workspace stays on your machine. Provider credentials are managed by the Agent.

## Install

Download v0.2.0 from [GitHub Releases](https://github.com/Nubols/nebula-desktop/releases/latest).

- **Windows x64:** run the installer. Nubols runs its Agent in WSL 2.
- **Linux x86_64:** use the AppImage or Debian package.
- **macOS:** experimental source builds only; no qualified download yet.

Windows installer and Linux AppImage builds support signed updates from Settings.
For Debian packages, install the newer package when updating.

## Develop locally

Install Bun 1.3.10, Rust and [Tauri's platform prerequisites](https://v2.tauri.app/start/prerequisites/).
Build the Agent in a sibling `nebula-agent` checkout, then run on Linux:

```sh
bun install --frozen-lockfile
NUBOLS_DESKTOP_RUNTIME="$(realpath ../nebula-agent/nubols)" bun run desktop:dev
```

See [local development](docs/local-development.md) for the Windows build,
workspace locations and shared UI development.

## Documentation

- [Contributing and local checks](CONTRIBUTING.md)
- [Linux builds and qualification](docs/linux-pipeline.md)
- [Windows installer checks](docs/windows-release.md)
- [Updates and rollback](docs/desktop-updates.md)

The interface comes from [Nubols UI](https://github.com/Nubols/nebula-frontend).
This repository owns the native window, local runtime, terminals and installers.

## License

[MIT](LICENSE). See [third-party notices](THIRD_PARTY_NOTICES.md) for included assets and dependencies.
