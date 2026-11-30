import { readImage } from '@tauri-apps/plugin-clipboard-manager'
import { invoke } from '@tauri-apps/api/core'

interface ClipboardPixels { width: number; height: number; rgba: ArrayLike<number> }

async function imageFile({ width, height, rgba }: ClipboardPixels): Promise<File> {
  if (!Number.isInteger(width) || !Number.isInteger(height) || width <= 0 || height <= 0 || width * height > 16 * 1024 * 1024) throw new Error('Clipboard image is too large.')
  if (rgba.length !== width * height * 4) throw new Error('Clipboard image pixel data is incomplete.')
  const canvas = document.createElement('canvas')
  canvas.width = width; canvas.height = height
  const context = canvas.getContext('2d')
  if (!context) throw new Error('Could not read the clipboard image.')
  context.putImageData(new ImageData(new Uint8ClampedArray(rgba), width, height), 0, 0)
  const png = await new Promise<Blob | null>(resolve => canvas.toBlob(resolve, 'image/png'))
  if (!png) throw new Error('Could not encode the clipboard image.')
  return new File([png], 'clipboard-image.png', { type: 'image/png' })
}

/** Native fallback for webviews that omit image files from the paste event. */
export async function readClipboardImage(): Promise<File | null> {
  // GTK can read the focused application's clipboard on ordinary Wayland
  // compositors without data-control extensions or an XWayland bridge.
  const native = await invoke<ClipboardPixels | null>('read_clipboard_image').catch(() => null)
  if (native) return imageFile(native)
  const image = await readImage().catch(() => null)
  if (!image) return null
  try {
    const { width, height } = await image.size()
    const rgba = await image.rgba()
    return imageFile({ width, height, rgba })
  } finally { await image.close().catch(() => {}) }
}
