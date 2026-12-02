import { useEffect, useRef, useState } from 'react'
import { invoke } from '@tauri-apps/api/core'
import { Button, IconButton } from '@nebula/runtime-ui'
import { X } from 'lucide-react'
import type { UpdateStatus } from '../updateStatus'

function UpdatesPanel() {
  const [status, setStatus] = useState<UpdateStatus | 'checking' | { error: string }>('checking')
  const [installing, setInstalling] = useState(false)
  useEffect(() => {
    let active = true
    void invoke<UpdateStatus>('desktop_update_check')
      .then(next => { if (active) setStatus(next) })
      .catch(error => { if (active) setStatus({ error: String(error) }) })
    return () => { active = false }
  }, [])
  const install = async () => {
    setInstalling(true)
    try {
      await invoke('desktop_update_install')
    } catch (error) {
      setStatus({ error: String(error) })
      setInstalling(false)
    }
  }
  let body: React.ReactNode
  if (status === 'checking') body = <p className="text-[var(--color-text-muted)]">Checking for updates…</p>
  else if ('error' in status) body = <p className="text-[var(--color-text-muted)]">Could not check for updates. {status.error}</p>
  else if (status.unsupported) body = <><p className="text-[var(--color-text-secondary)]">Nubols {status.current}</p><p className="mt-1 text-[var(--color-text-muted)]">{status.unsupported}</p></>
  else if (status.available) body = (
    <>
      <p className="text-[var(--color-text-secondary)]">Nubols {status.available} is available</p>
      <p className="mt-1 text-[var(--color-text-muted)]">You have {status.current}. Chats and settings are kept.</p>
      <Button variant="primary" size="compact" className="mt-2.5" disabled={installing} onClick={() => { void install() }}>
        {installing ? 'Updating…' : 'Update and restart'}
      </Button>
    </>
  )
  else body = <><p className="text-[var(--color-text-secondary)]">Nubols {status.current}</p><p className="mt-1 text-[var(--color-text-muted)]">You have the latest version.</p></>
  return <div className="text-sm leading-6">{body}</div>
}

/** Checks for updates when opened from the Desktop account menu. */
export function UpdatesDialog({ onClose }: { onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    if (dialog.current && !dialog.current.open) dialog.current.showModal()
  }, [])

  return (
    <dialog
      ref={dialog}
      aria-labelledby="desktop-updates-heading"
      onClose={onClose}
      className="fixed m-auto w-[calc(100%-2rem)] max-w-sm rounded-[var(--radius-surface)] bg-[var(--color-surface-overlay)] p-5 text-[var(--color-text-primary)] shadow-[var(--shadow-surface)] backdrop:bg-black/50"
    >
      <div className="mb-3 flex items-center justify-between gap-4">
        <h2 id="desktop-updates-heading" className="text-base font-semibold">Updates</h2>
        <IconButton label="Close updates" variant="ghost" size="compact" onClick={() => dialog.current?.close()}>
          <X size={15} />
        </IconButton>
      </div>
      <UpdatesPanel />
    </dialog>
  )
}
