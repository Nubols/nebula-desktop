import { expect, test } from 'bun:test'
import { createTerminalResizeQueue, type TerminalSize } from '../src/components/workspace/terminalResizeQueue'

test('reopening at the initial PTY dimensions causes no native resize', async () => {
  let count = 0
  const queue = createTerminalResizeQueue(async () => { count++ }, error => { throw error }, { cols: 80, rows: 24 })
  queue.resize({ cols: 80, rows: 24 })
  await Promise.resolve()
  expect(count).toBe(0)
  queue.resize({ cols: 100, rows: 30 })
  await Promise.resolve()
  expect(count).toBe(1)
})

test('slow native resize completes before the latest size is sent', async () => {
  const sent: TerminalSize[] = []
  let complete!: () => void
  const first = new Promise<void>(resolve => { complete = resolve })
  const queue = createTerminalResizeQueue(async size => {
    sent.push(size)
    if (sent.length === 1) await first
  }, error => { throw error })
  queue.resize({ cols: 80, rows: 24 })
  queue.resize({ cols: 60, rows: 20 })
  queue.resize({ cols: 100, rows: 30 })
  expect(sent).toEqual([{ cols: 80, rows: 24 }])
  complete()
  await first
  await Promise.resolve()
  expect(sent).toEqual([{ cols: 80, rows: 24 }, { cols: 100, rows: 30 }])
})

test('unchanged dimensions do not trigger another shell redraw', async () => {
  let count = 0
  const queue = createTerminalResizeQueue(async () => { count++ }, error => { throw error })
  queue.resize({ cols: 80, rows: 24 })
  await Promise.resolve()
  queue.resize({ cols: 80, rows: 24 })
  await Promise.resolve()
  expect(count).toBe(1)
})

test('closing a terminal discards pending resize requests', async () => {
  let count = 0
  let complete!: () => void
  const first = new Promise<void>(resolve => { complete = resolve })
  const queue = createTerminalResizeQueue(async () => { count++; await first }, error => { throw error })
  queue.resize({ cols: 80, rows: 24 })
  queue.resize({ cols: 100, rows: 30 })
  queue.dispose()
  complete()
  await first
  await Promise.resolve()
  queue.resize({ cols: 120, rows: 40 })
  expect(count).toBe(1)
})
