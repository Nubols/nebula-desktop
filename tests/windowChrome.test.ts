import { describe, expect, test } from 'bun:test'
import { desktopWindowChrome } from '../src/windowChrome'

describe('desktopWindowChrome', () => {
  test('macOS keeps its system buttons on the left', () => {
    expect(desktopWindowChrome('Mozilla/5.0 (Macintosh; Intel Mac OS X 14_5) AppleWebKit/605.1.15')).toBe('controls-left')
  })
  test('Windows and Linux draw controls on the right', () => {
    expect(desktopWindowChrome('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Edg/131.0')).toBe('controls-right')
    expect(desktopWindowChrome('Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/605.1.15')).toBe('controls-right')
  })
})
