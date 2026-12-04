import { getServiceUrl } from '../api';
import RequestService from '../httpRequest';
import { associationRequest } from './associations';

export function getWorkspaceDevices() {
  return associationRequest('/device/child-contexts');
}

function setupPath(id) {
  return '/device/' + encodeURIComponent(id) + '/child-first-setup';
}

export function getChildSetup(id) {
  return associationRequest(setupPath(id));
}

export function assignDeviceChild(id, input) {
  return new Promise((resolve, reject) => {
    RequestService.sendRequest().url(getServiceUrl() + setupPath(id)).method('PUT').data(input)
      .success(({ data }) => data?.code === 0 ? resolve(data.data) : reject(new Error(data?.msg || '设置未完成')))
      .fail(res => reject(new Error(res?.data?.msg || '无法设置这台设备')))
      .networkFail(() => reject(new Error('连接中断，请刷新状态确认设置结果'))).send();
  });
}
