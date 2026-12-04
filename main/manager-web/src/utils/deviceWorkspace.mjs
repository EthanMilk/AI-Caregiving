import { contextFields, normalizeContext } from './associationContext.mjs';

export function requestedWorkspaceDevice(store, query = {}) {
  const saved = normalizeContext(store?.state?.deviceContext || {});
  const route = normalizeContext(query);
  if (route.deviceId || route.deviceMac) {
    const sameDevice = (!route.deviceId || route.deviceId === saved.deviceId) &&
      (!route.deviceMac || route.deviceMac === saved.deviceMac);
    return {
      ...route,
      agentId: route.agentId || (sameDevice ? saved.agentId : ''),
      childId: route.childId || (sameDevice ? saved.childId : ''),
      familyId: route.familyId || (sameDevice ? saved.familyId : '')
    };
  }
  if (route.agentId && route.agentId !== saved.agentId) return normalizeContext({ agentId: route.agentId });
  return saved;
}

function deviceMatches(device, wanted) {
  return (!wanted.deviceId || device.id === wanted.deviceId) &&
    (!wanted.deviceMac || device.macAddress?.toLowerCase() === wanted.deviceMac) &&
    (!wanted.agentId || device.agentId === wanted.agentId);
}

export function selectWorkspaceDevice(devices, wanted) {
  if (wanted.deviceId || wanted.deviceMac) {
    const match = devices.find(device => deviceMatches(device, wanted));
    if (match) return match;
    // A completed migration changes the hardware while keeping the original child and agent.
    if (wanted.agentId && wanted.childId) {
      return devices.find(device => device.agentId === wanted.agentId && device.childId === wanted.childId &&
        (!wanted.familyId || device.familyId === wanted.familyId)) || null;
    }
    return null;
  }
  const choices = wanted.agentId ? devices.filter(device => device.agentId === wanted.agentId) : devices;
  if (choices.length === 1) return choices[0];
  const assigned = choices.filter(device => device.childId);
  return assigned.length === 1 ? assigned[0] : null;
}

export function sameWorkspaceDevice(current, wanted) {
  if (wanted.deviceId || wanted.deviceMac) return !!current && deviceMatches(current, wanted);
  return wanted.agentId ? current?.agentId === wanted.agentId : !current;
}

export function workspaceDeviceContext(device) {
  return normalizeContext(device ? { ...device, deviceId: device.id, deviceMac: device.macAddress } : {});
}

export function deviceWorkspaceQuery(query, device) {
  const result = { ...query };
  for (const field of contextFields) delete result[field];
  for (const [key, value] of Object.entries(workspaceDeviceContext(device))) if (value) result[key] = value;
  return result;
}

export function deviceSetupLocation(device) {
  return { path: '/device-management', query: deviceWorkspaceQuery({ childSetup: '1' }, device) };
}
