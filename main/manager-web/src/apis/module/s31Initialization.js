import { getServiceUrl } from '../api';
import RequestService from '../httpRequest';

export function initialization(id, action, name) {
  const base = `${getServiceUrl()}/device/${encodeURIComponent(id)}/initialization`;
  return new Promise((resolve, reject) => {
    const request = RequestService.sendRequest()
      .url(base + (action ? '/' + action : ''))
      .method(action === 'name' ? 'PUT' : action === 'verify' ? 'POST' : 'GET');
    if (action === 'name') request.data({ petName: name });
    request.success(({ data }) => {
      if (data && data.code === 0 && data.data) resolve(data.data);
      else reject(new Error(data && data.msg));
    }).fail(reject).networkFail(reject).send();
  });
}
