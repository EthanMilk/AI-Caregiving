import assert from 'node:assert/strict'
import { test } from 'node:test'
import { matchesS31Hotspot, s31HotspotFromScene, s31OtaUrl } from './s31-provisioning.mjs'

test('a WeChat scene selects a full hardware BSSID and its display SSID', () => {
  const target = s31HotspotFromScene('s31_02000001323a')
  assert.deepEqual(target, { ssid: 'Yyin', legacySsid: 'Xiaozhi-323A', bssid: '02:00:00:01:32:3a' })
  assert(matchesS31Hotspot(target, { SSID: 'Yyin', BSSID: target.bssid }))
  assert(!matchesS31Hotspot(target, { SSID: 'Yyin', BSSID: '02:00:00:11:32:3a' }))
  assert(matchesS31Hotspot(target, { SSID: 'Xiaozhi-323A', BSSID: '02:00:00:01:32:3A' }))
  assert(!matchesS31Hotspot(target, { SSID: 'Xiaozhi-323A', BSSID: '02:00:00:11:32:3A' }))
  assert(!matchesS31Hotspot(target, { SSID: 'Xiaozhi-323A' }))
  assert(!matchesS31Hotspot(target, { SSID: 'Unrelated', BSSID: '02:00:00:01:32:3A' }))
})

test('invalid codes and arbitrary service URLs do not open a setup flow', () => {
  for (const code of ['', '%', 's31_ffffffffffff', 's31_000000000000', 's31_1234', 'ota=https://example.test'])
    assert.equal(s31HotspotFromScene(code), null)
  const expected = 'https://s31.example.test/xiaozhi/ota/'
  assert.equal(s31OtaUrl(expected), expected)
  for (const url of [undefined, 'http://s31.example.test/xiaozhi/ota/', 'https://192.168.0.200/xiaozhi/ota/',
    'https://u@host.example.test/xiaozhi/ota/', 'https://s31.example.test/xiaozhi/ota/?t=x'])
    assert.equal(s31OtaUrl(url), null)
})
