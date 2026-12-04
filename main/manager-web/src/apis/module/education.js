import { getServiceUrl } from '../api';
import RequestService from '../httpRequest';

export function educationRequest(path, method = 'GET', data = {}) {
  return new Promise((resolve, reject) => {
    RequestService.sendRequest().url(`${getServiceUrl()}/education${path}`).method(method).data(data)
      .success(res => res.data?.code === 0 ? resolve(res.data.data) : reject(new Error(res.data?.msg || '学习请求未完成')))
      .fail(res => reject(new Error(res?.data?.msg || '请检查权限与输入')))
      .networkFail(() => reject(new Error('连接未完成，请刷新确认本次操作结果'))).send();
  });
}

export async function importEducationBook(child, file, rights, { title, author } = {}) {
  const data = new FormData(); data.append('file', file); data.append('rightsConfirmed', String(rights));
  if (title) data.append('title', title);
  if (author) data.append('author', author);
  let token;
  try { token = JSON.parse(localStorage.getItem('token') || 'null')?.token; } catch (_) { /* expired local session */ }
  if (!token) throw new Error('请重新登录后导入');
  const response = await fetch(`${getServiceUrl()}/education/children/${encodeURIComponent(child)}/books/import`, {
    method: 'POST', headers: { Authorization: `Bearer ${token}` }, body: data
  });
  const body = await response.json();
  if (!response.ok || body.code !== 0) throw new Error(body.msg || '导入未完成');
  return body.data;
}
