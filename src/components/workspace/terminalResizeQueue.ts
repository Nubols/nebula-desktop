export interface TerminalSize { cols: number; rows: number }

// IPC promises can complete out of order. Keep one resize in flight and
// coalesce intermediate sizes so the native PTY always ends at the latest size.
export function createTerminalResizeQueue(send: (size: TerminalSize) => Promise<unknown>, onError: (error: unknown) => void, initialSize?: TerminalSize) {
  let pending: TerminalSize | null = null
  let previous: TerminalSize | null = initialSize ?? null
  let running = false
  let disposed = false
  const flush = async () => {
    running = true
    while (pending && !disposed) {
      const size = pending
      pending = null
      if (previous?.cols === size.cols && previous.rows === size.rows) continue
      try { await send(size); previous = size }
      catch (error) { if (!disposed) onError(error) }
    }
    running = false
  }
  return {
    resize(size: TerminalSize) {
      if (disposed) return
      pending = size
      if (!running) void flush()
    },
    dispose() { disposed = true; pending = null },
  }
}
