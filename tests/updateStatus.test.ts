import { expect, test } from 'bun:test'
import { offeredUpdate } from '../src/updateStatus'

test('offers a newer version unless it was dismissed or updates are unsupported', () => {
  expect(offeredUpdate(null, null)).toBe(null)
  expect(offeredUpdate({ current: '0.2.0', available: null }, null)).toBe(null)
  expect(offeredUpdate({ current: '0.2.0', available: '0.3.0' }, null)).toBe('0.3.0')
  expect(offeredUpdate({ current: '0.2.0', available: '0.3.0' }, '0.3.0')).toBe(null)
  expect(offeredUpdate({ current: '0.2.0', available: '0.3.1' }, '0.3.0')).toBe('0.3.1')
  expect(offeredUpdate({ current: '0.2.0', available: '0.3.0', unsupported: 'package install' }, null)).toBe(null)
})
