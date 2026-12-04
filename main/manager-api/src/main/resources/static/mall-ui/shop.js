import {
  esc,
  action,
  link,
  cover,
  image,
  price,
  pts,
  money,
  modes,
  select,
  bar,
  note,
  empty,
  truth,
  key,
  safeUrl
} from './common.js'
function cards(c, items, firstPage = false) {
  return items
    .map((p, index) => {
      const o = p.offers.find((x) => x.stock > 0) || p.offers[0] || {}
      return (
        '<button type="button" class="product" data-action="go" data-value="product|' +
        esc(p.id) +
        '">' +
        image(c, p.cover, p.title, '', firstPage && index < 3) +
        '<span class="product-info"><strong>' +
        esc(p.title) +
        '</strong><span class="tags"><span class="tag">' +
        esc(p.details.age || '全年龄') +
        '</span><span class="tag ' +
        esc(o.mode) +
        '">' +
        esc(modes[o.mode] || '查看商品') +
        '</span>' +
        (p.offers.some((x) => Number(x.stock) > 0) ? '' : '<span class="tag">补货中</span>') +
        '</span><span class="price">' +
        esc(price(o)) +
        '</span></span></button>'
      )
    })
    .join('')
}
function begin(c, items, fromCart) {
  c.state.selected = items
  c.state.fromCart = fromCart
  c.state.checkoutKey = key()
  c.state.coupon = ''
  c.state.orderNote = ''
  return c.go('checkout')
}
export { begin }
function banner(c, row, index, total) {
  const d = row.data
  return (
    image(c, d.image, '', '', true) +
    '<h2>' +
    esc(row.title) +
    '</h2>' +
    action('target', esc(d.action || '查看活动'), d.target, 'primary') +
    '<div class="dots">' +
    Array.from({ length: total }, (_, i) =>
      action(
        'slide',
        '',
        i,
        'dot ' + (i === index ? 'current' : ''),
        'aria-label="展示第 ' + (i + 1) + ' 项活动"'
      )
    ).join('') +
    '</div>'
  )
}
function target(c, v) {
  const i = v.indexOf(':'),
    type = v.slice(0, i),
    id = v.slice(i + 1)
  if (type === 'category') {
    c.state.filter.category = id
    return c.refresh()
  }
  if (type === 'topic' || type === 'product') return c.go(type, id)
  const url = safeUrl(v)
  if (url) window.open(url, '_blank', 'noopener,noreferrer')
}
async function home(c, favorites) {
  const h = c.state.home,
    f = c.state.filter,
    categoryView = c.view === 'categories'
  let page = 1,
    slide = 0
  const initial =
    c.view === 'home' &&
    f.category === (h.catalogCategory || '') &&
    !f.q &&
    !f.mode &&
    h.catalogSort === f.sort &&
    Array.isArray(h.firstProducts)
  let rows = initial ? h.firstProducts : await c.get('/products', Object.assign({}, f, { page, favorites }))
  if (!c.alive()) return
  c.api('/visit', 'POST', {}).catch(() => {})
  const active = h.banners.slice(0, 5),
    cats = h.categories
  const tabs = [['', '全部']].concat(
    cats.map((x) => [x.id, [x.data.icon, x.title].filter(Boolean).join(' ')])
  )
  const hero = active.length
    ? '<div class="hero" data-hero>' + banner(c, active[0], 0, active.length) + '</div>'
    : '<div class="hero"><h2>知识好物</h2></div>'
  const wallet =
    '<aside class="balance"><h2>可用积分</h2><div class="line"><strong class="balance-number"><span class="coin" aria-hidden="true">★</span> ' +
    Number(h.wallet.available).toLocaleString('zh-CN') +
    '</strong>' +
    link('wallet', '积分明细 ›', '', 'quiet') +
    '</div>' +
    (h.wallet.expiring > 0 ? '<p class="notice">' + pts(h.wallet.expiring) + ' 将在 7 天内到期</p>' : '') +
    '<div class="quick">' +
    action('shelf', '▤ 我的书架', '', 'active') +
    link('orders', '我的订单') +
    '</div></aside>'
  const filters =
    '<div class="line catalog-head"><div class="line-start"><h2>' +
    (favorites ? '收藏的商品' : categoryView ? '分类商品' : h.catalogTitle || '为你推荐') +
    '</h2><div class="filters">' +
    (categoryView
      ? ''
      : tabs.map(([v, t]) => action('category', esc(t), v, f.category === v ? 'active' : '')).join('')) +
    '</div></div><div class="actions"><select data-change="mode" aria-label="按购买方式筛选">' +
    [
      ['', '全部方式'],
      ['REDEEM', '积分专区'],
      ['POINTS', '纯积分'],
      ['MIXED', '积分＋现金'],
      ['CASH', '纯现金']
    ]
      .map(
        (o) =>
          '<option value="' + o[0] + '" ' + (f.mode === o[0] ? 'selected' : '') + '>' + o[1] + '</option>'
      )
      .join('') +
    '</select><select data-change="sort" aria-label="商品排序">' +
    [
      ['rank', '精选推荐'],
      ['new', '新品推荐'],
      ['sales', '热销排行'],
      ['price', '价格升序']
    ]
      .map(
        (o) =>
          '<option value="' + o[0] + '" ' + (f.sort === o[0] ? 'selected' : '') + '>' + o[1] + '</option>'
      )
      .join('') +
    '</select></div></div>'
  const footer =
    '<nav aria-label="我的商城" class="footer-links actions">' +
    link('favorites', '我的收藏') +
    link('after', '我的售后') +
    link('messages', '消息' + (h.unread ? ' · ' + h.unread : '')) +
    link('help', '帮助与客服') +
    (h.permissions.length && !c.opts.app ? link('admin', '商城运营') : '') +
    '</nav>'
  const sections =
    '<nav aria-label="商城专区" class="mall-sections">' +
    link('categories', '全部分类') +
    action('zone', '积分兑换', 'redeem') +
    h.recommend
      .filter((row) => ['new', 'sales'].includes(row.data.placement))
      .map((row) => action('placement', esc(row.title), row.id))
      .join('') +
    '</nav>'
  const left = categoryView
    ? '<nav aria-label="商品分类" class="category-sidebar">' +
      tabs.map(([v, t]) => action('category', esc(t), v, f.category === v ? 'active' : '')).join('') +
      '</nav>'
    : ''
  c.paint(
    favorites ? '我的收藏' : categoryView ? '商品分类' : '积分商城',
    (favorites || categoryView ? '' : '<div class="hero-grid">' + hero + wallet + '</div>' + sections) +
      (categoryView ? '<div class="category-layout">' + left + '<section>' : '') +
      filters +
      '<div class="product-grid" data-grid>' +
      cards(c, rows, true) +
      '</div><div data-more>' +
      (!rows.length
        ? empty('这里暂时没有符合条件的商品')
        : rows.length === 24
          ? action('more', '加载更多')
          : '') +
      '</div>' +
      (categoryView ? '</section></div>' : '') +
      footer,
    '<div class="actions"><form class="search" data-form="search"><input type="search" name="q" aria-label="搜索商品" placeholder="搜索商品" value="' +
      esc(f.q) +
      '"><button type="submit">搜索</button></form>' +
      link('cart', '购物车') +
      '</div>'
  )
  const apply = (k, v) => {
    f[k] = v
    return c.refresh()
  }
  c.form('search', (o) => apply('q', o.q.trim()))
  c.on('category', (v) => {
    const cat = cats.find((x) => x.id === v)
    return cat && cat.data.target ? target(c, cat.data.target) : apply('category', v)
  })
  c.on('zone', (v) => {
    Object.assign(f, {
      q: '',
      category: '',
      mode: v === 'redeem' ? 'REDEEM' : '',
      sort: v === 'redeem' ? 'rank' : v
    })
    return c.go('categories')
  })
  c.on('placement', (id) => {
    const section = h.recommend.find((row) => row.id === id)
    if (!section) return
    Object.assign(f, {
      q: '',
      category: section.data.category || '',
      mode: '',
      sort: section.data.sort || section.data.placement
    })
    return c.go('categories')
  })
  c.change('sort', (el) => apply('sort', el.value))
  c.change('mode', (el) => apply('mode', el.value))
  c.on('target', (v) => target(c, v))
  function show(i) {
    if (!c.alive() || !active.length) return
    slide = i % active.length
    const el = c.root.querySelector('[data-hero]')
    if (el) el.innerHTML = banner(c, active[slide], slide, active.length)
  }
  let tick = 0
  c.on('slide', (v) => {
    tick = 0
    show(Number(v))
  })
  if (
    !favorites &&
    !categoryView &&
    active.length > 1 &&
    !window.matchMedia('(prefers-reduced-motion: reduce)').matches
  )
    c.timer(() => {
      const el = c.root.querySelector('[data-hero]')
      if (document.hidden || el.contains(document.activeElement) || el.matches(':hover')) return
      if (++tick >= Number(active[slide].data.seconds || 5)) {
        tick = 0
        show(slide + 1)
      }
    }, 1000)
  const grid = c.root.querySelector('[data-grid]')
  function masonry() {
    if (!grid || !c.alive()) return
    grid.classList.add('waterfall')
    Array.from(grid.children).forEach((el) => {
      const height = Array.from(el.children).reduce((sum, v) => sum + v.getBoundingClientRect().height, 2)
      el.style.gridRowEnd = 'span ' + Math.ceil((height + 12) / 4)
    })
  }
  masonry()
  grid.addEventListener('load', masonry, true)
  window.addEventListener('resize', masonry)
  c.dispose(() => {
    grid.removeEventListener('load', masonry, true)
    window.removeEventListener('resize', masonry)
  })
  let fetching = false
  const more = async () => {
    if (fetching || rows.length !== 24) return
    fetching = true
    try {
      const next = await c.get('/products', Object.assign({}, f, { page: page + 1, favorites }))
      if (!c.alive()) return
      page++
      rows = next
      c.root.querySelector('[data-grid]').insertAdjacentHTML('beforeend', cards(c, rows))
      masonry()
      if (rows.length < 24) c.root.querySelector('[data-more]').textContent = ''
    } finally {
      fetching = false
    }
  }
  c.on('more', more)
  if (rows.length === 24 && 'IntersectionObserver' in window) {
    const observer = new IntersectionObserver((x) => {
      if (x[0].isIntersecting) more().catch((e) => c.notice(e.message))
    })
    observer.observe(c.root.querySelector('[data-more]'))
    c.dispose(() => observer.disconnect())
  }
  let touchY = 0
  const start = (e) => {
    touchY = window.scrollY < 3 ? e.touches[0].clientY : 0
  }
  const finish = (e) => {
    if (touchY && e.changedTouches[0].clientY - touchY > 96) c.refresh()
    touchY = 0
  }
  c.root.addEventListener('touchstart', start, { passive: true })
  c.root.addEventListener('touchend', finish)
  c.dispose(() => {
    c.root.removeEventListener('touchstart', start)
    c.root.removeEventListener('touchend', finish)
  })
}
async function product(c) {
  const p = await c.get('/products/' + encodeURIComponent(c.id), { detail: true }),
    h = c.state.home,
    related = p.related
  h.wallet = p.wallet
  let mode = p.offers.find((o) => o.stock > 0 && o.points <= h.wallet.available) || p.offers[0],
    photo = p.cover,
    qty = 1
  function show() {
    const enough = mode && mode.stock >= qty && mode.points * qty <= h.wallet.available
    const hint = !mode
      ? '暂无可选方式'
      : mode.stock < qty
        ? '当前库存不足'
        : mode.points * qty > h.wallet.available
          ? '还差 ' + pts(mode.points * qty - h.wallet.available)
          : ''
    const albums = [p.cover].concat(p.details.gallery || [])
    c.paint(
      '商品详情',
      '<section class="panel two-col"><div>' +
        image(c, photo, p.title, 'detail-img') +
        (albums.length > 1
          ? '<div class="actions thumbnail-strip">' +
            albums.map((x, i) => action('photo', image(c, x, '第 ' + (i + 1) + ' 张', 'thumb'), i)).join('') +
            '</div>'
          : '') +
        '</div><div class="stack"><h2>' +
        esc(p.title) +
        '</h2><p>' +
        esc(p.details.age || '') +
        ' · ' +
        esc(p.details.spec || '') +
        '</p>' +
        note('原价 ' + money(p.original_cents) + ' · 虚拟商品，购买后可在订单详情中打开') +
        '<h3>选择购买方式</h3><div class="actions">' +
        p.offers.map((o) => action('mode', esc(modes[o.mode]), o.mode, mode === o ? 'active' : '')).join('') +
        '</div><div class="price">' +
        (mode ? esc(price(mode)) : '暂无报价') +
        '</div>' +
        (mode
          ? note(
              mode.mode === 'MIXED'
                ? '积分抵现 ' + money(Math.max(0, p.original_cents - mode.cents))
                : mode.mode === 'POINTS'
                  ? '积分全额兑换'
                  : '直接购买'
            )
          : '') +
        (mode ? note('可用库存 ' + mode.stock + ' 件') : '') +
        '<label>数量 <input data-change="qty" type="number" min="1" max="99" value="' +
        qty +
        '"></label>' +
        (hint ? '<p class="notice">' + esc(hint) + '</p>' : '') +
        '<div class="actions">' +
        action(
          'buy',
          mode && mode.mode === 'POINTS' ? '立即兑换' : '立即购买',
          '',
          'primary',
          enough ? '' : 'disabled'
        ) +
        action('add', '加入购物车', '', '', enough ? '' : 'disabled') +
        '</div><div class="actions">' +
        action('fav', p.favorite ? '已收藏' : '收藏商品') +
        action('share', '分享') +
        '</div></div></section>' +
        '<section class="panel stack">' +
        bar('图文介绍') +
        '<p>' +
        esc(p.details.description) +
        '</p></section><section class="panel stack">' +
        bar('家长评价') +
        (p.reviews.length
          ? p.reviews.map((r) => '<p>' + '★'.repeat(r.stars) + '　' + esc(r.body) + '</p>').join('')
          : note('暂无评价')) +
        '</section>' +
        (related.length ? bar('相关推荐') + '<div class="product-grid">' + cards(c, related) + '</div>' : ''),
      link('cart', '购物车')
    )
  }
  show()
  c.on('mode', (m) => {
    mode = p.offers.find((o) => o.mode === m)
    show()
  })
  c.change('qty', (el) => {
    qty = Math.max(1, Math.min(99, Number(el.value) || 1))
    show()
  })
  let startX = 0
  const touchStart = (e) => {
    startX = e.target.matches('.detail-img') ? e.touches[0].clientX : 0
  }
  const touchEnd = (e) => {
    if (!startX) return
    const dx = e.changedTouches[0].clientX - startX
    startX = 0
    if (Math.abs(dx) < 45) return
    const photos = [p.cover].concat(p.details.gallery || [])
    photo = photos[(photos.indexOf(photo) + (dx < 0 ? 1 : -1) + photos.length) % photos.length]
    show()
  }
  c.root.addEventListener('touchstart', touchStart, { passive: true })
  c.root.addEventListener('touchend', touchEnd)
  c.dispose(() => {
    c.root.removeEventListener('touchstart', touchStart)
    c.root.removeEventListener('touchend', touchEnd)
  })
  c.on('photo', (i) => {
    photo = [p.cover].concat(p.details.gallery || [])[Number(i)]
    show()
  })
  c.on('buy', () => begin(c, [{ product: p.id, mode: mode.mode, qty }], false))
  c.on('add', async () => {
    const cart = await c.api('/cart')
    const found = cart.find((x) => x.product === p.id && x.mode === mode.mode)
    const count = qty + (found ? found.qty : 0)
    if (count > mode.stock || count > 99) throw Error('加入后将超过可购数量')
    await c.api('/cart', 'POST', { product: p.id, mode: mode.mode, qty: count })
    c.notice('已加入购物车')
  })
  c.on('fav', async () => {
    await c.api('/products/' + p.id + '/favorite', 'POST', { enabled: !p.favorite })
    p.favorite = !p.favorite
    show()
  })
  c.on('share', async () => {
    const url = new URL(location.href)
    if (c.opts.app) {
      const portal = c.state.home.webEntry || location.origin + '/'
      const link = new URL(portal)
      link.hash = '/mall?view=product&id=' + encodeURIComponent(p.id)
      return shareLink(link.href, p.title)
    }
    return shareLink(url.href, p.title)
  })
  async function shareLink(href, title) {
    if (navigator.share) return navigator.share({ title, url: href })
    if (navigator.clipboard) {
      await navigator.clipboard.writeText(href)
      c.notice('已复制商品链接')
    } else window.prompt('复制商品链接', href)
  }
}
async function today(c) {
  const children = await c.api('/shelf')
  const child = children.find(row => row.id === (c.id || c.state.childId)) || children[0]
  if (!child) return c.paint('今日学习', empty('请先在家庭管理中建立孩子档案'))
  c.state.childId = child.id
  const day = await c.api('/shelf/' + encodeURIComponent(child.id) + '/today-learning')
  const tasks = day.tasks || []
  c.paint('今日学习', '<div class="actions">' + children.map(row =>
    link('today', row.nickname, row.id, row.id === child.id ? 'active' : '')).join('') + '</div>' +
    '<section class="panel"><h2>今日任务</h2>' + (tasks.map(task =>
      '<p>' + esc(task.title) + ' · ' + esc(task.minutes) + ' 分钟</p>').join('') || note('暂无今日任务')) +
    '</section>' + link('shelf', '我的书架', child.id, 'primary'))
}
async function shelf(c) {
  const children = await c.api('/shelf')
  const id = c.id || c.state.childId || (children[0] || {}).id
  if (!id) {
    c.paint('我的书架', empty('请先在学习中心为孩子建立学习档案'))
    return
  }
  c.state.childId = id
  const result = await c.api('/shelf/' + encodeURIComponent(id))
  const books = Array.isArray(result) ? result : result.books || []
  c.paint(
    '我的书架',
    '<div class="actions">' +
      children.map((x) => link('shelf', x.nickname, x.id, x.id === id ? 'active' : '')).join('') +
      '</div>' +
      link('home', '去积分商城选书', '', 'primary') +
      books
        .map(
          (b) =>
            '<section class="panel line"><div><h3>' +
            esc(b.title) +
            '</h3>' +
            note(b.author || '') +
            '</div>' +
            link('reader', '继续阅读', id + '~' + b.id) +
            '</section>'
        )
        .join('') +
      (!books.length ? empty('当前孩子还没有书籍') : '')
  )
}
async function reader(c) {
  const ids = c.id.split('~'),
    path = '/shelf/' + ids.map(encodeURIComponent).join('/')
  let r = await c.api(path)
  function show() {
    c.paint(
      r.title,
      '<article class="panel stack">' +
        note('第 ' + (r.index + 1) + ' / ' + r.count + ' 段') +
        '<p class="reading">' +
        esc(r.text) +
        '</p><div class="actions">' +
        action('step', '上一段', -1, '', r.index < 1 ? 'disabled' : '') +
        (r.index + 1 < r.count
          ? action('step', '下一段', 1, 'primary')
          : action('done', '标记读完', '', 'primary')) +
        link('shelf', '返回书架', ids[0]) +
        '</div></article>'
    )
  }
  async function save(i, completed) {
    const page = await c.get(path, { index: i })
    const res = await c.api(path, 'POST', {
      index: i,
      revision: r.revision,
      expectedRevision: r.revision,
      ageStage: page.ageStage,
      operationId: key(),
      completed: !!completed
    })
    r = await c.api(path)
    show()
    if (!res.saved) c.notice('阅读进度已更新，已载入最新书签')
  }
  show()
  c.on('step', (d) => save(r.index + Number(d), false))
  c.on('done', () => save(r.index, true))
}
export async function shopScreen(c) {
  if (c.view === 'product') return product(c)
  if (c.view === 'today') return today(c)
  if (c.view === 'shelf') return shelf(c)
  if (c.view === 'reader') return reader(c)
  if (c.view === 'topic') {
    const t = await c.api('/topics/' + encodeURIComponent(c.id))
    const parts = []
    for (const b of t.data.blocks || []) {
      if (b.type === 'image') parts.push(image(c, b.value, '专题图片', 'detail-img'))
      else if (b.type === 'product') {
        try {
          parts.push(cards(c, [await c.api('/products/' + encodeURIComponent(b.value))]))
        } catch (e) {
          continue
        }
      } else parts.push('<p>' + esc(b.value) + '</p>')
    }
    c.paint(t.title, '<article class="panel stack">' + parts.join('') + '</article>')
    return
  }
  return home(c, c.view === 'favorites')
}
