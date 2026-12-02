import { useEffect, useState } from 'react'
import { invoke } from '@tauri-apps/api/core'
import { Button, IconButton } from '@nebula/runtime-ui'
import { X } from 'lucide-react'
import { FIRST_UPDATE_CHECK_MS, UPDATE_CHECK_INTERVAL_MS, offeredUpdate, type UpdateStatus } from '../updateStatus'

const DISMISSED_KEY = 'nubols.desktop.dismissedUpdate'

/**
 * Checks for a Desktop update in the background and offers it in a small
 * notice. Nothing downloads until the person chooses to update; the app then
 * verifies the download's signature, installs it and restarts. Failed checks
 * (offline, unsupported install) stay silent.
 */
export function UpdateNotice() {
  const [status, setStatus] = useState<UpdateStatus | null>(null)
  const [dismissed, setDismissed] = useState(() => localStorage.getItem(DISMISSED_KEY))
  const [state, setState] = useState<'idle' | 'installing' | 'failed'>('idle')
  const [error, setError] = useState('')

  useEffect(() => {
    let stopped = false
    const check = () => {
      void invoke<UpdateStatus>('desktop_update_check')
        .then(next => { if (!stopped) setStatus(next) })
        .catch(() => {})
    }
    const first = window.setTimeout(check, FIRST_UPDATE_CHECK_MS)
    const interval = window.setInterval(check, UPDATE_CHECK_INTERVAL_MS)
    return () => { stopped = true; window.clearTimeout(first); window.clearInterval(interval) }
  }, [])

  const version = offeredUpdate(status, dismissed)
  if (!version) return null
  const install = async () => {
    setState('installing')
    try {
      await invoke('desktop_update_install')
    } catch (failure) {
      setError(String(failure))
      setState('failed')
    }
  }
  const dismiss = () => {
    localStorage.setItem(DISMISSED_KEY, version)
    setDismissed(version)
  }
  return (
    <div
      role="status"
      className="fixed bottom-4 right-4 z-[60] flex max-w-[22rem] items-start gap-3 rounded-[var(--radius-surface)] bg-[var(--color-surface-glass)] p-3 text-[13px] shadow-[var(--shadow-surface)] backdrop-blur-[var(--blur-overlay)]"
    >
      <div className="min-w-0 flex-1">
        <p className="font-medium text-[var(--color-text-primary)]">Nubols {version} is available</p>
        <p className="mt-0.5 leading-5 text-[var(--color-text-muted)]">
          {state === 'installing'
            ? 'Downloading and installing. Nubols restarts when it is done.'
            : state === 'failed' ? error : `You have ${status?.current}. Chats and settings are kept.`}
        </p>
        <div className="mt-2.5 flex gap-2">
          <Button variant="primary" size="compact" onClick={() => { void install() }} disabled={state === 'installing'}>
            {state === 'installing' ? 'Updating…' : state === 'failed' ? 'Try again' : 'Update and restart'}
          </Button>
        </div>
      </div>
      {state !== 'installing' && (
        <IconButton label="Not now" variant="ghost" size="compact" onClick={dismiss}>
          <X size={13} />
        </IconButton>
      )}
    </div>
  )
}
