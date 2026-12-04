import { todayInBeijing, shiftDate } from './monitorCalendar.mjs';

export const messageTypes = {
  REPORT: { label: '观察报告', title: '新的观察报告', icon: 'el-icon-document', action: '查看报告' },
  REVIEW: { label: '阶段回顾', title: '新的阶段回顾', icon: 'el-icon-notebook-2', action: '查看回顾' },
  ATTENTION: { label: '成长关注', title: '有一条成长关注', icon: 'el-icon-guide', action: '去核实', kind: 'attention' },
  SAFETY: { label: '安全提醒', title: '有一条安全提醒', icon: 'el-icon-bell', action: '去核实', kind: 'alerts' },
};

export const messageStates = { UNREAD: '未读', READ: '已读', HANDLED: '已处理' };

const typeByKind = { alerts: 'SAFETY', attention: 'ATTENTION' };
const attentionCopy = {
  EMOTION: { title: '近期的情绪表达', guidance: '找个放松的时机，听听孩子怎么描述当时的感受。' },
  LEARNING: { title: '近期的学习困难', guidance: '请孩子指出卡住的一小步，再一起想想怎么尝试。' },
  HELP: { title: '孩子主动请求帮助', guidance: '问问孩子想找谁、希望对方怎样帮忙。' },
};

export const attentionStates = { OPEN: '待核实', OBSERVING: '继续观察', RESOLVED: '已处理' };
export const alertStates = { UNREAD: '未读 · 待核实', READ: '已读 · 待核实', ACKNOWLEDGED: '已处理' };

export function reminderStatus(kind, record) {
  if (kind === 'attention') return attentionStates[record.status];
  const read = record.status === 'UNREAD' && record.notificationId && record.notificationState !== 'UNREAD';
  return alertStates[read ? 'READ' : record.status];
}

export function presentReminder(kind, record) {
  const type = messageTypes[typeByKind[kind]];
  const urgent = kind === 'alerts' && record.level === 'URGENT';
  const safetyTitle = record.category === 'SAFE_CONTACT' ? '需要安全联系人提供支持' : urgent ? '需要及时核实的安全提醒' : '涉及安全话题的表达';
  const content = kind === 'alerts'
    ? { title: safetyTitle, guidance: '请先了解孩子当下的情况，再记录实际处理。' }
    : attentionCopy[record.category] || { title: type.title, guidance: '先听听孩子怎么描述当时的情况。' };
  const handled = record.status === 'ACKNOWLEDGED' || record.status === 'RESOLVED';
  return { ...type, ...content, urgent, handled };
}

function asDate(value) {
  if (!value) return null;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}
const timeFormat = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
const detailFormat = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', year: 'numeric', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });

export function messageTime(value, full = false) {
  const date = asDate(value);
  return date ? (full ? detailFormat : timeFormat).format(date) : '';
}

export function groupMessages(rows, today) {
  const yesterday = shiftDate(today, -1, 'day');
  const groups = new Map();
  for (const row of rows) {
    const date = asDate(row.createdAt);
    const day = date ? todayInBeijing(date) : '';
    if (!groups.has(day)) {
      const [year, month, number] = day.split('-').map(Number);
      const monthDay = day ? month + '月' + number + '日' : '日期未知';
      const label = day === today ? '今天' : day === yesterday ? '昨天' : day && !today.startsWith(year + '-') ? year + '年' + monthDay : monthDay;
      groups.set(day, { day, label, rows: [] });
    }
    groups.get(day).rows.push(row);
  }
  return Array.from(groups.values());
}
