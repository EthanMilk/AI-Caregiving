import Vue from 'vue';
import { parseComponent } from 'vue-template-compiler';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import centerSource from '../src/components/MonitorMessageCenter.vue?raw';
import detailSource from '../src/components/MonitorFollowUpDetail.vue?raw';
import { todayInBeijing } from '../src/utils/monitorCalendar.mjs';
import * as messages from '../src/utils/monitorMessages.mjs';

const request = vi.fn();
function options(source, deps) {
  const script = parseComponent(source).script.content.replace(/^import .*;$/gm, '').replace('export default', 'return');
  return new Function(...Object.keys(deps), script)(...Object.values(deps));
}
const Detail = options(detailSource, { monitorRequest: request, ...messages });
const Center = options(centerSource, { monitorRequest: request, todayInBeijing, ...messages, MonitorFollowUpDetail: Detail });
const child = { role: 'OWNER', state: 'ACTIVE', shareEvidence: 1, safetyContactId: '7', policyVersion: 1 };
const report = { id: 'nr', sourceType: 'REPORT', sourceId: 'report', state: 'UNREAD' };
const alert = { id: 'a', status: 'UNREAD', level: 'URGENT', category: 'SAFE_CONTACT', notificationId: 'na', notificationState: 'UNREAD' };
const attention = { id: 't', status: 'OPEN', category: 'EMOTION', notificationId: 'nt', notificationState: 'UNREAD' };
const empty = { list: [], pending: 0, total: 0, page: 1, unread: 0 };
const running = [];
function make(component, props) {
  const vm = new Vue({ ...component, propsData: { childId: 'child', child: { ...child }, ...props } });
  running.push(vm);
  return vm;
}
const tick = async () => { await new Promise(resolve => setTimeout(resolve, 0)); await Vue.nextTick(); };
const queries = kind => request.mock.calls.filter(([path]) => path.includes('/workspace/' + kind + '?')).map(([path]) => new URL(path, 'http://local').searchParams);
const writes = () => request.mock.calls.filter(([, method]) => method === 'PUT');
beforeEach(() => { request.mockReset(); request.mockResolvedValue(empty); });
afterEach(() => { running.splice(0).forEach(vm => vm.$destroy()); });

it('groups across Beijing midnight, including yesterday in a previous year', () => {
  const rows = [
    { id: 'new-day', createdAt: '2026-12-31T16:00:00Z' },
    { id: 'prior-day', createdAt: '2026-12-31T23:59:59+08:00' },
    { id: 'older', createdAt: '2026-12-30T22:00:00+08:00' }
  ];
  expect(messages.groupMessages(rows, '2027-01-01').map(g => [g.label, g.rows[0].id])).toEqual([
    ['今天', 'new-day'], ['昨天', 'prior-day'], ['2026年12月30日', 'older']
  ]);
  expect(messages.messageTime(rows[0].createdAt)).toBe('00:00');
});
it('uses server-side age, type and state filters and keeps pending visibility independent of the inbox state', async () => {
  const vm = make(Center, { ageStage: '6-9' });
  await tick();
  expect(queries('inbox')[0].get('ageStage')).toBe('all');
  vm.inboxPage = 3;
  await tick();
  expect(queries('inbox').at(-1).get('order')).toBe('recent');
  vm.toggleScope();
  vm.type = 'ATTENTION';
  vm.state = 'READ';
  await tick();
  expect(Object.fromEntries(queries('inbox').at(-1))).toMatchObject({ ageStage: '6-9', page: '1', type: 'ATTENTION', state: 'READ' });
  expect(Object.fromEntries(queries('attention').at(-1))).toMatchObject({ ageStage: '6-9', state: 'pending' });
  expect(queries('attention').at(-1).has('type')).toBe(false);
});
it('uses actual pending data, offers safety first and respects a selected reminder category', async () => {
  request.mockImplementation(async path => path.includes('workspace/alerts?') ? { ...empty, list: [{ ...alert, status: 'READ' }], pending: '1' }
    : path.includes('workspace/attention?') ? { ...empty, list: [attention], pending: '4' } : empty);
  const vm = make(Center, { view: 'reminders' });
  await tick();
  expect(vm.pendingTotal).toBe(5);
  expect(vm.followItems.map(r => r.id)).toEqual(['a','t']);
  expect(vm.activeKind).toBe('alerts');
  expect(vm.messageAction({ sourceType: 'ATTENTION', state: 'READ' })).toBe('去核实');
  expect(vm.messageAction({ sourceType: 'ATTENTION', state: 'HANDLED' })).toBe('查看详情');
  vm.chooseKind('attention');
  vm.handledHistory = true;
  await tick();
  expect(queries('attention').at(-1).get('state')).toBe('RESOLVED');
  expect(vm.activeKind).toBe('attention');
});
it('opens reports after a read succeeds and preserves handled notifications on reopening', async () => {
  const vm = make(Center);
  const opened = vi.fn();
  vm.$on('source', opened);
  await tick();
  request.mockRejectedValueOnce(new Error('权限已变化'));
  await vm.openMessage(report);
  expect(opened).not.toHaveBeenCalled();
  expect(vm.actionError).toBe('权限已变化');
  await vm.openMessage(report);
  expect(writes().at(-1)).toEqual(['/children/child/inbox/nr','PUT',{ state: 'READ' }]);
  expect(opened).toHaveBeenCalledWith(report);
  const count = writes().length;
  await vm.openMessage({ ...report, state: 'HANDLED' });
  expect(writes()).toHaveLength(count);
});
it('opens the exact safety alert and only acknowledges after a handling note is saved', async () => {
  request.mockImplementation(async (path, method) => method === 'PUT' ? null : { list: [{ ...alert }] });
  const vm = make(Detail, { selected: { kind: 'alerts', id: 'a' }, ageScope: 'all' });
  await vm.load(true);
  expect(queries('alerts')[0].get('anchor')).toBe('a');
  expect(vm.statusLabel).toBe('已读 · 待核实');
  expect(writes()).toEqual([['/children/child/inbox/na','PUT',{ state: 'READ' }]]);
  vm.note = ' 核实后已与孩子沟通 ';
  await vm.update({ acknowledged: true, note: vm.note.trim() });
  expect(writes().at(-1)).toEqual(['/children/child/alerts/a','PUT',{ acknowledged: true, note: '核实后已与孩子沟通' }]);
});
it('uses the original growth record and requires an explicit handling action with its current status', async () => {
  request.mockImplementation(async (path, method) => method === 'PUT' ? null : { list: [{ ...attention }] });
  const vm = make(Detail, { selected: { kind: 'attention', id: 't' }, ageScope: '10-13' });
  await vm.load(true);
  expect(Object.fromEntries(queries('attention')[0])).toMatchObject({ ageStage: '10-13', anchor: 't' });
  expect(vm.record.status).toBe('OPEN');
  expect(writes()).toEqual([['/children/child/inbox/nt','PUT',{ state: 'READ' }]]);
  await vm.update({ status: 'RESOLVED', expectedStatus: vm.record.status });
  expect(writes().at(-1)).toEqual(['/children/child/attention/t','PUT',{ status: 'RESOLVED', expectedStatus: 'OPEN' }]);
});
it('rejects a missing anchor without using a neighboring record or sending a state change', async () => {
  request.mockResolvedValue({ list: [attention] });
  const vm = make(Detail, { selected: { kind: 'attention', id: 'hidden' }, ageScope: 'all' });
  await vm.load(true);
  expect(vm.record).toBeNull();
  expect(vm.error).toContain('可查看范围');
  expect(writes()).toHaveLength(0);
});
it('removes an open detail and rejects delayed inbox responses when access changes', async () => {
  const vm = make(Center);
  await tick();
  vm.openReminder('alerts','a');
  let complete;
  request.mockImplementationOnce(() => new Promise(resolve => { complete = resolve; }));
  const pending = vm.loadInbox();
  vm.child = { ...child, role: 'VIEWER', policyVersion: 2 };
  await tick();
  complete({list: [report], total: 1, page: 1});
  await pending;
  expect(vm.inbox.data).toBeNull();
  expect(vm.selected).toBeNull();
  expect(vm.followItems).toEqual([]);
});
