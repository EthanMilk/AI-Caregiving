const allowed = new Set(['current','3-5','6-9','10-13','14-17','18-20','UNCLASSIFIED']);
function key(store, child) {
  const user = store?.state?.userInfo;
  return child && (user?.id || user?.username) ? `xiaozhi:age-stage:v1:${user.id || user.username}:${child}` : '';
}
export function requestedAgeStage(store, child) {
  try { const value = sessionStorage.getItem(key(store, child)); return allowed.has(value) ? value : 'current'; }
  catch { return 'current'; }
}
export function rememberAgeStage(store, child, stage) {
  const id = key(store, child);
  if (id && allowed.has(stage)) try { sessionStorage.setItem(id, stage); } catch { /* Optional view preference. */ }
}
export function ageStagePath(path, stage = 'current') {
  return path + (path.includes('?') ? '&' : '?') + 'ageStage=' + encodeURIComponent(allowed.has(stage) ? stage : 'current');
}
