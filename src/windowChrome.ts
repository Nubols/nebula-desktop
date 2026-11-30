import type { WindowChrome } from '@nebula/runtime-ui'

/**
 * Which window chrome this desktop window has. macOS keeps its own system
 * buttons at the top left (tauri.macos.conf.json overlays the title bar);
 * Windows and Linux windows are frameless and draw controls at the top right.
 */
export function desktopWindowChrome(userAgent = navigator.userAgent): WindowChrome {
  return /Macintosh|Mac OS X/.test(userAgent) ? 'controls-left' : 'controls-right'
}
