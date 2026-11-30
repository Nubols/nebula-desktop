import { expect, test } from 'bun:test'
import { claudeAuthorizationUrl, createClaudeLinkReader } from '../src/components/workspace/claudeSetupLinks'

test('only official Claude authorization URLs can launch a browser', () => {
  expect(claudeAuthorizationUrl('https://claude.ai/oauth/authorize?state=fixture')).toBeTruthy()
  for (const url of ['http://claude.ai/oauth/authorize', 'https://claude.ai.evil.example/oauth/authorize', 'https://claude.ai/install.sh', 'file:///tmp/code', 'https://user@claude.ai/oauth/authorize'])
    expect(claudeAuthorizationUrl(url)).toBeNull()
})

test('split ANSI output yields one complete URL, with no transcript storage', () => {
  const links: string[] = []
  const read = createClaudeLinkReader(url => links.push(url))
  const send = (text: string) => read(new TextEncoder().encode(text))
  send('\x1b[32mhttps://claude.ai/oauth/author')
  expect(links).toEqual([])
  send('ize?state=fixture\x1b[0m\r\n')
  send('https://claude.ai/oauth/authorize?state=fixture\n')
  send('https://evil.example/oauth/authorize\n')
  expect(links).toEqual(['https://claude.ai/oauth/authorize?state=fixture'])
})
