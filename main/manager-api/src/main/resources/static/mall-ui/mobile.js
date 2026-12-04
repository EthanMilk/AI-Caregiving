import { mountMall } from './app.js'
const root = document.getElementById('mall'),
  base = new URL('../', location.href).pathname.replace(/\/$/, '')
let application
function route() {
  const p = new URLSearchParams(location.hash.slice(1))
  return { view: p.get('view') || 'today', id: p.get('id') || '' }
}
async function start() {
  const params = new URLSearchParams(location.hash.slice(1)),
    ticket = params.get('ticket')
  if (ticket) {
    const next = route()
    history.replaceState(null, '', location.pathname + '#' + new URLSearchParams(next).toString())
    sessionStorage.removeItem('mall-session')
    const res = await fetch(base + '/mall/mobile-exchange', {
      method: 'POST',
      credentials: 'omit',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ticket })
    })
    const data = await res.json()
    if (data.code !== 0) throw Error(data.msg || '商城登录已过期')
    sessionStorage.setItem('mall-session', data.data)
  }
  if (!sessionStorage.getItem('mall-session')) throw Error('请从家长 APP 的「学习中心」进入。')
  application = mountMall(root, {
    app: true,
    base,
    token: () => sessionStorage.getItem('mall-session'),
    initial: route(),
    route: (view, id) => {
      location.hash = new URLSearchParams({ view, id }).toString()
    },
    login: () => sessionStorage.removeItem('mall-session')
  })
  window.addEventListener('hashchange', () => application.open(route()))
}
start().catch((e) => {
  root.className = 'xm-mall'
  root.textContent = e.message || '商城暂时无法打开，请返回 APP 重试。'
})
