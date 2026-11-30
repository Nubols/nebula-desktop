import { expect, test } from 'bun:test'
import { isWslMissing } from '../src/wslStatus'

test('only the host WSL_MISSING error opens WSL setup', () => {
  expect(isWslMissing('WSL_MISSING: Nebula runs its agent in WSL 2, which is not installed yet.')).toBe(true)
  expect(isWslMissing('Nebula exited before its API was ready')).toBe(false)
  expect(isWslMissing(undefined)).toBe(false)
})
