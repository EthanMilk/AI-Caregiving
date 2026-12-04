import { esc, link, action, query, data, key } from './common.js'
import { shopScreen } from './shop.js'
import { orderScreen } from './orders.js'
import { staffScreen } from './admin.js'

export function mountMall(root, opts) {
  const base = String(opts.base || '').replace(/\/$/, '')
  const state = {
    filter: { q: '', category: '', sort: 'rank', mode: '' },
    selected: [],
    cartSelection: null,
    checkoutKey: key(),
    clock: null
  }
  let generation = 0,
    dead = false,
    busy = false,
    current = {},
    actions = {},
    forms = {},
    changes = {},
    timers = [],
    cleanup = []
  root.classList.add('xm-mall')
  async function api(path, method = 'GET', body) {
    const token = opts.token()
    if (!token) {
      if (opts.login) opts.login()
      throw Error('请登录后进入商城')
    }
    const params = {
      method,
      headers: { Authorization: 'Bearer ' + token },
      cache: 'no-store',
      credentials: 'omit'
    }
    if (body instanceof FormData) params.body = body
    else if (body !== undefined) {
      params.headers['Content-Type'] = 'application/json'
      params.body = JSON.stringify(body)
    }
    const response = await fetch(base + '/mall' + path, params)
    if (response.status === 401) {
      if (opts.login) opts.login()
      throw Error('登录已过期')
    }
    const result = await response.json()
    if (result.code === 401) {
      if (opts.login) opts.login()
      throw Error('登录已过期')
    }
    if (!response.ok || result.code !== 0) throw Error(result.msg || '请求失败，请重试')
    return result.data
  }
  function end() {
    timers.forEach(clearInterval)
    timers = []
    cleanup.forEach((fn) => fn())
    cleanup = []
  }
  function go(view, id = '') {
    if (current.view === view && String(current.id || '') === String(id || '')) return open(current)
    return opts.route(view, String(id || ''))
  }
  function announce(msg) {
    const slot = root.querySelector('[data-notice]')
    if (slot) {
      slot.textContent = msg
      slot.hidden = !msg
      if (msg) slot.scrollIntoView({ block: 'nearest' })
    }
  }
  async function open(route) {
    generation++
    const gen = generation
    end()
    const view = String(route.view || 'home'),
      id = String(route.id || '')
    current = { view, id }
    busy = false
    const pageActions = {},
      pageForms = {},
      pageChanges = {}
    actions = pageActions
    forms = pageForms
    changes = pageChanges
    root.innerHTML = '<div class="mall-wrap"><p class="muted" role="status">正在打开商城…</p></div>'
    function paint(title, html, head = '') {
      if (dead || generation !== gen) return
      const back = opts.app && (view === 'shelf' || view === 'home')
        ? link(view === 'shelf' ? 'today' : 'shelf', view === 'shelf' ? '‹ 今日学习' : '‹ 我的书架', state.childId || '', 'quiet back')
        : (['home', 'today', 'reader'].includes(view) ? '' : link('home', '‹ 商城首页', '', 'quiet back'))
      const expires =
        (view === 'home' || view === 'wallet') &&
        state.home &&
        Number(state.home.wallet.expiring) > 0 &&
        !state.expiryDismissed
      const expiry = expires
        ? '<aside class="expiry-pop" role="alert" aria-label="积分到期提醒"><strong>' +
          Number(state.home.wallet.expiring).toLocaleString('zh-CN') +
          ' 积分将在 7 天内到期</strong>' +
          link('wallet', '查看明细') +
          action('hide-expiry', '知道了') +
          '</aside>'
        : ''
      root.innerHTML =
        '<div class="mall-wrap">' +
        back +
        '<div class="titlebar line"><h1>' +
        esc(title) +
        '</h1>' +
        head +
        '</div><div role="status" class="status-msg" data-notice hidden></div>' +
        expiry +
        html +
        '</div>'
    }
    const ctx = {
      root,
      base,
      state,
      view,
      id,
      api,
      go,
      paint,
      opts,
      notice: announce,
      refresh: () => open(current),
      alive: () => !dead && gen === generation,
      on: (k, v) => {
        pageActions[k] = v
      },
      form: (k, v) => {
        pageForms[k] = v
      },
      change: (k, v) => {
        pageChanges[k] = v
      },
      timer: (fn, ms) => {
        if (gen === generation) timers.push(setInterval(fn, ms))
      },
      dispose: (fn) => {
        if (gen === generation) cleanup.push(fn)
      },
      get: (path, values) => api(path + '?' + query(values))
    }
    ctx.on('go', (v) => {
      const [target, ...rest] = v.split('|')
      return go(target, rest.join('|'))
    })
    ctx.on('shelf', () => (opts.shelf ? opts.shelf() : go('shelf', state.childId)))
    ctx.on('hide-expiry', () => {
      state.expiryDismissed = true
      const el = root.querySelector('.expiry-pop')
      if (el) el.remove()
    })
    ctx.on('retry', () => open(current))
    try {
      if ((!state.home || view === 'home') && !['today', 'shelf', 'reader'].includes(view)) {
        const initialHome = view === 'home' && opts.initialHome && opts.initialHome(opts.token())
        state.home =
          (initialHome && (await initialHome)) || (await api(view === 'home' ? '/home?catalogPage=true' : '/home'))
      }
      if (!ctx.alive()) return
      if (state.home && !state.sortChosen) {
        state.filter.sort = state.home.catalogSort || 'rank'
        state.filter.category = state.home.catalogCategory || ''
        state.sortChosen = true
      }
      if (view === 'admin') await staffScreen(ctx)
      else if (['home', 'categories', 'product', 'favorites', 'topic', 'today', 'shelf', 'reader'].includes(view))
        await shopScreen(ctx)
      else await orderScreen(ctx)
    } catch (err) {
      if (ctx.alive()) {
        paint(
          '积分商城',
          '<section class="panel stack"><p>' +
            esc(err.message || '暂时无法连接商城') +
            '</p>' +
            action('retry', '重新加载') +
            '</section>'
        )
      }
    }
  }
  async function handle(fn, value, event) {
    if (!fn || busy) return
    busy = true
    const g = generation
    try {
      await fn(value, event)
    } catch (err) {
      if (g === generation) announce(err.message || '操作未完成，请重试')
    } finally {
      if (g === generation) busy = false
    }
  }
  const clicked = (e) => {
    const el = e.target.closest('[data-action]')
    if (el && root.contains(el)) handle(actions[el.dataset.action], el.dataset.value || '', e)
  }
  const submitted = (e) => {
    const el = e.target.closest('[data-form]')
    if (el) {
      e.preventDefault()
      handle(forms[el.dataset.form], data(el), e)
    }
  }
  const changed = (e) => {
    const el = e.target
    if (el.dataset.change) handle(changes[el.dataset.change], el, e)
  }
  root.addEventListener('click', clicked)
  root.addEventListener('submit', submitted)
  root.addEventListener('change', changed)
  open(opts.initial || {})
  return {
    open,
    destroy() {
      dead = true
      generation++
      end()
      root.removeEventListener('click', clicked)
      root.removeEventListener('submit', submitted)
      root.removeEventListener('change', changed)
    }
  }
}
