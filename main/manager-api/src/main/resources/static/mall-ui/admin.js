import {
  esc,
  action,
  link,
  bar,
  note,
  empty,
  truth,
  field,
  area,
  select,
  form,
  table,
  csv,
  download,
  stamp,
  money,
  pts,
  modes,
  states,
  ledgerNames,
  key,
  image
} from './common.js'
const areas = [
  ['products', '商品', 'GOODS'],
  ['stock', '库存', 'GOODS'],
  ['CATEGORY', '商品分类', 'GOODS'],
  ['BANNER', '广告轮播', 'CONTENT'],
  ['TOPIC', '专题活动', 'CONTENT'],
  ['PROMO', '营销活动', 'CONTENT'],
  ['RECOMMEND', '推荐配置', 'CONTENT'],
  ['HELP', '帮助内容', 'CONTENT'],
  ['orders', '订单管理', 'ORDERS|SUPPORT|FINANCE'],
  ['after', '售后审核', 'ORDERS|FINANCE'],
  ['support', '客服咨询', 'SUPPORT|ORDERS'],
  ['ledger', '积分流水', 'FINANCE|SYSTEM|SUPPORT'],
  ['RULE', '积分规则', 'SYSTEM'],
  ['finance', '交易对账', 'FINANCE'],
  ['stats', '经营统计', 'FINANCE|CONTENT|SYSTEM'],
  ['ROLE', '岗位权限', 'SYSTEM'],
  ['operators', '运营账号', 'SYSTEM'],
  ['audit', '审计与备份', 'SYSTEM']
]
const permissions = [
  ['GOODS', '商品运营'],
  ['CONTENT', '内容运营'],
  ['ORDERS', '订单处理'],
  ['SUPPORT', '客服调账'],
  ['FINANCE', '财务复核'],
  ['SYSTEM', '系统管理']
]
const check = (label, name, checked = false) =>
  '<label class="checkline"><input type="checkbox" name="' +
  esc(name) +
  '" ' +
  (checked ? 'checked' : '') +
  '> ' +
  esc(label) +
  '</label>'
const integer = (label, name, v = 0, min = 0, max = 1000000) =>
  field(label, name, v, 'number', 'required min="' + min + '" max="' + max + '" step="1"')
const fromDate = () => new Date(Date.now() - 29 * 86400000).toISOString().slice(0, 10)
const today = () => new Date().toISOString().slice(0, 10)
const dates = (d) =>
  field('起始日期', 'start', d.start || fromDate(), 'date', 'required') +
  field('结束日期', 'end', d.end || today(), 'date', 'required')
const permission = (c, p) => p.split('|').some((x) => c.state.home.permissions.includes(x))
function configEditor(c, kind, row) {
  const d = row.data || {},
    heading =
      field('名称', 'title', row.title, 'text', 'required maxlength="120"') +
      integer('排序', 'sort_no', row.sort_no || 0) +
      check('启用', 'enabled', row.enabled === undefined || truth(row.enabled))
  let specific = ''
  if (kind === 'CATEGORY')
    specific = field('分类图标', 'icon', d.icon) + field('自定义跳转（选填）', 'target', d.target)
  if (kind === 'BANNER')
    specific =
      field('图片地址', 'image', d.image || 'art:forest', 'text', 'required') +
      upload('image') +
      field(
        '跳转（product:商品编号 / topic:专题编号 / category:分类编号 / HTTPS）',
        'target',
        d.target,
        'text',
        'required'
      ) +
      field('按钮文字', 'action', d.action || '查看活动') +
      integer('每张展示秒数', 'seconds', d.seconds || 5, 2, 60)
  if (kind === 'PROMO')
    specific =
      select(
        '活动类型',
        'type',
        [
          ['REDUCTION', '满减'],
          ['POINT_DISCOUNT', '限时积分折扣'],
          ['NEWCOMER', '新人专享'],
          ['COUPON', '优惠券']
        ],
        d.type
      ) +
      integer('参加门槛（分，100 分＝1 元）', 'threshold', d.threshold || 0) +
      integer('减免现金（分）', 'amount', d.amount || 0) +
      integer('积分支付比例（%）', 'percent', d.percent || 100, 1, 100) +
      field('优惠码', 'code', d.code) +
      field('限定分类编号（留空为全部）', 'category', d.category) +
      field('限定商品编号（留空为全部）', 'product', d.product)
  if (kind === 'TOPIC')
    specific =
      '<div data-blocks>' +
      (d.blocks && d.blocks.length ? d.blocks : [{ type: 'text', value: '' }]).map(block).join('') +
      '</div>' +
      action('block-add', '＋ 添加内容模块')
  if (['BANNER', 'PROMO', 'TOPIC'].includes(kind))
    specific +=
      field('开始时间', 'start', local(d.start), 'datetime-local') +
      field('结束时间', 'end', local(d.end), 'datetime-local')
  if (kind === 'RULE')
    specific = [
      ['months', '积分有效月数', 12],
      ['login', '家长每日登录', 2],
      ['monitor', '查看监测', 2],
      ['lesson', '完成学习任务', 10],
      ['interaction', '机器人互动', 3],
      ['milestone', '成长里程碑', 20],
      ['dailyCap', '每日奖励积分上限', 100],
      ['maxDailyOrders', '每日下单上限', 30]
    ]
      .map((a) => integer(a[1], a[0], d[a[0]] == null ? a[2] : d[a[0]]))
      .join('')
  if (kind === 'ROLE')
    specific = permissions
      .map((p) => check(p[1], 'perm_' + p[0], (d.permissions || []).includes(p[0])))
      .join('')
  if (kind === 'HELP') specific = area('帮助正文', 'body', d.body, 'required')
  if (kind === 'RECOMMEND')
    specific =
      select(
        '商品排序',
        'sort',
        [
          ['rank', '商品手动排序'],
          ['new', '最新上架'],
          ['sales', '累计销量'],
          ['price', '现金价格']
        ],
        d.sort || 'rank'
      ) +
      select(
        '展示位置',
        'placement',
        [
          ['featured', '首页推荐信息流'],
          ['new', '新品专区'],
          ['sales', '热销专区']
        ],
        d.placement || 'featured'
      ) +
      select(
        '商品范围',
        'category',
        [['', '全部分类']].concat(c.state.home.categories.map((x) => [x.id, x.title])),
        d.category || ''
      )
  return form('config', heading + specific, '保存配置')
}
function local(value) {
  if (!value) return ''
  const d = new Date(value)
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
}
function block(b) {
  return (
    '<div class="panel block-row">' +
    select(
      '模块',
      'blockType',
      [
        ['text', '文本'],
        ['image', '图片链接'],
        ['product', '商品编号']
      ],
      b.type
    ) +
    area('内容', 'blockValue', b.value) +
    '<div class="actions">' +
    action('block-up', '上移') +
    action('block-remove', '移除') +
    '</div></div>'
  )
}
function upload(target) {
  return (
    '<label class="field"><span>从设备上传图片</span><input type="file" accept="image/jpeg,image/png" data-change="upload" data-field="' +
    esc(target) +
    '"></label>'
  )
}
function fileUploads(c) {
  c.change('upload', async (el) => {
    if (!el.files[0]) return
    const f = new FormData()
    f.append('file', el.files[0])
    const url = await c.api('/admin/media', 'POST', f)
    const dest = c.root.querySelector('[name="' + el.dataset.field + '"]')
    if (dest) dest.value = url
    c.notice('图片已上传，请保存配置')
  })
}
async function configs(c, kind, draw) {
  const rows = await c.api('/admin/config/' + kind)
  let current = null
  function show() {
    draw(
      (kind !== 'RULE' ? action('add', '新增配置', '', 'primary') : '') +
        table(
          ['名称', '编号', '状态', '排序', '操作'],
          rows.map((r) => [
            esc(r.title),
            esc(r.id),
            truth(r.enabled) ? '启用' : '停用',
            esc(r.sort_no),
            action('edit', '编辑', r.id) +
              (kind !== 'RULE' ? action('delete', '删除', r.id) : '') +
              (kind === 'TOPIC' ? link('topic', '查看专题', r.id) : '')
          ])
        ) +
        (current
          ? '<div class="panel stack">' +
            bar(current.id ? '编辑配置' : '新增配置') +
            configEditor(c, kind, current) +
            '</div>'
          : '')
    )
  }
  show()
  c.on('add', () => {
    current = { data: {} }
    show()
  })
  c.on('edit', (id) => {
    current = rows.find((r) => r.id === id)
    show()
  })
  c.on('block-add', () =>
    c.root.querySelector('[data-blocks]').insertAdjacentHTML('beforeend', block({ type: 'text', value: '' }))
  )
  c.on('block-remove', (v, e) => e.target.closest('.block-row').remove())
  c.on('block-up', (v, e) => {
    const r = e.target.closest('.block-row')
    if (r.previousElementSibling) r.parentNode.insertBefore(r, r.previousElementSibling)
  })
  c.on('delete', async (id) => {
    if (window.confirm('删除此配置？')) {
      await c.api('/admin/config/' + kind + '/' + id, 'DELETE')
      return c.refresh()
    }
  })
  c.form('config', async (d) => {
    const value = Object.assign({}, d)
    ;['id', 'title', 'sort_no', 'enabled'].forEach((k) => delete value[k])
    for (const k of ['start', 'end']) if (value[k]) value[k] = new Date(value[k]).toISOString()
    if (kind === 'ROLE') value.permissions = permissions.filter((p) => d['perm_' + p[0]]).map((p) => p[0])
    if (kind === 'TOPIC')
      value.blocks = Array.from(c.root.querySelectorAll('.block-row'), (r) => ({
        type: r.querySelector('select').value,
        value: r.querySelector('textarea').value
      }))
    await c.api('/admin/config/' + kind, 'POST', {
      id: current.id || '',
      title: d.title,
      sort_no: Number(d.sort_no),
      enabled: !!d.enabled,
      data: value
    })
    return c.refresh()
  })
  fileUploads(c)
}
async function goods(c, draw) {
  const categories = await c.api('/admin/config/CATEGORY'),
    page = c.state.goodsPage || 1,
    rows = await c.get('/admin/products', { q: c.state.goodsQ || '', page })
  let current = null
  function edit(p) {
    const d = p.details || {},
      os = p.offers || []
    return form(
      'save',
      field('商品名称', 'title', p.title, 'text', 'required') +
        select(
          '分类',
          'category',
          categories.map((x) => [x.id, x.title]),
          p.category
        ) +
        select(
          '交付方式',
          'deliveryMode',
          [
            ['LINK', '购买后打开内容链接'],
            ['BOOK', '设备朗读电子书']
          ],
          d.bookVersion ? 'BOOK' : 'LINK'
        ).replace('<select ', '<select data-change="delivery-mode" ') +
        field('封面图地址', 'cover', p.cover || 'art:fox') +
        upload('cover') +
        area('轮播图片，每行一个地址', 'gallery', (d.gallery || []).join('\n')) +
        field('适龄范围', 'age', d.age) +
        field('规格', 'spec', d.spec) +
        area('商品介绍', 'description', d.description) +
        '<div data-link-editor' + (d.bookVersion ? ' hidden' : '') + '>' +
        field('购买后打开的内容链接', 'delivery', d.delivery, 'text', 'placeholder="上架前填写内容链接"') +
        '</div>' +
        '<fieldset data-book-editor' + (d.bookVersion ? '' : ' hidden') + '><legend>电子书正文</legend>' +
        field('作者', 'bookAuthor', d.bookAuthor || '') +
        '<label>上传 UTF-8 TXT 或无加密 EPUB<input type="file" data-change="book-file" accept=".txt,.epub"></label>' +
        '<input type="hidden" name="bookVersion" value="' + esc(d.bookVersion || '') + '">' +
        '<div role="status" data-book-preview>' + (d.bookVersion ? '当前正文已保存。上传文件可建立新版本。' : '') + '</div></fieldset>' +
        integer('原价（分）', 'original_cents', p.original_cents || 0) +
        integer('推荐排序', 'rank_no', p.rank_no || 0) +
        check('上架商品', 'published', truth(p.published)) +
        Object.keys(modes)
          .map((m) => {
            const o = os.find((x) => x.mode === m) || {}
            return (
              '<fieldset><legend>' +
              esc(modes[m]) +
              '</legend>' +
              check('启用方式', 'use_' + m, truth(o.enabled)) +
              '<div class="line-start">' +
              (m !== 'CASH' ? integer('积分', 'pts_' + m, o.points || 0) : '') +
              (m !== 'POINTS' ? integer('现金（分）', 'cash_' + m, o.cents || 0) : '') +
              integer('可售库存', 'stock_' + m, o.stock || 0) +
              integer('预警阈值', 'warn_' + m, o.warning == null ? 3 : o.warning) +
              '</div></fieldset>'
            )
          })
          .join(''),
      '保存商品'
    )
  }
  function show() {
    draw(
      form('find', field('按标题搜索', 'q', c.state.goodsQ || ''), '搜索') +
        action('add', '新增虚拟商品', '', 'primary') +
        table(
          ['商品', '商品编号', '上架', '操作'],
          rows.map((p) => [
            esc(p.title),
            esc(p.id),
            truth(p.published) ? '在售' : '下架',
            action('edit', '编辑', p.id) + action('remove', '移出目录', p.id)
          ])
        ) +
        (page > 1 ? action('p', '上一页', page - 1) : '') +
        (rows.length === 24 ? action('p', '下一页', page + 1) : '') +
        (current ? '<section class="panel">' + edit(current) + '</section>' : '')
    )
  }
  show()
  c.on('p', (n) => {
    c.state.goodsPage = Number(n)
    return c.refresh()
  })
  c.form('find', (d) => {
    c.state.goodsQ = d.q
    c.state.goodsPage = 1
    return c.refresh()
  })
  c.on('add', () => {
    current = {}
    show()
  })
  c.on('edit', (id) => {
    current = rows.find((x) => x.id === id)
    show()
  })
  c.on('remove', async (id) => {
    if (window.confirm('将该商品移出在售目录？')) {
      await c.api('/admin/products/' + id, 'DELETE')
      return c.refresh()
    }
  })
  c.change('book-file', async (el) => {
    const file = el.files[0]
    if (!file) return
    const editor = el.closest('form')
    const body = new FormData()
    body.set('title', editor.elements.title.value.trim())
    body.set('author', editor.elements.bookAuthor.value.trim())
    if (!body.get('title') || !body.get('author')) throw Error('请先填写商品名称和作者，再选择文件')
    body.set('file', file)
    const preview = editor.querySelector('[data-book-preview]')
    const saveButton = editor.querySelector('button[type="submit"]')
    if (saveButton) saveButton.disabled = true
    try {
      const result = await c.api('/admin/book-versions', 'POST', body)
      editor.elements.bookVersion.value = result.id
      preview.textContent = '共 ' + result.count + ' 段。正文预览：' + result.preview.join('　')
    } finally {
      if (saveButton) saveButton.disabled = false
    }
  })
  c.change('delivery-mode', (el) => {
    const book = el.value === 'BOOK'
    el.form.querySelector('[data-book-editor]').hidden = !book
    el.form.querySelector('[data-link-editor]').hidden = book
  })
  c.form('save', async (d) => {
    if (d.deliveryMode === 'BOOK' && !d.bookVersion) throw Error('请先上传可朗读的正文')
    const offers = Object.keys(modes)
      .filter((m) => d['use_' + m])
      .map((m) => {
        const old = (current.offers || []).find((x) => x.mode === m)
        return {
          mode: m,
          stock: Number(d['stock_' + m]),
          baseStock: old ? old.stock : 0,
          warning: Number(d['warn_' + m]),
          points: Number(d['pts_' + m] || 0),
          cents: Number(d['cash_' + m] || 0)
        }
      })
    await c.api('/admin/products', 'POST', {
      id: current.id || '',
      title: d.title,
      category: d.category,
      kind: 'DIGITAL',
      published: !!d.published,
      cover: d.cover,
      original_cents: d.original_cents,
      rank_no: d.rank_no,
      details: {
        age: d.age,
        spec: d.spec,
        description: d.description,
        delivery: d.deliveryMode === 'BOOK' ? '' : d.delivery,
        bookVersion: d.deliveryMode === 'BOOK' ? d.bookVersion : '',
        bookAuthor: d.deliveryMode === 'BOOK' ? d.bookAuthor : '',
        gallery: d.gallery
          .split('\n')
          .map((v) => v.trim())
          .filter(Boolean)
      },
      offers
    })
    return c.refresh()
  })
  fileUploads(c)
}
async function staffOrders(c, draw) {
  const p = c.state.staffFilter || {},
    v = await c.get('/admin/orders', p)
  let current = null
  function show() {
    draw(
      form(
        'filter',
        field('订单号', 'id', p.id) +
          field('用户登录名', 'account', p.account) +
          select(
            '订单状态',
            'status',
            [['', '全部']].concat(
              ['PENDING', 'COMPLETE', 'CANCELLED', 'REFUNDED'].map((k) => [k, states[k]])
            ),
            p.status
          ) +
          field('开始日期', 'start', p.start, 'date') +
          field('结束日期', 'end', p.end, 'date'),
        '查询'
      ) +
        (permission(c, 'ORDERS|FINANCE') ? action('export', '导出明细 CSV') : '') +
        table(
          ['订单', '状态', '金额', '操作'],
          v.map((o) => [
            esc(o.id),
            esc(states[o.status]),
            esc(pts(o.points) + ' / ' + money(o.cents)),
            action('open', '订单详情', o.id)
          ])
        ) +
        (Number(p.page || 1) > 1 ? action('p', '上一页', Number(p.page) - 1) : '') +
        (v.length === 40 ? action('p', '下一页', Number(p.page || 1) + 1) : '') +
        (current
          ? '<section class="panel stack">' +
            bar('订单详情') +
            note(current.id + '　' + states[current.status]) +
            current.items.map((i) => note(i.title + ' × ' + i.qty)).join('') +
            (permission(c, 'ORDERS')
              ? form('note', area('客服备注', 'note', current.staff_note), '保存备注') +
                (current.status === 'PENDING' ? action('close', '关闭订单') : '')
              : '') +
            '</section>'
          : '')
    )
  }
  show()
  c.form('filter', (d) => {
    c.state.staffFilter = d
    return c.refresh()
  })
  c.on('p', (n) => {
    c.state.staffFilter = Object.assign({}, p, { page: n })
    return c.refresh()
  })
  c.on('open', async (id) => {
    current = await c.api('/admin/orders/' + id)
    show()
  })
  c.on('export', async () => {
    let all = [],
      page = 1,
      rows
    do {
      rows = await c.get('/admin/orders/export', Object.assign({}, p, { page: page++ }))
      all = all.concat(rows)
    } while (rows.length === 5000)
    csv('商城订单.csv', all)
  })
  c.form('note', async (d) => {
    await c.api('/admin/orders/' + current.id + '/update', 'POST', {
      note: d.note
    })
    return c.refresh()
  })
  c.on('close', async () => {
    if (window.confirm('关闭待付款订单？')) {
      await c.api('/admin/orders/' + current.id + '/close', 'POST', {})
      return c.refresh()
    }
  })
}
async function reports(c, draw, finance) {
  const d = c.state.report || { period: 'day', start: fromDate(), end: today() },
    r = await c.get(finance ? '/admin/finance' : '/admin/stats', d)
  const filter = form(
    'period',
    dates(d) +
      (finance
        ? ''
        : select(
            '周期',
            'period',
            [
              ['day', '日'],
              ['week', '周'],
              ['month', '月']
            ],
            d.period
          )),
    '查询'
  )
  if (finance) {
    const billFields =
      select('支付渠道', 'channel', [
        ['WECHAT', '微信支付'],
        ['ALIPAY', '支付宝']
      ]) + field('账单日期', 'day', d.end, 'date', 'required')
    const bills =
      bar('渠道账单') +
      form('billDownload', billFields, '获取渠道原始账单') +
      form(
        'billCompare',
        billFields + field('渠道明细 CSV', 'file', '', 'file', 'accept=".csv,text/csv" required'),
        '核对账单'
      ) +
      '<div data-differences aria-live="polite"></div>'
    c.form('billDownload', async (v) => {
      const r = await c.get('/admin/bills', v)
      if (r.csv) download(v.channel + '-' + v.day + '.csv', r.csv, 'text/csv;charset=utf-8')
      else if (r.url) {
        const a = document.createElement('a')
        a.href = r.url
        a.target = '_blank'
        a.rel = 'noopener noreferrer'
        a.textContent = '下载渠道账单'
        const el = c.root.querySelector('[data-differences]')
        el.textContent = ''
        el.appendChild(a)
      }
    })
    c.form('billCompare', async (v) => {
      const body = new FormData()
      Object.keys(v).forEach((k) => body.append(k, v[k]))
      const r = await c.api('/admin/bills', 'POST', body)
      c.root.querySelector('[data-differences]').innerHTML =
        note('一致 ' + r.matched + ' 笔，差异 ' + r.differences.length + ' 笔') +
        table(
          ['订单或退款单', '商城金额', '渠道金额'],
          r.differences.map((x) => [
            esc(x.id),
            x.local == null ? '无记录' : money(x.local),
            x.channel == null ? '无记录' : money(x.channel)
          ])
        )
    })
    draw(
      filter +
        bills +
        bar('到账交易', action('out', '导出收入流水')) +
        table(
          ['订单号', '渠道', '现金', '积分', '渠道交易号'],
          r.received.map((x) => [
            esc(x.id),
            esc(x.channel || '积分兑换'),
            money(x.cents),
            pts(x.points),
            esc(x.trade_id)
          ])
        ) +
        bar('现金退款', action('returns', '导出退款流水')) +
        table(
          ['退款单', '订单号', '金额', '状态'],
          r.returned.map((x) => [
            esc(x.id),
            esc(x.order_id),
            money(x.cents),
            esc(states[x.status] || x.status)
          ])
        )
    )
    c.on('out', () => csv('交易流水.csv', r.received))
    c.on('returns', () => csv('退款流水.csv', r.returned))
  } else {
    const ratio = (n, d) => (d ? ((100 * n) / d).toFixed(1) + '%' : '0%'),
      b = Number(r.customers.buyers),
      uv = Number(r.traffic.uv)
    const points = (k) =>
      r.points.filter((x) => x.kind === k).reduce((n, x) => n + Math.abs(Number(x.amount)), 0)
    const issued = Number(r.issued),
      total = r.products.reduce((n, x) => n + Number(x.qty), 0)
    const split = (k) => {
      const sums = {}
      r.products.forEach((x) => {
        sums[x[k]] = (sums[x[k]] || 0) + Number(x.qty)
      })
      return table(
        ['类别', '销量', '占比'],
        Object.keys(sums).map((v) => [esc(modes[v] || v), sums[v], ratio(sums[v], total)])
      )
    }
    draw(
      filter +
        bar('交易概览') +
        table(
          ['周期', '销售额', '订单', '客单价', '支付转化率', '退款率'],
          r.trade.map((x) => [
            esc(x.period),
            money(x.sales),
            x.orders,
            money(x.avg_cents),
            ratio(x.paid, x.orders),
            ratio(x.refunded, x.paid)
          ])
        ) +
        bar('访问与复购') +
        note(
          '访问人数 ' +
            uv +
            ' · 浏览量 ' +
            r.traffic.pv +
            ' · 下单用户占比 ' +
            ratio(b, uv) +
            ' · 复购率 ' +
            ratio(r.customers.returning_buyers, Number(r.customers.paid_buyers))
        ) +
        bar('积分概览') +
        note(
          '发放 ' +
            issued +
            ' · 消耗 ' +
            points('SPEND') +
            ' · 可用余额 ' +
            r.remaining +
            ' · 兑换率 ' +
            ratio(points('SPEND'), issued) +
            ' · 过期率 ' +
            ratio(points('EXPIRE'), issued)
        ) +
        bar('商品销量排行') +
        table(
          ['商品', '购买方式', '销量'],
          r.products.map((x) => [esc(x.title), esc(modes[x.mode]), x.qty])
        ) +
        bar('分类占比') +
        split('category') +
        bar('购买方式占比') +
        split('mode')
    )
  }
  c.form('period', (v) => {
    c.state.report = v
    return c.refresh()
  })
}
export async function staffScreen(c) {
  const available = areas.filter((x) => permission(c, x[2])),
    id = c.id || (available[0] || [])[0]
  if (!available.some((a) => a[0] === id)) {
    c.paint('商城运营', empty('当前账号没有此项权限'))
    return
  }
  const draw = (content) =>
    c.paint(
      '商城运营',
      '<nav class="actions ops-tabs">' +
        available.map((a) => link('admin', a[1], a[0], a[0] === id ? 'active' : '')).join('') +
        '</nav><section class="panel stack">' +
        bar(available.find((a) => a[0] === id)[1]) +
        content +
        '</section>'
    )
  if (/^[A-Z]+$/.test(id)) return configs(c, id, draw)
  if (id === 'products') return goods(c, draw)
  if (id === 'orders') return staffOrders(c, draw)
  if (id === 'stats' || id === 'finance') return reports(c, draw, id === 'finance')
  if (id === 'stock') {
    const r = await c.api('/admin/stock')
    draw(
      bar('低库存商品') +
        table(
          ['商品', '方式', '库存', '预警值'],
          r.low.map((x) => [esc(x.title), modes[x.mode], x.stock, x.warning])
        ) +
        bar('库存流水') +
        table(
          ['商品', '方式', '数量', '原因', '时间'],
          r.logs.map((x) => [esc(x.product_id), modes[x.mode], x.delta, esc(x.reason), stamp(x.created_at)])
        )
    )
    return
  }
  if (id === 'after') {
    const page = c.state.afterPage || 1
    const r = await c.get('/admin/after', { page })
    draw(
      (r
        .map(
          (x) =>
            '<article class="panel stack">' +
            bar(states[x.status]) +
            note(x.order_id + ' · ' + x.reason) +
            note(pts(x.points) + ' / ' + money(x.cash_cents)) +
            (['REQUESTED', 'WAIT_RETURN', 'RETURN_SENT'].includes(x.status) && permission(c, 'ORDERS')
              ? action('decide', x.kind === 'EXCHANGE' ? '确认已人工处理' : '审核通过', x.id + '|APPROVE') +
                action('decide', '驳回', x.id + '|DENY')
              : '') +
            (x.status === 'FINANCE' && permission(c, 'FINANCE')
              ? action('decide', '复核并退款', x.id + '|FINANCE') +
                action('decide', '财务驳回', x.id + '|FINANCE_DENY')
              : '') +
            '</article>'
        )
        .join('') || empty('暂无售后申请')) +
        (page > 1 ? action('page', '上一页', page - 1) : '') +
        (r.length === 250 ? action('page', '下一页', page + 1) : '')
    )
    c.on('page', (n) => {
      c.state.afterPage = Number(n)
      return c.refresh()
    })
    c.on('decide', async (v) => {
      const [id, action] = v.split('|'),
        note = window.prompt('处理说明（驳回或完成人工处理时必填）', '')
      if (note === null) return
      await c.api('/admin/after/' + id, 'POST', { action, note })
      return c.refresh()
    })
    return
  }
  if (id === 'support') {
    const r = await c.api('/admin/help')
    draw(
      r
        .map(
          (t) =>
            '<article class="panel">' +
            note(t.question) +
            note(t.answer || '等待回复') +
            action('reply', '回复咨询', t.id) +
            '</article>'
        )
        .join('') || empty('暂无咨询')
    )
    c.on('reply', async (id) => {
      const answer = window.prompt('填写回复')
      if (answer) {
        await c.api('/admin/help/' + id, 'POST', { answer })
        return c.refresh()
      }
    })
    return
  }
  if (id === 'ledger') {
    const p = c.state.ledgerFilter || {},
      r = await c.get('/admin/ledger', p)
    draw(
      form(
        'filter',
        field('账号 / 用户编号', 'account', p.account) +
          select(
            '流水类型',
            'kind',
            [['', '全部']].concat(Object.keys(ledgerNames).map((k) => [k, ledgerNames[k]])),
            p.kind
          ) +
          field('开始日期', 'start', p.start, 'date') +
          field('结束日期', 'end', p.end, 'date'),
        '筛选'
      ) +
        action('csv', '导出当前结果') +
        table(
          ['账号', '来源', '积分', '时间'],
          r.map((x) => [esc(x.username || x.account), esc(x.note), x.delta, stamp(x.created_at)])
        ) +
        (Number(p.page || 1) > 1 ? action('p', '上一页', Number(p.page) - 1) : '') +
        (r.length === 100 ? action('p', '下一页', Number(p.page || 1) + 1) : '') +
        (permission(c, 'SUPPORT|SYSTEM')
          ? bar('客服积分调整') +
            form(
              'adjust',
              field('家长账号', 'account', '', 'text', 'required') +
                integer('增减积分（扣减用负数）', 'delta', 0, -1000000) +
                area('调整原因', 'reason', '', 'required'),
              '确认调整'
            )
          : '')
    )
    c.form('filter', (d) => {
      c.state.ledgerFilter = d
      return c.refresh()
    })
    c.on('p', (n) => {
      c.state.ledgerFilter = Object.assign({}, p, { page: n })
      return c.refresh()
    })
    c.on('csv', () => csv('积分明细.csv', r))
    const req = key()
    c.form('adjust', async (d) => {
      await c.api('/admin/adjust', 'POST', Object.assign(d, { request: req }))
      return c.refresh()
    })
    return
  }
  if (id === 'operators') {
    const [r, roles] = await Promise.all([c.api('/admin/operators'), c.api('/admin/config/ROLE')])
    draw(
      table(
        ['运营账号', '岗位'],
        r.map((x) => [esc(x.username), esc(x.roles)])
      ) +
        form(
          'operator',
          field('登录名（可新建）', 'username', '', 'text', 'required') +
            field('新账号密码', 'password', '', 'password', 'autocomplete="new-password"') +
            roles
              .filter((x) => truth(x.enabled))
              .map((r) => check(r.title, 'role_' + r.id))
              .join('') +
            check('启用商城运营权限', 'enabled', true),
          '保存运营账号'
        )
    )
    c.form('operator', async (d) => {
      await c.api('/admin/operators', 'POST', {
        username: d.username,
        password: d.password,
        roles: roles.filter((r) => d['role_' + r.id]).map((r) => r.id),
        enabled: !!d.enabled
      })
      return c.refresh()
    })
    return
  }
  if (id === 'audit') {
    const r = await c.api('/admin/audit')
    draw(
      action('backup', '导出商城数据备份') +
        table(
          ['操作人', '时间', '动作', '目标', '说明'],
          r.map((x) => [esc(x.actor), stamp(x.created_at), esc(x.action), esc(x.target), esc(x.description)])
        )
    )
    c.on('backup', async () =>
      download('商城数据备份.json', JSON.stringify(await c.api('/admin/backup')), 'application/json')
    )
  }
}
