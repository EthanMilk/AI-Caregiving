// Keep the bundled theme editor's device state current after a wake/reconnect.
// Hardware details are refreshed on reconnection; ordinary polls only list tools.
const timers = new Map();

export function startDevicePolling(check, isBusy, needsHardwareRefresh) {
  if (timers.has(check)) return;
  const timer = setInterval(() => {
    if (document.hidden || isBusy()) return;
    Promise.resolve(check(needsHardwareRefresh())).catch(() => {});
  }, 5000);
  timers.set(check, timer);
}

export function stopDevicePolling(check) {
  clearInterval(timers.get(check));
  timers.delete(check);
}
