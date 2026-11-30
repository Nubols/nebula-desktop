/** Startup errors from the Windows host that mean WSL itself is missing (see wsl_setup.rs). */
export const WSL_MISSING_PREFIX = 'WSL_MISSING: '

export function isWslMissing(error: string | undefined): boolean {
  return Boolean(error?.startsWith(WSL_MISSING_PREFIX))
}
