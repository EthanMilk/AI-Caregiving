/** @typedef {{ ssid: string, legacySsid: string, bssid: string }} S31Hotspot */

/** @param {string} scene @returns {S31Hotspot | null} */
export function s31HotspotFromScene(scene) {
  let decoded
  try {
    decoded = decodeURIComponent(scene)
  }
  catch {
    return null
  }
  const match = /^s31_([0-9a-f]{12})$/.exec(decoded)
  if (!match)
    return null
  const mac = match[1]
  if (mac === '000000000000' || (Number.parseInt(mac.slice(0, 2), 16) & 1))
    return null
  const bssid = mac.replace(/(..)(?=.)/g, '$1:')
  return { bssid, ssid: 'Yyin', legacySsid: `Xiaozhi-${mac.slice(-4).toUpperCase()}` }
}

/** @param {S31Hotspot} target @param {{ SSID?: string, BSSID?: string }} [wifi] */
export function matchesS31Hotspot(target, wifi) {
  return !!wifi && (wifi.SSID === target.ssid || wifi.SSID === target.legacySsid) && wifi.BSSID?.toLowerCase() === target.bssid
}

/** @param {string} [value] */
export function s31OtaUrl(value) {
  const configured = value?.trim().toLowerCase() || ''
  const expected = /^https:\/\/((?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63})\/xiaozhi\/ota\/$/
  return configured.length <= 255 && expected.test(configured) ? configured : null
}
