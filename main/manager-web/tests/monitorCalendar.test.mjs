import Vue from 'vue';
import { mount } from '@vue/test-utils';
import { parseComponent, compileToFunctions } from 'vue-template-compiler';
import { beforeEach, afterEach, expect, it, vi } from 'vitest';
import * as calendar from '../src/utils/monitorCalendar.mjs';
import reportSource from '../src/components/MonitorCalendarReports.vue?raw';
import trendSource from '../src/components/MonitorCalendarTrend.vue?raw';

function compile(source, scope) {
  const { template, script } = parseComponent(source);
  const options = new Function(...Object.keys(scope), script.content.replace(/^import .*;$/gm, '').replace('export default', 'return'))(...Object.values(scope));
  return { ...options, ...compileToFunctions(template.content) };
}
const request = vi.fn();
const Trend = compile(trendSource, { marks: calendar.marks });
const Conversation = { props: ['calendarAnchor'], render(h) { return h('output', this.calendarAnchor); } };
const Report = compile(reportSource, { ...calendar, monitorRequest: request, MonitorCalendarTrend: Trend, MonitorConversation: Conversation });
const day = '2026-11-02';
function segment(eventId, time, grade, scene, topic) {
  return { day, time, grade, scene, topic, eventId, sessionId: 'session-' + eventId, sourceRevision: 1 };
}
const rows = [
  segment('orange', '08:05', 'ORANGE', '课堂分享', '校园生活'),
  segment('green', '08:40', 'GREEN', '观察自然', '兴趣探索'),
  segment('neutral', '16:40', 'UNKNOWN', '知识问答', '兴趣探索')
];
function response(segments = rows) {
  return { enabled: true, canRead: true, today: day, retainedFrom: '2026-09-01', pending: 0, summary: '今日观察',
    total: segments.length, coveredDays: segments.length ? 1 : 0, segments, highlight: segments[0],
    counts: Object.fromEntries(['GREEN','ORANGE','RED','UNKNOWN'].map(grade => [grade, segments.filter(r => r.grade === grade).length])) };
}
const child = { nickname: '示例孩子', role: 'OWNER', shareEvidence: 1, state: 'ACTIVE', policyVersion: 1 };
const dialog = { props: ['visible'], render(h) { return h('div', this.visible ? this.$slots.default : []); } };
const mounted = [];
async function settle() { await new Promise(resolve => setTimeout(resolve, 0)); await Vue.nextTick(); }
function open() {
  const parent = { props: ['profile'], render(h) { return h(Report, { ref: 'report', props: { childId: 'child', child: this.profile, revision: 1 } }); } };
  const view = mount(parent, { propsData: { profile: child }, stubs: { 'el-dialog': dialog } });
  mounted.push(view);
  return view;
}
beforeEach(() => { request.mockReset(); request.mockResolvedValue(response()); });
afterEach(() => { mounted.splice(0).forEach(w => w.destroy()); });

it('keeps actual Beijing calendar boundaries and month navigation across leap years', () => {
  expect(calendar.todayInBeijing(new Date('2026-10-31T16:00:00Z'))).toBe('2026-11-01');
  expect(calendar.shiftDate('2024-01-31', 1, 'month')).toBe('2024-02-29');
  expect(calendar.shiftDate('2026-01-01', -1, 'day')).toBe('2025-12-31');
  const slots = calendar.trendSlots(rows, day, 'month', 'week');
  expect(slots[0].label).toBe('1日');
  expect(slots[1].label).toBe('2–8日');
  expect(slots[1].rows).toHaveLength(3);
  expect(calendar.trendSlots(rows, day, 'month', 'day')[1].counts.UNKNOWN).toBe(1);
});
it('opens every conversation at a chart time, and switches the cited original by id', async () => {
  const view = open(); await settle();
  await view.find('[aria-label="06–09时，2段对话"]').trigger('keydown.enter');
  expect(view.find('output').text()).toBe('orange');
  await view.find('select').setValue('green');
  expect(view.find('output').text()).toBe('green');
  view.vm.$refs.report.closeEvidence(); await settle();
  await view.find('.cal-legend button').trigger('click');
  await view.find('[aria-label="06–09时，2段对话"]').trigger('click');
  expect(view.find('output').text()).toBe('green');
  expect(view.find('select').exists()).toBe(false);
});
it('opens a tree topic and its scene, and updates the period when jumping from the month to a day', async () => {
  const view = open(); await settle();
  const hobby = view.findAll('.cal-topic').wrappers.find(b => b.text().includes('兴趣探索'));
  await hobby.trigger('click');
  await view.findAll('.cal-leaves button').wrappers.find(b => b.text().includes('观察自然')).trigger('click');
  expect(view.find('output').text()).toBe('green');
  view.vm.$refs.report.closeEvidence();
  await view.findAll('.cal-controls .cal-switch button').at(1).trigger('click'); await settle();
  expect(request.mock.calls.at(-1)[0]).toMatch(/period=month&date=\d{4}-\d{2}$/);
  await view.find('.cal-days button.recorded').trigger('click'); await settle();
  expect(request.mock.calls.at(-1)[0]).toContain('period=day&date=' + day);
});
it('discards an older report after access changes and closes any original immediately', async () => {
  const view = open(); await settle(); const report = view.vm.$refs.report; report.openRows(rows, '原话'); await settle();
  expect(view.find('output').exists()).toBe(true);
  let deliver;
  request.mockReturnValueOnce(new Promise(resolve => { deliver = resolve; }));
  const pending = report.load();
  request.mockResolvedValue({ ...response([]), canRead: false });
  await view.setProps({ profile: { ...child, role: 'VIEWER', shareEvidence: 0 } }); await settle();
  deliver(response()); await pending; await settle();
  expect(view.find('output').exists()).toBe(false);
  expect(report.rows).toHaveLength(0);
  expect(view.find('.cal-empty').text()).toContain('没有可绘制');
});
