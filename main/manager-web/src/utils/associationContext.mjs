export const contextFields = ['familyId', 'childId', 'agentId', 'deviceId', 'deviceMac'];

export function normalizeContext(value = {}) {
  return Object.fromEntries(contextFields.map(key => {
    const raw = typeof value[key] === 'string' ? value[key].trim().slice(0, 160) : '';
    return [key, key === 'deviceMac' ? (/^(?:[0-9a-f]{2}:){5}[0-9a-f]{2}$/i.test(raw) ? raw.toLowerCase() : '') : raw];
  }));
}

export function mergeContext(previous = {}, changes = {}) {
  const base = normalizeContext(previous);
  const familyChanged = 'familyId' in changes && changes.familyId !== base.familyId;
  const childChanged = 'childId' in changes && changes.childId !== base.childId;
  const sameAgent = !!base.agentId && changes.agentId === base.agentId;
  const agentChanged = 'agentId' in changes && changes.agentId !== base.agentId;
  if (familyChanged && !('childId' in changes)) base.childId = '';
  if ((familyChanged || childChanged) && !sameAgent) Object.assign(base, { agentId: '', deviceId: '', deviceMac: '' });
  if (agentChanged) {
    if (!('familyId' in changes)) base.familyId = '';
    if (!('childId' in changes)) base.childId = '';
    Object.assign(base, { deviceId: '', deviceMac: '' });
  }
  if ('deviceMac' in changes && changes.deviceMac !== base.deviceMac && !('deviceId' in changes)) base.deviceId = '';
  if ('deviceId' in changes && changes.deviceId !== base.deviceId && !('deviceMac' in changes)) base.deviceMac = '';
  return normalizeContext({ ...base, ...changes });
}

export function requestedContext(store, query = {}) {
  const explicit = Object.fromEntries(contextFields.filter(key => Object.prototype.hasOwnProperty.call(query, key)).map(key => [key, query[key]]));
  return mergeContext(store?.state?.deviceContext || {}, explicit);
}

export function rememberContext(store, changes) {
  if (store) store.commit('setDeviceContext', changes);
}

export function contextQuery(store, changes = {}) {
  return Object.fromEntries(Object.entries(mergeContext(store?.state?.deviceContext || {}, changes)).filter(([, value]) => value));
}

export function contextStorageKey(user = {}) {
  if (!user) return '';
  const actor = user.id != null ? String(user.id) : user.username;
  return actor ? 'xiaozhi:device-context:v1:' + actor : '';
}

// Resolve only through families returned by the authenticated API. Route values
// select a view; they never establish membership, ownership, or a device binding.
export async function resolveFamilyContext(families, selection, loadFamily) {
  const wanted = normalizeContext(selection);
  const candidates = wanted.familyId ? families.filter(f => f.id === wanted.familyId) : families;
  let first = null;
  for (const summary of candidates) {
    const family = await loadFamily(summary.id);
    if (!first) first = family;
    const children = family.children || [];
    const child = children.find(c => (!wanted.childId || c.id === wanted.childId) && (!wanted.agentId || c.agentId === wanted.agentId));
    if (child) return { family, childId: child.id, unresolved: false };
    if (!wanted.childId && !wanted.agentId) return { family, childId: '', unresolved: false };
  }
  return { family: first, childId: '', unresolved: !!(wanted.childId || wanted.agentId || wanted.familyId) };
}

export function resolveDevice(devices, selection) {
  const wanted = normalizeContext(selection);
  if (wanted.deviceMac || wanted.deviceId) {
    return devices.find(d => (!wanted.deviceMac || (d.macAddress || d.deviceId || '').toLowerCase() === wanted.deviceMac) && (!wanted.deviceId || d.id === wanted.deviceId)) || null;
  }
  return devices.length === 1 ? devices[0] : null;
}

// Child-bound agents have one active device. Historical devices remain visible
// for diagnostics, but must not remain the active learning/device selection.
export function preferredBoundDevice(devices, selection) {
  const primary = devices.filter(device => device.bindingState === 'PRIMARY');
  return primary.length === 1 ? primary[0] : resolveDevice(devices, selection);
}
