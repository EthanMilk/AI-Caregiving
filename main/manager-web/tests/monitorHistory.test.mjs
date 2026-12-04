import { needsChildSelection } from '../src/utils/workspacePresentation.mjs';
import { requestedAgeStage, rememberAgeStage, ageStagePath } from '../src/utils/ageStages.mjs';
import { freezeReport, sameReport } from '../src/utils/reportPresentation.mjs';
import Vue from 'vue';
import { parseComponent } from 'vue-template-compiler';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount as mountComponent } from '@vue/test-utils';
import source from '../src/views/MonitorManagement.vue?raw';
import { requestedContext, rememberContext, resolveFamilyContext } from '../src/utils/associationContext.mjs';
import { reportCardForTest as card } from './reportComponents.mjs';

const request = vi.fn();
const script = parseComponent(source).script.content.replace(/^import .*;$/gm, '').replace('export default', 'return');
const component = new Function('HeaderBar', 'MonitorReportCard', 'DeviceDiagnosticsDialog', 'AgeStagePanel', 'request', 'api', 'WorkspaceDevicePicker', 'requestedContext', 'rememberContext', 'resolveFamilyContext', 'MonitorConversation', 'requestedAgeStage', 'rememberAgeStage', 'ageStagePath', 'freezeReport', 'sameReport', 'needsChildSelection', script)({}, {}, {}, {}, request, {}, {}, requestedContext, rememberContext, resolveFamilyContext, {}, requestedAgeStage, rememberAgeStage, ageStagePath, freezeReport, sameReport, needsChildSelection);
let vm;
beforeEach(() => {
  request.mockReset();
  vm = new Vue(component);
  vm.$message = { error: vi.fn(), success: vi.fn() };
  vm.childId = 'child';
  vm.child = { role: 'OWNER', shareEvidence: 0, reports: [{ id: 'reading', body: {} }], sessions: [], stats: { appliedVersion: 4 }, policyVersion: 4 };
  request.mockImplementation(async path => {
    if (path.includes('/reports?')) return { list: [{ id: 'reading' }], total: '4', page: path.includes('anchor=') ? 3 : 2 };
    if (path.includes('/sessions?')) return { list: [], total: '53', page: 1 };
    return { nickname: '当前档案', stats: { appliedVersion: 4 }, policyVersion: 4 };
  });
});
afterEach(() => vm.$destroy());

describe('monitor history pagination', () => {
  it('keeps the report being read when background refresh sees newer reports', async () => {
    await vm.refreshChild(false);
    expect(request.mock.calls.map(c => c[0])).toContain('/children/child/reports?page=1&limit=5&anchor=reading&ageStage=current');
    expect(vm.reportPage).toBe(3);
    expect(vm.reportTotal).toBe(4);
    expect(vm.applied).toBe(true); // Independent of the current session page.
  });
  it('manual report navigation requests the new page without pinning the old report', async () => {
    await vm.changeReportPage(2);
    expect(request.mock.calls.map(c => c[0])).toContain('/children/child/reports?page=2&limit=5&ageStage=current');
    expect(vm.reportPage).toBe(2);
  });
  it('changing session size resets that page and preserves the report', async () => {
    vm.sessionPage = 9;
    await vm.changeSessionLimit(10);
    expect(request.mock.calls.map(c => c[0])).toContain('/children/child/sessions?page=1&limit=10&ageStage=current');
    expect(vm.sessionTotal).toBe(53);
    expect(vm.reportPage).toBe(3);
  });
  it('filters sessions before pagination and uses the server-wide pending count', async () => {
    vm.sessionPage = 8;
    request.mockImplementation(async path => path.includes('/sessions?')
      ? {list:[{id:'failed',jobState:'ERROR'}], total:1, allTotal:53, workTotal:1, page:1}
      : path.includes('/reports?') ? {list:[],total:0,page:1} : {feedback:[]});
    await vm.changeSessionFilter('work');
    expect(request.mock.calls.map(call => call[0])).toContain('/children/child/sessions?page=1&limit=5&filter=work&ageStage=current');
    expect(vm.sessionAllTotal).toBe(53);
    expect(vm.sessionWorkTotal).toBe(1);
    expect(vm.child.sessions[0].id).toBe('failed');
  });
  it('a failed page load keeps the previously displayed page number', async () => {
    request.mockRejectedValue(new Error('连接失败'));
    await vm.changeReportPage(2);
    expect(vm.reportPage).toBe(1);
    expect(vm.child.reports[0].id).toBe('reading');
    expect(vm.historyLoading).toBe(false);
  });
  it('late responses from a previous child do not replace the selected child', async () => {
    const pending = [];
    request.mockImplementation(() => new Promise(resolve => pending.push(resolve)));
    const loading = vm.refreshChild();
    vm.childId = 'another-child';
    vm.child = { nickname: '另一个孩子' };
    pending.forEach(resolve => resolve({ list: [], total: 0, page: 1 }));
    await loading;
    expect(vm.child.nickname).toBe('另一个孩子');
  });
});

describe('report detail reading state', () => {
  it('opens the matching conversation and restores the report reading position', async () => {
    vm.child.role='OWNER';vm.child.shareEvidence=1;vm.child.reports[0].sessionId='session';
    vm.openReportDetail(vm.child.reports[0]);await vm.$nextTick();vm.$refs.reportDetailBody={scrollTop:320};
    vm.openConversation('session',['quote']);
    expect(vm.reportDetailView).toBe('chat');expect(vm.chatHighlightIds).toEqual(['quote']);
    vm.returnToReport();await vm.$nextTick();expect(vm.$refs.reportDetailBody.scrollTop).toBe(320);
  });
  it('does not open conversations from another child or without original-sharing consent', () => {
    vm.child.role='OWNER';vm.child.shareEvidence=1;vm.openConversation('unrelated');
    expect(vm.chatSessionId).toBe('');vm.child.sessions=[{id:'session'}];vm.child.shareEvidence=0;vm.openConversation('session');
    expect(vm.chatSessionId).toBe('');
  });
  it('opens a saved session even before a report exists', () => {
    vm.child.role='GUARDIAN';vm.child.shareEvidence=1;vm.child.sessions=[{id:'session'}];
    vm.openConversation('session');expect(vm.reportDetailView).toBe('chat');expect(vm.reportDetail).toBe(null);expect(vm.reportDetailVisible).toBe(true);
  });
  it('opening a report only changes its presentation and does not generate another report', () => {
    vm.openReportDetail(vm.child.reports[0]);
    expect(vm.reportDetailVisible).toBe(true);
    expect(vm.reportDetailChildId).toBe('child');
    expect(request).not.toHaveBeenCalled();
  });
  it('refreshes the exact opened report through the existing authorized endpoint and keeps its scroll position', async () => {
    vm.openReportDetail(vm.child.reports[0]);
    await vm.$nextTick();
    vm.$refs.reportDetailBody = { scrollTop: 420 };
    await vm.changeReportPage(2); await vm.$nextTick();
    expect(request.mock.calls.map(c => c[0])).toContain('/children/child/reports?page=1&limit=1&anchor=reading&ageStage=current');
    expect(vm.reportDetail.id).toBe('reading');
    expect(vm.reportDetailVisible).toBe(true);
    expect(vm.$refs.reportDetailBody.scrollTop).toBe(420);
  });
  it('clears a report that is no longer returned as accessible or current', async () => {
    vm.openReportDetail(vm.child.reports[0]);
    request.mockImplementation(async path => path.includes('/reports?') ? { list:[{id:'replacement'}],total:1,page:1 } : path.includes('/sessions?') ? {list:[],total:0,page:1} : {feedback:[]});
    await vm.refreshChild(false);
    expect(vm.reportDetailVisible).toBe(false); expect(vm.reportDetail).toBe(null);
  });
  it('replaces an open report with the latest server-restricted representation', async () => {
    vm.openReportDetail(vm.child.reports[0]);
    request.mockImplementation(async path => path.includes('/reports?') ? { list:[{id:'reading',body:{restricted:true,observations:[]}}],total:1,page:1 } : path.includes('/sessions?') ? {list:[],total:0,page:1} : {feedback:[]});
    await vm.refreshChild(false);
    expect(vm.reportDetail.body.restricted).toBe(true);
    expect(vm.reportExcerpt(vm.reportDetail)).toContain('授权范围');
  });
  it('does not allow a stale row click to open a report for a different child', () => {
    vm.child.reports=[{id:'new-child-report'}];vm.openReportDetail({id:'reading'});
    expect(vm.reportDetailVisible).toBe(false);
  });
  it('switching the child clears report and expanded feedback presentation', async () => {
    vm.openReportDetail(vm.child.reports[0]);vm.feedbackPage=3;vm.expandedFeedback={old:true};
    await vm.selectChild('another-child');
    expect(vm.reportDetail).toBe(null);expect(vm.reportDetailVisible).toBe(false);
    expect(vm.feedbackPage).toBe(1);expect(vm.expandedFeedback).toEqual({});
  });
  it('a delayed drawer close cannot clear a report that has already reopened', () => {
    vm.openReportDetail(vm.child.reports[0]);vm.clearReportDetail();
    expect(vm.reportDetail.id).toBe('reading');
  });
});

describe('correction dialog pagination', () => {
  it('opens the page containing a cited message and loads five records per page', async () => {
    request.mockResolvedValueOnce({list:[{id:'quoted'}],total:'14',page:'3'})
      .mockResolvedValueOnce({list:[{id:'earlier'}],total:'14',page:'2'});
    vm.$refs.evidenceList = {scrollTop:100};
    await vm.showEvidence('session',1,'quoted');
    expect(vm.dialog).toBe('evidence');
    expect(vm.evidencePage).toBe(3);
    expect(vm.evidenceTotal).toBe(14);
    expect(vm.$refs.evidenceList.scrollTop).toBe(0);
    await vm.showEvidence(vm.evidenceSession,2);
    expect(request.mock.calls.map(call=>call[0])).toEqual([
      '/children/child/sessions/session/messages?page=1&limit=5&anchor=quoted',
      '/children/child/sessions/session/messages?page=2&limit=5'
    ]);
    expect(vm.evidence).toEqual([{id:'earlier'}]);
  });
  it('refreshes the same evidence page after a correction', async () => {
    vm.dialog = 'evidence';
    vm.evidenceSession = 'session';
    vm.evidencePage = 2;
    vm.$prompt = vi.fn().mockResolvedValue({value:'修订内容'});
    vi.spyOn(vm,'refreshChild').mockResolvedValue(true);
    request.mockResolvedValueOnce(null).mockResolvedValueOnce({list:[{id:'msg',correction:'修订内容'}],total:8,page:2});
    await vm.correct({id:'msg',content:'原内容'});
    expect(request).toHaveBeenNthCalledWith(1,'/children/child/events/msg','PUT',{correction:'修订内容'});
    expect(request).toHaveBeenNthCalledWith(2,'/children/child/sessions/session/messages?page=2&limit=5');
    expect(vm.evidencePage).toBe(2);
    expect(vm.evidence[0].correction).toBe('修订内容');
  });
});

describe('report presentation', () => {
  const legacy = { observations: [{ text: '想和朋友一起玩', evidenceIds: ['C1'] }], parentSuggestions: ['一起商量'], childActivities: ['自愿尝试'], limitations: ['仅供沟通参考'] };
  const mount = (body, props = {}) => mountComponent(card, {
    propsData: { report: { id: 'r', body }, canWrite: true, chatAvailable: true, ...props },
    stubs: { 'el-button': { props:['disabled'],template:'<button :disabled="disabled" @click="$emit(\'click\')"><slot /></button>' } }
  });
  const visible = wrapper => wrapper.find('.report-paper-scroll');
  const chapter = (wrapper, name) => wrapper.findAll('.report-directory button').wrappers.find(button => button.text().includes(name));
  const allPages = async wrapper => {
    await wrapper.vm.$nextTick();
    expect(wrapper.findAll('.report-paper-scroll .report-sheet')).toHaveLength(wrapper.vm.pages.length);
    return wrapper.findAll('.report-paper-scroll .report-sheet').wrappers.map(sheet => sheet.text()).join('\n');
  };
  it('keeps all legacy report content in document pages and retains eight chapter entries', async () => {
    const wrapper = mount({ ...legacy, parentSuggestions: ['一起商量', '等待孩子准备好'] });
    expect(wrapper.findAll('.report-directory .directory-section > button')).toHaveLength(8);
    const content = await allPages(wrapper);
    for (const item of ['想和朋友一起玩', '一起商量', '等待孩子准备好', '自愿尝试', '仅供沟通参考']) expect(content).toContain(item);
    expect(wrapper.text()).toContain('重新生成详版');
    expect(wrapper.find('.report-page-navigation').exists()).toBe(false);
    expect(wrapper.find('.report-paper-scroll').attributes('aria-label')).toContain('向下滚动连续阅读');
    wrapper.destroy();
  });
  it('keeps uncertainty visible and restores every supplementary field when expanded', async () => {
    const body = { ...legacy, schemaVersion: 2,
      observations: [{ ...legacy.observations[0], title: '开口的需要', domain: 'PEERS', interpretation: '可能想学一句开场', alternatives: ['也可能时机不合适'], uncertainty: '持续时间还不清楚' }],
      parentActions: [{ title: '先了解', steps: ['挑轻松时机'], sampleWords: '愿意聊聊吗？', observe: '是否愿意继续' }],
      childPractices: [{ title: '打招呼', invitation: '要试试吗？', steps: ['说声你好'], stopRule: '不愿意就停下' }],
      followUpQuestions: ['当时在做什么？'], reviewPlan: { timeframe: '下次愿意时回顾', signals: ['感受是否变化'] }, supportGuidance: '完整支持说明'
    };
    const wrapper = mount(body);
    expect(visible(wrapper).text()).toContain('持续时间还不清楚');
    expect(visible(wrapper).text()).not.toContain('也可能时机不合适');
    const toggle = wrapper.find('.report-paper-scroll .detail-toggle');
    expect(toggle.attributes('aria-expanded')).toBe('false');
    await toggle.trigger('click');
    expect(wrapper.find('.report-paper-scroll .detail-toggle').attributes('aria-expanded')).toBe('true');
    const content = await allPages(wrapper);
    for (const text of ['可能想学一句开场', '也可能时机不合适', '持续时间还不清楚', '愿意聊聊吗？', '是否愿意继续', '不愿意就停下', '当时在做什么？', '感受是否变化', '完整支持说明']) expect(content).toContain(text);
    expect(content).not.toContain('一起商量');
    expect(wrapper.findAll('.paper-content details')).toHaveLength(0);
    wrapper.destroy();
  });
  it('keeps chapter order aligned with the directory and retains linked and unmatched older advice', async () => {
    const action = (title, observationId) => ({ title, observationId, steps:['用一句开放问题了解情境'], sampleWords:'愿意聊聊吗？', observe:'留意是否想继续' });
    const wrapper = mount({ ...legacy, schemaVersion:2,
      observations:[{ ...legacy.observations[0], observationId:'O1' },{ text:'想自己先试一次', evidenceIds:['C2'], observationId:'O3' }],
      parentActions:[action('第一条的第一项','O1'), action('第一条的第二项','O1'), action('第二条的建议','O3'), action('共用建议'), action('无有效线索的建议','O2')], childPractices:[]
    });
    const content = await allPages(wrapper);
    expect(content.indexOf('第一条的第一项')).toBeLessThan(content.indexOf('第一条的第二项'));
    expect(content.indexOf('想自己先试一次')).toBeLessThan(content.indexOf('第一条的第一项'));
    for (const label of ['第二条的建议','共用建议','无有效线索的建议','可以这样说','具体怎么做','留意孩子的反应']) expect(content).toContain(label);
    await chapter(wrapper, '本次对话').trigger('click');
    const quote = visible(wrapper).find('.document-evidence');
    expect(quote.text()).toContain('AI整理');
    expect(quote.text()).not.toContain('原始转写');
    await quote.find('button').trigger('click');
    expect(wrapper.emitted('chat')).toEqual([[['C1']]]);
    wrapper.destroy();
  });
  it('keeps restricted details out of both visible and measurement DOM after a permission change', async () => {
    const wrapper = mount(legacy);
    await wrapper.setProps({ report: { id: 'r', body: { ...legacy, restricted: true } } });
    expect(wrapper.text()).toContain('仅指定安全联系人');
    for (const text of ['想和朋友一起玩','一起商量','自愿尝试']) expect(wrapper.text()).not.toContain(text);
    expect(wrapper.text()).not.toContain('重新生成');
    wrapper.destroy();
  });
  it('respects chat access and write permissions independently of document navigation', async () => {
    const wrapper = mount(legacy, { canWrite: false, chatAvailable: false, chatUnavailableReason: '尚未授权' });
    await chapter(wrapper,'本次对话').trigger('click');
    const button = visible(wrapper).find('.document-evidence button');
    expect(button.attributes('disabled')).toBeDefined();
    expect(button.attributes('title')).toBe('尚未授权');
    expect(wrapper.find('.card-actions').exists()).toBe(false);
    wrapper.destroy();
  });
  it('keeps the current document page on status refresh and resets for a different report', async () => {
    const wrapper = mount(legacy);
    await chapter(wrapper,'报告使用说明').trigger('click');
    const oldPage = wrapper.vm.page;
    await wrapper.setProps({ report: { id: 'r', body: legacy, jobState: 'RUNNING' } });
    expect(wrapper.vm.page).toBe(oldPage);
    expect(wrapper.text()).toContain('新报告正在后台生成');
    await wrapper.setProps({ report: { id: 'other', body: legacy } });
    expect(wrapper.vm.page).toBe(1);
    wrapper.destroy();
  });
  it('retains existing action events and prevents them while busy', async () => {
    const wrapper = mount(legacy, { shareEvidence: true, canGenerate: true });
    const press = label => wrapper.findAll('.card-actions button').wrappers.find(button => button.text() === label).trigger('click');
    for (const label of ['依据与纠错', '反馈实际情况', '设置陪伴计划', '重新生成详版']) await press(label);
    for (const event of ['evidence', 'feedback', 'plan', 'regenerate']) expect(wrapper.emitted(event)).toHaveLength(1);
    await wrapper.setProps({ busy: true });
    for (const button of wrapper.findAll('.card-actions button').wrappers) expect(button.attributes('disabled')).toBeDefined();
    wrapper.destroy();
  });
  it('shows the full title only on the first page and sizes the final page to its content', async () => {
    const wrapper = mount(legacy);
    const blocks = wrapper.vm.document.blocks;
    await wrapper.setData({ measuredPages: [blocks.slice(0, 5), blocks.slice(5)] });
    const headers = wrapper.findAll('.report-paper-scroll .paper-header');
    expect(headers).toHaveLength(2);
    expect(headers.at(0).find('h1').exists()).toBe(true);
    expect(headers.at(1).find('h1').exists()).toBe(false);
    expect(headers.at(1).text()).not.toContain('生成时间以报告为准');
    expect(wrapper.findAll('.report-paper-scroll h1')).toHaveLength(1);
    expect(wrapper.vm.paperStyle(0).height).toMatch(/px$/);
    expect(wrapper.vm.paperStyle(1).height).toBe('auto');
    wrapper.destroy();
  });
  it('offers a separate directory target for every linked observation and advice group', async () => {
    const wrapper = mount({schemaVersion:2,observations:[
      {observationId:'O1',title:'第一条线索',text:'第一条完整原文',evidenceIds:['C1']},
      {observationId:'O2',title:'第二条线索',text:'第二条完整原文',evidenceIds:['C2']}
    ],parentActions:[{observationId:'O1',title:'第一条建议',steps:['第一条步骤']},{observationId:'O2',title:'第二条建议',steps:['第二条步骤']}],childPractices:[]});
    const parents = wrapper.vm.directory.find(chapter => chapter.id === 'parents');
    expect(parents.children.map(entry => entry.key)).toEqual(['parent-0-title','parent-1-title']);
    const next = wrapper.findAll('.chapter-children button').wrappers.find(button => button.text().includes('第二条建议'));
    await next.trigger('click');
    expect(wrapper.vm.selectedChapter).toBe('parents');
    expect(wrapper.vm.selectedTarget).toBe('parent-1-title');
    expect(wrapper.vm.navigationValue).toBe('parent-1-title');
    const reference = wrapper.findAll('.report-paper-scroll .observation-reference').at(1);
    await reference.trigger('click');
    expect(wrapper.vm.selectedChapter).toBe('observations');
    expect(wrapper.vm.selectedTarget).toBe('observation-1-title');
    wrapper.destroy();
  });
  it('retains an explicitly selected target when the short document cannot scroll', async () => {
    const wrapper = mount(legacy);
    await wrapper.vm.$nextTick();
    wrapper.vm._reportLayoutPending = false;
    const viewport = wrapper.vm.$refs.viewport;
    viewport.scrollTop = 0;
    wrapper.vm._navigationIntent = {key:'limits-heading',scrollTop:0};
    wrapper.vm.captureAnchor();
    expect(wrapper.vm.anchor.originKey).toBe('limits-heading');
    expect(wrapper.vm.anchor.sourceText).toBe('报告使用说明');
    await wrapper.setProps({report:{id:'another',body:legacy}});
    expect(wrapper.vm._navigationIntent).toBe(null);
    expect(wrapper.vm.anchor).toBe(null);
    wrapper.destroy();
  });
  it('expands all supplementary explanations without modifying report data and clears them on restriction', async () => {
    const body = {schemaVersion:2,coverage:{childMessages:1},observations:[
      {title:'线索一',text:'完整线索一',interpretation:'理解一',uncertainty:'待核实一',alternatives:['补充解释一','<img src=x onerror=alert(1)>'],evidenceIds:[]},
      {title:'线索二',text:'完整线索二',interpretation:'理解二',uncertainty:'待核实二',alternatives:['补充解释二'],evidenceIds:[]}
    ],parentActions:[{title:'建议一',steps:['完整步骤']}],limitations:['完整说明']};
    const original = JSON.stringify(body), wrapper = mount(body);
    expect(wrapper.find('.focus-coverage').text()).toContain('1 条孩子表达');
    expect(wrapper.find('.report-focus').text()).toContain('待核实一');
    await wrapper.find('.expand-report-details').trigger('click');
    const content = visible(wrapper).text();
    for (const value of ['补充解释一','补充解释二','<img src=x onerror=alert(1)>','待核实一','待核实二','完整步骤','完整说明']) expect(content).toContain(value);
    expect(wrapper.findAll('img')).toHaveLength(0);
    expect(JSON.stringify(body)).toBe(original);
    await wrapper.find('.expand-report-details').trigger('click');
    expect(visible(wrapper).text()).not.toContain('补充解释一');
    expect(visible(wrapper).text()).toContain('待核实一');
    await wrapper.find('.expand-report-details').trigger('click');
    await wrapper.setProps({report:{id:'r',body:{...body,restricted:true}}});
    expect(wrapper.find('.report-focus').exists()).toBe(false);
    expect(wrapper.text()).not.toContain('补充解释一');
    expect(wrapper.text()).not.toContain('完整线索一');
    wrapper.destroy();
  });
  it('shows the report uncertainty as the focus and lets the reader select another communication example', async () => {
    const body={schemaVersion:2,coverage:{childMessages:1},observations:[{observationId:'O1',title:'提交',text:'原有线索',uncertainty:'具体任务仍待核实',evidenceIds:[]}],
      parentActions:[{observationId:'O1',title:'提供帮助',sampleWords:'一起看看。',steps:['步骤一']},{observationId:'O1',title:'问清情境',sampleWords:'具体是哪项任务？',steps:['步骤二']}]};
    const before=JSON.stringify(body),wrapper=mount(body);
    expect(wrapper.find('.focus-statement').text()).toBe('具体任务仍待核实');
    expect(wrapper.find('.focus-example').text()).toBe('具体是哪项任务？');
    expect(wrapper.vm.activeChapter).toBe('focus');
    await wrapper.find('[aria-label="选择沟通示例"]').setValue('parent-0-title');
    expect(wrapper.find('.focus-example').text()).toBe('一起看看。');
    expect(JSON.stringify(body)).toBe(before);
    await wrapper.find('.focus-source-link').trigger('click');
    expect(wrapper.vm.selectedTarget).toBe('parent-0-title');
    expect(wrapper.vm.activeChapter).toBe('parents');
    await wrapper.find('.report-focus-entry').trigger('click');
    expect(wrapper.vm.navigationValue).toBe('focus');
    expect(wrapper.findAll('.report-directory [aria-current="location"]')).toHaveLength(1);
    expect(wrapper.vm.page).toBe(1);
    wrapper.destroy();
  });
  it('resets the selected communication for another report and clears all focus text when access is restricted', async () => {
    const body={schemaVersion:2,observations:[{observationId:'O1',title:'线索',text:'完整线索',uncertainty:'完整待核实信息'}],parentActions:[
      {observationId:'O1',title:'示例一',sampleWords:'第一句话。'},{observationId:'O1',title:'示例二',sampleWords:'第二句话？'}]};
    const wrapper=mount(body);await wrapper.find('[aria-label="选择沟通示例"]').setValue('parent-0-title');
    await wrapper.setProps({report:{id:'new-report',body}});
    expect(wrapper.find('.focus-example').text()).toBe('第二句话？');
    await wrapper.setProps({report:{id:'new-report',body:{...body,restricted:true}}});
    expect(wrapper.find('.report-focus').exists()).toBe(false);
    expect(wrapper.find('.report-focus-entry').exists()).toBe(false);
    for(const value of ['完整线索','完整待核实信息','第一句话','第二句话'])expect(wrapper.text()).not.toContain(value);
    wrapper.destroy();
  });
});
