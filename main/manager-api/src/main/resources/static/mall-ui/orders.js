import {
  esc,
  action,
  link,
  image,
  price,
  pts,
  money,
  modes,
  states,
  ledgerNames,
  stamp,
  bar,
  note,
  empty,
  truth,
  key,
  field,
  area,
  select,
  form,
  table,
  contentUrl,
  safeUrl
} from './common.js'
import { begin } from './shop.js'
const ident = (row) => row.product + ':' + row.mode
const cost = (p, n) => [p ? pts(p) : '', n ? money(n) : ''].filter(Boolean).join(' ＋ ') || '¥0.00'
const lineItem = (c, i) =>
  '<div class="line-start">' +
  image(c, i.cover, i.title, 'thumb') +
  '<div class="grow"><strong>' +
  esc(i.title) +
  '</strong>' +
  note((modes[i.mode] || '') + ' · ' + price(i) + ' × ' + i.qty) +
  '</div></div>'
function receipt(q) {
  return (
    '<div class="receipt"><span>优惠前现金金额</span><strong>' +
    money(Number(q.cash) + Number(q.discount)) +
    '</strong><span>活动优惠</span><strong>− ' +
    money(q.discount) +
    '</strong><span>使用积分</span><strong>' +
    pts(q.points) +
    '</strong><span>实付现金</span><strong>' +
    money(q.cash) +
    '</strong></div>'
  )
}
async function cart(c) {
  let rows = await c.api('/cart')
  let selected =
    c.state.cartSelection === null
      ? rows.filter((i) => truth(i.enabled) && i.stock >= i.qty).map(ident)
      : c.state.cartSelection.filter((id) => rows.some((i) => ident(i) === id))
  const chosen = () =>
    rows
      .filter((i) => selected.includes(ident(i)))
      .map((i) => ({ product: i.product, mode: i.mode, qty: i.qty }))
  async function show() {
    c.state.cartSelection = selected
    let q = null,
      error = ''
    if (chosen().length) {
      try {
        q = await c.api('/quote', 'POST', { items: chosen() })
      } catch (e) {
        error = e.message
      }
    }
    c.paint(
      '购物车',
      rows.length
        ? '<div class="actions">' +
            action('all', '全选') +
            action('invert', '反选') +
            '</div>' +
            rows
              .map(
                (i) =>
                  '<div class="panel line"><label class="checkline"><input type="checkbox" data-change="sel" value="' +
                  esc(ident(i)) +
                  '" ' +
                  (selected.includes(ident(i)) ? 'checked' : '') +
                  ' aria-label="选择' +
                  esc(i.title) +
                  '">' +
                  image(c, i.cover, i.title, 'thumb') +
                  '</label><div class="grow"><strong>' +
                  esc(i.title) +
                  '</strong>' +
                  note(modes[i.mode] + ' · ' + price(i) + (i.stock < i.qty ? ' · 库存不足' : '')) +
                  '</div><label>数量 <input type="number" data-change="qty" data-id="' +
                  esc(ident(i)) +
                  '" min="1" max="99" value="' +
                  i.qty +
                  '"></label>' +
                  action('remove', '移除', ident(i)) +
                  '</div>'
              )
              .join('') +
            '<section class="panel sticky stack">' +
            (q
              ? receipt(q) + (q.gap ? note('距下一档优惠还差 ' + money(q.gap)) : '')
              : note(error || '请先勾选商品')) +
            action('order', '去结算', '', 'primary', q ? '' : 'disabled') +
            '</section>'
        : empty('购物车里还没有商品') + link('home', '去选商品', '', 'primary')
    )
  }
  await show()
  c.change('sel', (el) => {
    selected = el.checked ? selected.concat(el.value) : selected.filter((i) => i !== el.value)
    return show()
  })
  c.on('all', () => {
    selected = rows.filter((i) => truth(i.enabled) && i.stock >= i.qty).map(ident)
    return show()
  })
  c.on('invert', () => {
    selected = rows
      .filter((i) => truth(i.enabled) && i.stock >= i.qty && !selected.includes(ident(i)))
      .map(ident)
    return show()
  })
  async function update(id, qty) {
    const row = rows.find((i) => ident(i) === id)
    await c.api('/cart', 'POST', { product: row.product, mode: row.mode, qty })
    return c.refresh()
  }
  c.change('qty', (el) => update(el.dataset.id, Number(el.value)))
  c.on('remove', (id) => update(id, 0))
  c.on('order', () => begin(c, chosen(), true))
}
async function checkout(c) {
  const st = c.state,
    items = st.selected
  if (!items.length) {
    c.paint('确认订单', empty('请选择商品后结算') + link('cart', '打开购物车'))
    return
  }
  const [q, details] = await Promise.all([
    c.api('/quote', 'POST', { items, coupon: st.coupon }),
    Promise.all(items.map((i) => c.api('/products/' + encodeURIComponent(i.product))))
  ])
  const children = q.books ? await c.api('/shelf') : []
  const preferred = st.childId || c.opts.childId?.()
  const child = children.find((row) => row.id === preferred) || (children.length === 1 ? children[0] : null)
  st.childId = child?.id || ''
  const childPicker = q.books
    ? '<label>选择阅读的孩子<select data-change="book-child"><option value="">请选择孩子</option>' +
      children.map((row) => '<option value="' + esc(row.id) + '"' + (row.id === st.childId ? ' selected' : '') +
        '>' + esc(row.nickname) + '</option>').join('') +
      '</select></label>' + (children.length ? '' : note('请先在学习中心建立孩子的学习档案'))
    : ''
  const enough = q.points <= st.home.wallet.available
  c.paint(
    '确认订单',
    '<div class="two-col"><div><section class="panel stack">' +
      bar('商品明细') +
      childPicker +
      items
        .map((i, n) => {
          const p = details[n],
            o = p.offers.find((x) => x.mode === i.mode) || {}
          return lineItem(c, Object.assign({}, p, o, { qty: i.qty }))
        })
        .join('') +
      '</section></div><section class="panel stack">' +
      bar('费用明细') +
      receipt(q) +
      form('coupon', field('优惠码（选填）', 'coupon', st.coupon || ''), '应用优惠') +
      area('订单备注（选填）', 'note', st.orderNote || '', 'maxlength="250" data-change="note"') +
      (!enough ? '<p class="notice">还差 ' + pts(q.points - st.home.wallet.available) + '</p>' : '') +
      action(
        'submit',
        q.cash ? '确认并支付 ' + money(q.cash) : '确认兑换 ' + pts(q.points),
        '',
        'primary',
        enough && (!q.books || st.childId) ? '' : 'disabled'
      ) +
      '</section></div>'
  )
  c.change('book-child', (el) => {
    st.childId = el.value
    const submit = c.root.querySelector('[data-action="submit"]')
    if (submit) submit.disabled = !enough || !st.childId
  })
  c.change('note', (el) => {
    st.orderNote = el.value
  })
  c.form('coupon', (d) => {
    st.coupon = d.coupon
    return c.refresh()
  })
  c.on('submit', async () => {
    c.notice('正在提交订单，请稍候…')
    const order = await c.api('/orders', 'POST', {
      items,
      cash: q.cash,
      points: q.points,
      ...(q.books ? { childId: st.childId } : {}),
      coupon: st.coupon,
      note: st.orderNote,
      fromCart: st.fromCart,
      request: st.checkoutKey
    })
    st.selected = []
    st.cartSelection = null
    return c.go('order', order)
  })
}
async function list(c) {
  const page = Math.max(1, c.state.orderPage || 1),
    state = c.view === 'after' ? 'AFTER' : c.id
  const rows = await c.get('/orders', { state, page })
  c.paint(
    c.view === 'after' ? '我的售后' : '我的订单',
    '<div class="filters">' +
      [['', '全部']]
        .concat(['PENDING', 'COMPLETE', 'AFTER', 'REFUNDED', 'CANCELLED'].map((v) => [v, states[v]]))
        .map(([v, t]) => action('filter', esc(t), v, v === state ? 'active' : ''))
        .join('') +
      '</div>' +
      (rows.length
        ? rows
            .map(
              (o) =>
                '<section class="panel stack">' +
                bar(states[o.status] || o.status, note(stamp(o.created_at))) +
                o.items
                  .map(
                    (i) =>
                      '<div class="line-start">' +
                      image(c, i.cover, i.title, 'thumb') +
                      '<strong>' +
                      esc(i.title) +
                      ' × ' +
                      i.qty +
                      '</strong></div>'
                  )
                  .join('') +
                '<div class="line"><b>' +
                esc(cost(o.points, o.cents)) +
                '</b>' +
                link('order', '订单详情', o.id) +
                '</div></section>'
            )
            .join('')
        : empty('当前没有此类订单')) +
      '<div class="actions">' +
      (page > 1 ? action('page', '上一页', page - 1) : '') +
      (rows.length === 30 ? action('page', '下一页', page + 1) : '') +
      '</div>'
  )
  c.on('page', (v) => {
    c.state.orderPage = Number(v)
    return c.refresh()
  })
  c.on('filter', (v) => {
    c.state.orderPage = 1
    return c.go('orders', v)
  })
}
async function detail(c) {
  let o = await c.api('/orders/' + encodeURIComponent(c.id)),
    payment = null,
    panel = '',
    timer = false
  const base = '/orders/' + encodeURIComponent(c.id)
  const st = c.state
  const digitalOrder = o.items.length > 0 && o.items.every((i) => i.kind === 'DIGITAL')
  function show() {
    const paid = ['PAID', 'SHIPPED', 'COMPLETE'].includes(o.status)
    const open = paid && o.after.every((a) => ['DENIED', 'DONE'].includes(a.status))
    const pending = o.status === 'PENDING'
    const done = o.status === 'COMPLETE'
    let controls = ''
    if (pending && o.payable !== false && digitalOrder) {
      controls +=
        note('付款截止 ' + stamp(o.expires_at)) +
        '<div class="actions">' +
        ['WECHAT', 'ALIPAY']
          .map((k, i) =>
            action(
              'pay',
              ['微信支付', '支付宝支付'][i],
              k,
              'primary',
              st.home.channels[k] && (!o.channel || o.channel === k) ? '' : 'disabled'
            )
          )
          .join('') +
        action('cancel', '取消订单') +
        '</div>'
      if (!st.home.channels.WECHAT && !st.home.channels.ALIPAY)
        controls += note('现金支付渠道暂未开通。你可在有效期内从本订单继续付款。')
    } else if (pending) {
      controls += note('此订单已停止付款，可取消订单释放预留积分。') + action('cancel', '取消订单')
    }
    if (open) controls += action('apply', '申请售后')
    if (done && digitalOrder) controls += action('again', '再次购买')
    const eligible = o.items.filter((i) => !i.stars)
    if (done && eligible.length) controls += action('review', '发表评价')
    const history = [
      ['下单', o.created_at],
      ['付款', o.paid_at],
      ['完成', o.completed_at],
      ['关闭', o.closed_at]
    ].filter((x) => x[1])
    let forms = ''
    if (panel === 'apply')
      forms =
        (digitalOrder ? note('已交付的虚拟商品可因质量问题申请退款。') : '') +
        form(
          'after',
          area(digitalOrder ? '请描述内容质量问题' : '退款原因', 'reason', '', 'required maxlength="250"') +
            (digitalOrder ? '' : '<label><input type="checkbox" name="quality"> 商品存在质量问题</label>') +
            (o.cents
              ? field(
                  '申请退回现金（元）',
                  'cash',
                  (
                    (o.cents -
                      o.after.filter((x) => x.status === 'DONE').reduce((n, x) => n + x.cash_cents, 0)) /
                    100
                  ).toFixed(2),
                  'number',
                  'min="0.01" step=".01"'
                )
              : field(
                  '申请返还积分',
                  'points',
                  o.points - o.after.filter((x) => x.status === 'DONE').reduce((n, x) => n + x.points, 0),
                  'number',
                  'min="1"'
                )),
          '提交申请'
        )
    if (panel === 'review')
      forms = form(
        'review',
        select(
          '选择商品',
          'item',
          eligible.map((i) => [i.id, i.title])
        ) +
          select('评分', 'stars', [
            [5, '五星'],
            [4, '四星'],
            [3, '三星'],
            [2, '二星'],
            [1, '一星']
          ]) +
          area('评价', 'body', '', 'required maxlength="500"'),
        '提交评价'
      )
    c.paint(
      '订单详情',
      '<div class="two-col"><div><section class="panel stack">' +
        bar(states[o.status] || o.status) +
        note('订单编号 ' + o.id) +
        o.items
          .map((i) => {
            const item = lineItem(c, i)
            if (!paid || i.kind !== 'DIGITAL') return item
            if (i.book_version_id && i.reading_child_id)
              return item + link('reader', '去孩子书架阅读', i.reading_child_id + '~' + i.book_version_id)
            const url = i.delivery && contentUrl(c, i.delivery)
            return item + (url
              ? '<a href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">打开已购内容</a>'
              : '')
          })
          .join('') +
        '<div class="actions">' +
        controls +
        link('help', '联系客服') +
        '</div>' +
        forms +
        (payment && payment.qr
          ? '<img class="qr" alt="支付二维码" src="' +
            esc(payment.qr) +
            '">' +
            note('使用所选支付应用扫码，支付结果会自动更新。')
          : '') +
        '</section>' +
        (o.after.length
          ? '<section class="panel stack">' +
            bar('售后进度') +
            o.after
              .map(
                (a) =>
                  '<div><strong>' +
                  esc(states[a.status] || a.status) +
                  '</strong><p>' +
                  esc(a.reason) +
                  ' · ' +
                  esc(cost(a.points, a.cash_cents)) +
                  '</p>' +
                  note(a.decision || '') +
                  '</div>'
              )
              .join('') +
            '</section>'
          : '') +
        '</div><div><section class="panel stack">' +
        bar('支付明细') +
        receipt({ cash: o.cents, points: o.points, discount: o.discount_cents }) +
        (o.note ? note('备注　' + o.note) : '') +
        '</section><section class="panel stack">' +
        bar('订单时间') +
        history.map((x) => note(x[0] + '　' + stamp(x[1]))).join('') +
        '</section></div></div>',
      link('orders', '我的订单')
    )
  }
  show()
  c.on('pay', async (channel) => {
    payment = await c.api(base + '/pay', 'POST', {
      channel,
      app: !!c.opts.app,
      mobile: !!c.opts.app || /Android|iPhone/i.test(navigator.userAgent)
    })
    if (payment.url && safeUrl(payment.url)) {
      location.assign(payment.url)
      return
    }
    show()
  })
  c.on('cancel', async () => {
    if (!window.confirm('取消订单并释放预留积分和库存？')) return
    await c.api(base + '/cancel', 'POST', {})
    return c.refresh()
  })
  c.on('apply', () => {
    panel = 'apply'
    show()
  })
  c.on('review', () => {
    panel = 'review'
    show()
  })
  c.on('again', () =>
    begin(
      c,
      o.items.map((i) => ({ product: i.product_id, mode: i.mode, qty: i.qty })),
      false
    )
  )
  c.form('after', async (d) => {
    await c.api(
      base + '/after',
      'POST',
      Object.assign(d, {
        kind: 'REFUND',
        quality: digitalOrder || !!d.quality,
        cash: Math.round(Number(d.cash || 0) * 100),
        points: Number(d.points || 0)
      })
    )
    return c.refresh()
  })
  c.form('review', async (d) => {
    await c.api(base + '/review', 'POST', d)
    return c.refresh()
  })
  if (o.status === 'PENDING')
    c.timer(async () => {
      if (timer || document.hidden || !c.alive()) return
      timer = true
      try {
        const next = await c.api(base)
        if (c.alive() && next.status !== o.status) {
          o = next
          payment = null
          show()
        }
      } catch (e) {
      } finally {
        timer = false
      }
    }, 2500)
}
async function wallet(c) {
  const page = Math.max(1, Number(c.id) || 1),
    v = await c.get('/wallet', { page }),
    o = v.overview,
    r = o.rule
  c.paint(
    '我的积分',
    '<section class="panel stack">' +
      bar('可用积分') +
      '<strong class="balance-number"><span class="coin">★</span> ' +
      Number(o.available).toLocaleString('zh-CN') +
      '</strong><p>累计获得 ' +
      pts(o.earned) +
      '　·　冻结 ' +
      pts(o.held) +
      '</p>' +
      (o.expiring ? '<p class="notice">' + pts(o.expiring) + ' 将在 7 天内到期</p>' : '') +
      '</section>' +
      '<section class="panel stack">' +
      bar('积分明细') +
      (v.ledger.length
        ? table(
            ['时间', '来源', '变化'],
            v.ledger.map((i) => [
              esc(stamp(i.created_at)),
              esc(i.note || ledgerNames[i.kind]),
              esc((i.delta > 0 ? '+' : '') + i.delta)
            ])
          )
        : empty('积分到账后会在这里显示')) +
      '<div class="actions">' +
      (page > 1 ? link('wallet', '上一页', page - 1) : '') +
      (v.ledger.length === 40 ? link('wallet', '下一页', page + 1) : '') +
      '</div></section><section class="panel stack">' +
      bar('积分规则') +
      note(
        '家长登录 ' +
          r.login +
          ' 分，查看监测 ' +
          r.monitor +
          ' 分，完成学习任务 ' +
          r.lesson +
          ' 分，机器人互动 ' +
          r.interaction +
          ' 分，成长里程碑 ' +
          r.milestone +
          ' 分。每日奖励上限 ' +
          r.dailyCap +
          ' 分。'
      ) +
      note(
        '孩子的成长奖励计入家庭创建者账号。积分到账后 ' +
          r.months +
          ' 个月有效，到期前 7 天提醒。积分仅限本商城消费，不可提现或转赠。退款按原有效期返还，已到期批次会同时记录到期扣除。'
      ) +
      '</section>'
  )
}
async function help(c) {
  const h = await c.api('/help')
  c.paint(
    '帮助与客服',
    '<section class="panel stack">' +
      h.help.map((t) => bar(t.title) + note(t.data.body || '')).join('') +
      '</section><section class="panel stack">' +
      bar('联系订单客服') +
      form('ask', area('请描述问题，可附订单号', 'question', '', 'required maxlength="500"'), '提交咨询') +
      h.tickets
        .map((t) => '<div><b>' + esc(t.question) + '</b>' + note(t.answer || '等待客服回复') + '</div>')
        .join('') +
      '</section>'
  )
  c.form('ask', async (d) => {
    await c.api('/help', 'POST', d)
    return c.refresh()
  })
}
export async function orderScreen(c) {
  switch (c.view) {
    case 'cart':
      return cart(c)
    case 'checkout':
      return checkout(c)
    case 'after':
    case 'orders':
      return list(c)
    case 'order':
      return detail(c)
    case 'wallet':
      return wallet(c)
    case 'help':
      return help(c)
    case 'messages': {
      const rows = await c.api('/messages')
      c.paint(
        '商城消息',
        '<section class="panel stack">' +
          (rows.length
            ? rows
                .map((r) => '<div><b>' + esc(r.body) + '</b>' + note(stamp(r.created_at)) + '</div>')
                .join('')
            : empty('暂时没有商城消息')) +
          '</section>'
      )
      if (rows.some((r) => !truth(r.is_read))) await c.api('/messages/read', 'POST', {})
      return
    }
    default:
      c.paint('积分商城', link('home', '返回首页'))
  }
}
