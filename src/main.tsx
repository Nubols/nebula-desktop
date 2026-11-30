import { StrictMode } from 'react'
import { configureRuntimeHostServices } from '@nebula/runtime-ui'
import { invoke, isTauri } from '@tauri-apps/api/core'
import { openUrl } from '@tauri-apps/plugin-opener'
import { createRoot } from 'react-dom/client'
import '@nebula/runtime-ui/styles.css'
import './index.css'
import { initializeBorders, initializeTheme } from '@nebula/runtime-ui'
import { AppErrorBoundary } from '@nebula/runtime-ui'
import { readClipboardImage } from './runtime/clipboard'
import { DesktopClaudeSetup } from './components/workspace/DesktopClaudeSetup'

async function start() {
  if (isTauri() || '__TAURI_INTERNALS__' in globalThis) {
    configureRuntimeHostServices({
      interceptExternalLinks: true,
      claudeSetup: DesktopClaudeSetup,
      claudeEnvironmentLabel: navigator.userAgent.includes('Windows') ? 'the selected WSL environment' : 'this computer',
      readClipboardImage,
      openExternalUrl: openUrl,
      chooseDirectory: () => invoke<string | null>('pick_project_directory'),
      chooseAttachments: async () => {
        const picked = await invoke<{ path: string; name: string; bytes: number[] }[]>('pick_attachment_files')
        const imageTypes: Record<string, string> = { png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', webp: 'image/webp', gif: 'image/gif', avif: 'image/avif', bmp: 'image/bmp', svg: 'image/svg+xml' }
        return picked.map(entry => ({ path: entry.path, file: new File([new Uint8Array(entry.bytes)], entry.name, { type: imageTypes[entry.name.split('.').at(-1)?.toLowerCase() ?? ''] ?? '' }) }))
      },
      preferences: localStorage,
    })
  }
  initializeTheme()
  initializeBorders()
  const search = new URLSearchParams(window.location.search)
  const gallery = window.location.pathname === '/dev/components'
  if (import.meta.env.DEV && (gallery || search.has('desktop-gallery-screen'))) {
    const { default: Page } = gallery
      ? await import('./preview/DesktopComponentGallery')
      : await import('./preview/DesktopGalleryScreen')
    createRoot(document.getElementById('root')!).render(<StrictMode><Page /></StrictMode>)
    return
  }
  const previewMode = import.meta.env.DEV
    ? search.get('preview')
    : null
  let preview = null
  if (previewMode) {
    const previews = await import('@nebula/runtime-ui/testing')
    if (previews.isMockRuntimePreviewMode(previewMode)) {
      preview = previews.createMockRuntimePreview(previewMode)
    }
  }
  const { default: App } = await import('./App.tsx')

  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <AppErrorBoundary>
      <App
        transport={preview?.transport}
        workspaceProps={preview?.workspaceProps}
      />
      </AppErrorBoundary>
    </StrictMode>,
  )
}

void start().catch(error => {
  console.error('[nebula] interface startup failed', error)
  // Module-loading failures happen before React can mount its boundary.
  const root = document.getElementById('root')
  if (!root) return
  const panel = document.createElement('main')
  panel.setAttribute('role', 'alert')
  panel.className = 'fixed inset-0 flex flex-col items-center justify-center gap-4 bg-black p-6 text-white'
  const title = document.createElement('h1')
  title.textContent = 'Nebula couldn’t start its interface'
  const detail = document.createElement('p')
  detail.textContent = error instanceof Error ? error.message : String(error)
  const retry = document.createElement('button')
  retry.textContent = 'Reload Nebula'
  retry.className = 'rounded-lg border border-white/30 px-4 py-2'
  retry.onclick = () => window.location.reload()
  panel.append(title, detail, retry)
  root.replaceChildren(panel)
})
