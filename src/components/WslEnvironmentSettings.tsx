import { useEffect, useState } from 'react'
import { invoke } from '@tauri-apps/api/core'
import { Button, ContextSelect, Field, Input } from '@nebula/runtime-ui'
import { environmentChoice, sameWslEnvironment, type WslEnvironmentStatus } from '../wslEnvironment'

/** Windows host UI only; shared by first launch and the host's Settings section. */
export function WslEnvironmentSettings({ onApplied, onClose }: {
  onApplied: () => Promise<void>
  onClose?: () => void
}) {
  const [status, setStatus] = useState<WslEnvironmentStatus | null>(null)
  const [mode, setMode] = useState<'managed' | 'existing'>('managed')
  const [distro, setDistro] = useState('')
  const [user, setUser] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let active = true
    void invoke<WslEnvironmentStatus>('wsl_environment_status').then(next => {
      if (!active) return
      setStatus(next)
      setMode(next.selection?.mode ?? 'managed')
      const existing = next.selection?.mode === 'existing' ? next.selection : null
      setDistro(existing?.distro ?? next.distributions.find(name => name === 'Ubuntu') ?? next.distributions[0] ?? '')
      setUser(existing?.user ?? '')
      setError('')
    }).catch(failure => { if (active) setError(String(failure)) })
    return () => { active = false }
  }, [attempt])
  const choice = environmentChoice(mode, distro, user)
  const unchanged = status && sameWslEnvironment(status.selection, choice)
  const apply = async () => {
    if (status?.selection && !confirming) { setConfirming(true); return }
    setBusy(true); setError('')
    try {
      await invoke('wsl_environment_save', { environment: choice })
      await onApplied()
    } catch (failure) { setError(String(failure)); setConfirming(false) }
    finally { setBusy(false) }
  }
  return <section aria-labelledby="wsl-environment-title" className="mx-auto w-full max-w-3xl space-y-4 text-[13px] text-[var(--color-text-primary)]">
    <div>
      <h2 id="wsl-environment-title" className="text-[15px] font-semibold">Linux environment</h2>
      <p className="mt-1 text-[12px] leading-5 text-[var(--color-text-muted)]">Choose where Nebula runs on Windows. Only the managed WSL environment is tested and supported.</p>
    </div>
    {status && <fieldset disabled={busy} className="space-y-4 disabled:opacity-60">
      <Field label="Environment">
        <ContextSelect value={mode} ariaLabel="Linux environment" side="bottom"
          options={[{ value: 'managed', label: 'Managed by Nebula — recommended' }, { value: 'existing', label: 'Existing WSL distribution — unsupported' }]}
          onChange={value => { setMode(value); setConfirming(false) }} contentWidth="w-80" />
      </Field>
      <p className="text-[12px] leading-5 text-[var(--color-text-muted)]">
        {mode === 'managed'
          ? 'Nebula prepares and maintains its own WSL 2 distribution. Your workspace and managed Claude installation stay outside its virtual disk.'
          : 'Use your own Linux tools, home directory and provider sign-ins. Compatibility is not guaranteed. Nebula checks basic requirements and never replaces or unregisters this distribution.'}
      </p>
      {mode === 'existing' && <>
        {status.distributions.length ? <Field label="WSL distribution">
          <ContextSelect value={distro} ariaLabel="WSL distribution" side="bottom" options={status.distributions.map(name => ({ value: name, label: name }))}
            onChange={value => { setDistro(value); setConfirming(false) }} />
        </Field> : <p role="status">No installed distributions found. Install a WSL 2 distribution or choose Managed by Nebula.</p>}
        <Field label="Linux user" description="Leave blank to use this distribution’s default user. Existing tools and sign-ins belong to the selected Linux user.">
          <Input value={user} autoComplete="off" placeholder="Default user" onChange={event => { setUser(event.target.value); setConfirming(false) }} />
        </Field>
      </>}
      <p className="text-[12px] leading-5 text-[var(--color-text-muted)]">The Windows workspace stays in place. Linux tools and Claude sign-ins can differ between environments. Credentials are not copied.</p>
    </fieldset>}
    {status?.warning && <p role="status" className="text-[12px] text-[var(--color-text-muted)]">{status.warning}</p>}
    {error && <p role="alert" className="text-[12px] text-[var(--color-status-danger)]">{error}</p>}
    {confirming && <p role="alert" className="text-[12px] leading-5">Switching stops the current Agent, running tasks, terminals and setup jobs. Your files remain. Continue?</p>}
    <div className="flex flex-wrap gap-2">
      {status ? <Button variant="primary" disabled={busy || Boolean(unchanged) || (mode === 'existing' && !distro)} onClick={() => { void apply() }}>
        {busy ? 'Checking and switching…' : confirming ? 'Stop work and switch' : status.selection ? 'Apply environment' : 'Continue'}
      </Button> : <Button variant="secondary" disabled={!error} onClick={() => setAttempt(value => value + 1)}>{error ? 'Retry' : 'Loading…'}</Button>}
      {confirming && <Button variant="secondary" disabled={busy} onClick={() => setConfirming(false)}>Cancel</Button>}
      {onClose && !confirming && <Button variant="secondary" disabled={busy} onClick={onClose}>Back</Button>}
    </div>
  </section>
}
