#!/usr/bin/env python3
"""Preserve the qualified runtime and native display selection in AppImage."""
import os
from pathlib import Path
import shutil
import subprocess


def preserve_display_backend(script):
    """The pinned GTK plugin forces X11, breaking pure Wayland sessions."""
    lines = script.splitlines(keepends=True)
    overrides = [line for line in lines if line.startswith('export GDK_BACKEND=')]
    if len(overrides) != 1 or not overrides[0].startswith('export GDK_BACKEND=x11 # Crash with Wayland backend'):
        raise ValueError('Pinned GTK launcher changed; review its display backend policy')
    return ''.join('# Keep the host display backend, as the Debian and portable packages do.\n'
                   if line == overrides[0] else line for line in lines)


def main():
    bundle = Path('src-tauri/target/release/bundle/appimage').resolve()
    appdirs = list(bundle.glob('*.AppDir'))
    images = list(bundle.glob('*.AppImage'))
    assert len(appdirs) == len(images) == 1, 'Expected one AppImage candidate'
    runtimes = list(appdirs[0].glob('usr/lib/**/runtime/nubols'))
    assert len(runtimes) == 1, 'Expected one bundled runtime'
    shutil.copy2('/workspace/nubols-agent/nubols', runtimes[0])
    hook = appdirs[0] / 'apprun-hooks/linuxdeploy-plugin-gtk.sh'
    hook.write_text(preserve_display_backend(hook.read_text()))
    # Invoke only the output plugin: running linuxdeploy again would rewrite
    # the restored ELF. Keep the desktop dependencies and launcher it prepared.
    plugin = Path.home() / '.cache/tauri/linuxdeploy-plugin-appimage.AppImage'
    assert plugin.is_file(), 'Tauri AppImage output plugin is missing'
    images[0].unlink()
    subprocess.run([str(plugin), '--appimage-extract-and-run', '--appdir', str(appdirs[0])],
                   env={**os.environ, 'APPIMAGE_EXTRACT_AND_RUN': '1',
                        'ARCH': 'x86_64', 'OUTPUT': str(images[0])}, check=True)


if __name__ == '__main__':
    main()
