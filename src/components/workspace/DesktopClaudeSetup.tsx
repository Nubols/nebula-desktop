import { useCallback, useMemo, useState } from 'react'
import { Button, type ClaudeSetupProps } from '@nebula/runtime-ui'
import { openUrl } from '@tauri-apps/plugin-opener'
import { DesktopTerminalSession } from './DesktopTerminal'
import { createClaudeLinkReader } from './claudeSetupLinks'

export function DesktopClaudeSetup({ action, onExit }: ClaudeSetupProps) {
  const [url, setUrl] = useState<string | null>(null)
  const [error, setError] = useState('')
  const open = useCallback(async (link: string) => {
    try { await openUrl(link); setError('') }
    catch { setError('Could not open the browser. Copy the sign-in URL from the terminal below.') }
  }, [])
  const output = useMemo(() => createClaudeLinkReader((link, first) => {
    if (action !== 'login') return
    setUrl(link)
    // Native Claude can open its browser itself; WSL needs the Windows host.
    if (navigator.userAgent.includes('Windows') && first) void open(link)
  }), [action, open])
  return <div className="flex min-w-0 flex-col">
    {action === 'login' && <div className="flex flex-wrap items-center justify-between gap-2 px-3 pt-3 text-xs text-[var(--color-text-muted)]">
      <p>Finish in your browser. If it does not open, copy Claude’s sign-in URL below. Paste a code here if requested.</p>
      {url && <Button type="button" variant="secondary" className="h-8" onClick={() => { void open(url) }}>Open sign-in</Button>}
    </div>}
    {error && <p role="alert" className="px-3 pt-2 text-xs text-[var(--color-status-danger)]">{error}</p>}
    <div className="h-72 min-w-0">
      <DesktopTerminalSession active setupAction={action} onOutput={output} onExit={onExit} />
    </div>
  </div>
}
