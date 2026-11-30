"""AppImage must respect the same display selection as the other packages."""
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('appimage_packaging',
    Path(__file__).parent / 'compatibility/preserve_appimage_runtime.py')
packaging = importlib.util.module_from_spec(spec)
spec.loader.exec_module(packaging)


class DisplayBackendTest(unittest.TestCase):
    def test_preserves_the_host_backend_and_other_launcher_settings(self):
        original = ('#!/usr/bin/env bash\nexport GTK_THEME=Adwaita\n'
                    'export GDK_BACKEND=x11 # Crash with Wayland backend on Wayland\n'
                    'export XDG_DATA_DIRS="$APPDIR/usr/share:/usr/share:$XDG_DATA_DIRS"\n')
        result = packaging.preserve_display_backend(original)
        self.assertNotIn('export GDK_BACKEND=', result)
        self.assertIn('export GTK_THEME=Adwaita\n', result)
        self.assertIn('export XDG_DATA_DIRS="$APPDIR/usr/share:/usr/share:$XDG_DATA_DIRS"\n', result)

    def test_rejects_unreviewed_plugin_policy(self):
        for script in ('export GDK_BACKEND=wayland\n', 'export GDK_BACKEND=x11\n', '',
                       'export GDK_BACKEND=x11 # Crash with Wayland backend\n' * 2):
            with self.subTest(script=script), self.assertRaises(ValueError):
                packaging.preserve_display_backend(script)
