/** Mirrors `UpdateStatus` in src-tauri/src/updater.rs. */
export interface UpdateStatus {
  current: string
  available?: string | null
  notes?: string | null
  unsupported?: string | null
}

/** First check shortly after launch, then every six hours while the app stays open. */
export const FIRST_UPDATE_CHECK_MS = 10_000
export const UPDATE_CHECK_INTERVAL_MS = 6 * 60 * 60 * 1000

/** The version to offer, unless there is none or the person dismissed that version. */
export function offeredUpdate(status: UpdateStatus | null, dismissed: string | null): string | null {
  if (!status || status.unsupported || !status.available) return null
  return status.available === dismissed ? null : status.available
}
