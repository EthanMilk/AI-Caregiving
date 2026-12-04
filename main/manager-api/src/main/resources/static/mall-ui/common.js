export const esc = (value) =>
  String(value == null ? '' : value).replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]
  )
export const money = (cents) => '¥' + (Number(cents || 0) / 100).toFixed(2)
export const pts = (value) => Number(value || 0).toLocaleString('zh-CN') + ' 积分'
export const truth = (v) => v === true || v === 1 || v === '1'
export const states = {
  PENDING: '待付款',
  PAID: '已付款',
  SHIPPED: '处理中',
  COMPLETE: '已完成',
  CANCELLED: '已取消',
  REFUNDED: '已退款',
  AFTER: '售后 / 退款',
  REQUESTED: '待客服审核',
  WAIT_RETURN: '待客服处理',
  RETURN_SENT: '待客服处理',
  FINANCE: '待财务复核',
  PROCESSING: '退款处理中',
  DONE: '已处理',
  DENIED: '已驳回'
}
export const modes = { POINTS: '纯积分', MIXED: '积分＋现金', CASH: '纯现金' }
export const ledgerNames = {
  EARN: '成长奖励',
  ADJUST: '人工调整',
  EXPIRE: '积分到期',
  HOLD: '下单冻结',
  UNHOLD: '支付结转',
  SPEND: '商品兑换',
  REFUND: '售后返还',
  RELEASE: '取消解冻'
}
export const price = (o) =>
  [Number(o.points) ? pts(o.points) : '', Number(o.cents) ? money(o.cents) : '']
    .filter(Boolean)
    .join(' ＋ ') || '¥0.00'
export const stamp = (s) => (s ? String(s).replace('T', ' ').slice(0, 19) : '—')
export const key = () => {
  const bytes = new Uint8Array(16)
  crypto.getRandomValues(bytes)
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
}
export function query(object) {
  return Object.keys(object)
    .filter((k) => object[k] !== undefined && object[k] !== null && object[k] !== '')
    .map((k) => encodeURIComponent(k) + '=' + encodeURIComponent(object[k]))
    .join('&')
}
export function action(name, title, value = '', cls = '', extra = '') {
  return (
    '<button type="button" class="' +
    esc(cls) +
    '" data-action="' +
    esc(name) +
    '" data-value="' +
    esc(value) +
    '" ' +
    extra +
    '>' +
    title +
    '</button>'
  )
}
export const link = (view, title, id = '', cls = '') =>
  action('go', esc(title), view + (id ? '|' + id : ''), cls)
export const note = (text) => '<p class="muted">' + esc(text) + '</p>'
export const empty = (text) =>
  '<div class="empty"><span aria-hidden="true">✧</span><p>' + esc(text) + '</p></div>'
export function field(label, name, value = '', type = 'text', extra = '') {
  return (
    '<label class="field"><span>' +
    esc(label) +
    '</span><input type="' +
    esc(type) +
    '" name="' +
    esc(name) +
    '" value="' +
    esc(value) +
    '" ' +
    extra +
    '></label>'
  )
}
export function area(label, name, value = '', extra = '') {
  return (
    '<label class="field"><span>' +
    esc(label) +
    '</span><textarea name="' +
    esc(name) +
    '" ' +
    extra +
    '>' +
    esc(value) +
    '</textarea></label>'
  )
}
export function select(label, name, options, value = '') {
  return (
    '<label class="field"><span>' +
    esc(label) +
    '</span><select name="' +
    esc(name) +
    '">' +
    options
      .map(
        (o) =>
          '<option value="' +
          esc(o[0]) +
          '" ' +
          (String(o[0]) === String(value) ? 'selected' : '') +
          '>' +
          esc(o[1]) +
          '</option>'
      )
      .join('') +
    '</select></label>'
  )
}
export function form(name, html, submit = '保存') {
  return (
    '<form data-form="' +
    esc(name) +
    '" class="form">' +
    html +
    (submit ? '<button class="primary" type="submit">' + esc(submit) + '</button>' : '') +
    '</form>'
  )
}
export function data(form) {
  const o = {}
  new FormData(form).forEach((v, k) => {
    o[k] = v
  })
  return o
}
export function safeUrl(value) {
  try {
    const u = new URL(value, location.href)
    return u.protocol === 'https:' ? u.href : ''
  } catch (e) {
    return ''
  }
}
export function contentUrl(ctx, value) {
  if (/^\/mall-ui\/media\/[a-f0-9]{32}\.(jpg|png|webp)$/.test(value)) return ctx.base + value
  return safeUrl(value)
}
export function cover(ctx, value) {
  if (/^art:(forest|fox|star|rainbow)$/.test(value))
    return ctx.base + '/mall-ui/img/' + value.slice(4) + '.jpg'
  return contentUrl(ctx, value)
}
export const image = (ctx, value, alt = '', cls = '', priority = false) =>
  '<img class="' + esc(cls) + '" src="' + esc(cover(ctx, value)) + '" alt="' + esc(alt) + '"' +
  (priority ? ' loading="eager" fetchpriority="high">' : ' loading="lazy">')
export const bar = (title, more = '') => '<div class="line"><h2>' + esc(title) + '</h2>' + more + '</div>'
export function table(head, rows) {
  return (
    '<div class="table-scroll"><table><thead><tr>' +
    head.map((v) => '<th>' + esc(v) + '</th>').join('') +
    '</tr></thead><tbody>' +
    rows.map((r) => '<tr>' + r.map((v) => '<td>' + v + '</td>').join('') + '</tr>').join('') +
    '</tbody></table></div>'
  )
}
export function download(name, text, type) {
  const a = document.createElement('a'),
    url = URL.createObjectURL(new Blob([text], { type }))
  a.href = url
  a.download = name
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
export function csv(name, rows) {
  if (!rows.length) return
  const heads = Object.keys(rows[0])
  const cell = (v) => {
    let value = String(v == null ? '' : v)
    if (/^[=+\-@\t\r]/.test(value)) value = "'" + value
    return '"' + value.replace(/"/g, '""') + '"'
  }
  download(
    name,
    '\ufeff' +
      [heads]
        .concat(rows.map((row) => heads.map((h) => row[h])))
        .map((r) => r.map(cell).join(','))
        .join('\r\n'),
    'text/csv;charset=utf-8'
  )
}
