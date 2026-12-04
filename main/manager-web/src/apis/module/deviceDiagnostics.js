import { getServiceUrl } from '../api';
import RequestService from '../httpRequest';

export function getDeviceVoiceConfig(agentId) {
  const path = `/device/agent/${encodeURIComponent(agentId)}/voice-config`;
  return new Promise((resolve, reject) => {
    const unavailable = () => reject(new Error('Device voice configuration unavailable'));
    RequestService.sendRequest().url(`${getServiceUrl()}${path}`).method('GET')
      .success(({ data }) => data?.code === 0 && Array.isArray(data.data?.devices)
        ? resolve(data.data) : unavailable())
      .fail(unavailable).networkFail(unavailable).send();
  });
}

export function getDeviceDiagnostics(mac, childId = '') {
  const path = childId
    ? `/monitor/children/${encodeURIComponent(childId)}/devices/${encodeURIComponent(mac)}/diagnostics`
    : `/device/diagnostics/${encodeURIComponent(mac)}`;
  return new Promise((resolve, reject) => {
    RequestService.sendRequest().url(`${getServiceUrl()}${path}`).method('GET')
      .success(res => res.data?.code === 0 ? resolve(res.data.data) : reject(new Error('暂时无法读取诊断，请检查设备归属与服务状态')))
      .fail(() => reject(new Error('暂时无法读取诊断，请检查设备归属与服务状态')))
      .networkFail(() => reject(new Error('诊断服务暂不可达，当前连接状态无法确认'))).send();
  });
}

export function getDeviceHardwareStatus(mac) {
  const path = `/device/diagnostics/${encodeURIComponent(mac)}/hardware`;
  return new Promise((resolve, reject) => {
    const unavailable = () => reject(new Error('暂时无法读取设备硬件状态'));
    RequestService.sendRequest().url(`${getServiceUrl()}${path}`).method('GET')
      .success(res => res.data?.code === 0 ? resolve(res.data.data) : unavailable())
      .fail(unavailable).networkFail(unavailable).send();
  });
}
