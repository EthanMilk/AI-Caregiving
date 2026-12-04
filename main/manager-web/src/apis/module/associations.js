import { getServiceUrl } from '../api';
import RequestService from '../httpRequest';

export function associationRequest(path) {
  return new Promise((resolve, reject) => {
    RequestService.sendRequest().url(`${getServiceUrl()}${path}`).method('GET')
      .success(res => res.data?.code === 0 ? resolve(res.data.data) : reject(new Error(res.data?.msg || '关联信息暂不可用')))
      .fail(res => reject(new Error(res?.data?.msg || '无权查看此关联')))
      .networkFail(() => reject(new Error('关联信息加载失败，请稍后刷新'))).send();
  });
}
