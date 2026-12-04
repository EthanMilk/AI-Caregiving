import { getServiceUrl } from '../api';
import RequestService from '../httpRequest';

// Mutations are never retried implicitly: invite acceptance and publication are explicit actions.
export function monitorRequest(path, method = 'GET', data = {}) {
  return new Promise((resolve, reject) => {
    const request = RequestService.sendRequest()
    if (method === 'POST' && path.endsWith('/plans/dialog')) request.timeout(135000)
    request.url(`${getServiceUrl()}/monitor${path}`).method(method).data(data)
      .success(res => {
        const body = res.data;
        if (body && body.code === 0) resolve(body.data);
        else reject(new Error(body?.msg || '请求未完成，请稍后重试'));
      })
      .fail(error => reject(new Error(error?.data?.msg || error?.msg || '操作未完成，请检查权限或输入')))
      .networkFail(() => reject(new Error('连接失败，请检查网络；本次操作结果请刷新确认')))
      .send();
  });
}
