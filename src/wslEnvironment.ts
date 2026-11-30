export type WslEnvironment = { mode: 'managed' } | { mode: 'existing'; distro: string; user: string | null }
export interface WslEnvironmentStatus {
  selection: WslEnvironment | null
  distributions: string[]
  warning: string | null
}
export const WSL_SELECTION_REQUIRED = 'WSL_SELECTION_REQUIRED: '
export function sameWslEnvironment(a: WslEnvironment | null, b: WslEnvironment) {
  return a?.mode === b.mode && (a.mode === 'managed' || b.mode === 'managed' || (a.distro === b.distro && (a.user ?? '') === (b.user ?? '')))
}
export function environmentChoice(mode: 'managed' | 'existing', distro: string, user: string): WslEnvironment {
  return mode === 'managed' ? { mode } : { mode, distro, user: user.trim() || null }
}
