import { getServiceUrl } from '../api';
import RequestService from '../httpRequest';
export function petRequest(path, method = 'GET', data = {}) {
  return new Promise((resolve, reject) => RequestService.sendRequest()
    .url(`${getServiceUrl()}/pet${path}`).method(method).data(data)
    .success(res => res.data?.code === 0 ? resolve(res.data.data) : reject(new Error(res.data?.msg || '宠物请求未完成')))
    .fail(res => reject(new Error(res?.data?.msg || '请检查权限和输入')))
    .networkFail(() => reject(new Error('连接未完成，请刷新确认操作结果，避免重复提交'))).send());
}
