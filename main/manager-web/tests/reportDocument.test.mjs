import { describe, expect, it } from 'vitest';
import { buildReportDocument, paginateReportDocument } from '../src/utils/reportDocument.mjs';

const body = () => ({ schemaVersion: 2, ageBand: '10—13岁', coverage: { childMessages: 2, partial: true },
  dataQuality: { label: '资料范围说明', description: '完整资料质量说明，不能删减。' },
  observations: [{ observationId: 'O1', title: '一次尝试', domain: 'PEERS', text: '完整线索原文', interpretation: '完整可能理解', alternatives: ['第一种解释', '第二种解释'], uncertainty: '仍不能确定的信息', evidenceIds: ['C1'] }],
  parentActions: [{ observationId: 'O1', title: '对应行动', sampleWords: '完整邀请话术', steps: ['第一步', '第二步'], observe: '完整观察要点' }, { observationId: 'obsolete', title: '旧关联建议', steps: ['旧建议仍要保留'] }, { title: '通用建议', sampleWords: '完整通用话术', steps: ['通用步骤'] }],
  childPractices: [{ title: '自愿练习', invitation: '完整邀请', steps: ['练习步骤一', '练习步骤二'], stopRule: '孩子不愿意时随时停止' }],
  followUpQuestions: ['温和问题一', '温和问题二'], reviewPlan: { timeframe: '完整回顾时机', signals: ['完整回顾线索一', '完整回顾线索二'] },
  supportGuidance: '完整支持说明', limitations: ['完整使用说明一', '完整使用说明二'] });
const measure = block => block.kind === 'heading' ? 25 : block.kind === 'meta' ? 60 : 15 + Math.ceil(block.text.length / 12) * 16 + (block.kind === 'evidence' ? 50 : 0);
const verifyConservation = (document, pages) => {
  for (const block of document.blocks) {
    const fragments = pages.flat().filter(part => part.originKey === block.key);
    expect(fragments.length, block.key).toBeGreaterThan(0);
    expect(fragments.map(part => part.text).join(''), block.key).toBe(block.text);
  }
};

describe('complete report document pagination', () => {
  it('numbers heading levels without changing any source titles or their uncertainty labels', () => {
    const value = body(), document = buildReportDocument({body:value});
    expect(document.blocks.find(block => block.key === 'overview-heading').headingNumber).toBe('一、');
    expect(document.blocks.find(block => block.key === 'observations-heading').headingNumber).toBe('二、');
    expect(document.blocks.find(block => block.key === 'observation-0-title')).toMatchObject({text:value.observations[0].title,headingNumber:'（一）',level:3});
    expect(document.blocks.find(block => block.key === 'observation-0-details')).toMatchObject({text:'其他解释与待核实信息',level:4});
    expect(document.blocks.find(block => block.key === 'observation-0-uncertainty-label').level).toBe(5);
    expect(document.blocks.find(block => block.key === 'observation-0-alternatives-label')).toMatchObject({level:5,disclosureId:'observation-0-alternatives'});
    expect(document.blocks.find(block => block.key === 'parent-0-title')).toMatchObject({text:value.parentActions[0].title,headingNumber:'（一）',level:3});
    expect(document.blocks.find(block => block.key === 'practice-0-title')).toMatchObject({text:value.childPractices[0].title,headingNumber:'（一）',level:3});
  });
  it('keeps every detailed report field, associations, and input data unchanged', () => {
    const original = body();
    const before = JSON.stringify(original);
    const document = buildReportDocument({ body: original });
    expect(document.chapters).toHaveLength(8);
    const content = document.blocks.map(block => block.text).join('\n');
    for (const value of ['完整资料质量说明，不能删减。', '完整线索原文', '完整可能理解', '第一种解释', '第二种解释', '仍不能确定的信息', '完整邀请话术', '第一步', '第二步', '完整观察要点', '旧建议仍要保留', '完整通用话术', '完整邀请', '练习步骤一', '练习步骤二', '孩子不愿意时随时停止', '温和问题一', '温和问题二', '完整回顾时机', '完整回顾线索一', '完整回顾线索二', '完整支持说明', '完整使用说明一', '完整使用说明二']) expect(content).toContain(value);
    expect(content.indexOf('对应行动')).toBeLessThan(content.indexOf('通用建议'));
    expect(JSON.stringify(original)).toBe(before);
  });
  it('follows the directory once, preserving source action order and valid cross-references', () => {
    const value = body();
    value.observations.push({ ...value.observations[0], observationId:'O2', title:'第二条线索', text:'第二条完整线索' });
    value.parentActions = [{ ...value.parentActions[0], observationId:'O2', title:'先返回的第二条建议' }, ...value.parentActions];
    const before = JSON.stringify(value), document = buildReportDocument({body:value});
    const indices = document.blocks.map(block => document.chapters.findIndex(chapter => chapter.id === block.chapter));
    expect(indices).toEqual([...indices].sort((a,b) => a-b));
    const chapters = document.blocks.filter(block => block.level === 2);
    expect(chapters.map(block => block.chapter)).toEqual(document.chapters.map(chapter => chapter.id));
    expect(chapters.filter(block => block.chapter === 'parents')).toHaveLength(1);
    expect(document.blocks.filter(block => /^parent-\d+-title$/.test(block.key)).map(block => block.text)).toEqual(value.parentActions.map(action => action.title));
    expect(document.blocks.find(block => block.key === 'parent-0-association').targetKey).toBe('observation-1-title');
    expect(document.blocks.some(block => block.key === 'parent-2-association')).toBe(false);
    expect(JSON.stringify(value)).toBe(before);
  });
  it('preserves all long paragraphs, Unicode, punctuation and explicit line breaks across pages', () => {
    const value = body();
    value.observations[0].text = '逐字保留👩‍👧‍👦e\u0301，不能漏字。\n第二段。'.repeat(120);
    value.parentActions[0].sampleWords = '邀请的完整话术，保留空格 和标点。'.repeat(65);
    const document = buildReportDocument({ body: value });
    const pages = paginateReportDocument(document.blocks, { capacity: 240, measure });
    verifyConservation(document, pages);
    for (const page of pages) expect(page.reduce((sum, block) => sum + measure(block), 0)).toBeLessThanOrEqual(240);
    expect(pages.length).toBeGreaterThan(6);
    expect(pages.flat().some(block => block.continuation)).toBe(true);
  });
  it('keeps headings with their following content and recalculates page counts from available space', () => {
    const document = buildReportDocument({ body: body() });
    const small = paginateReportDocument(document.blocks, { capacity: 230, measure });
    const large = paginateReportDocument(document.blocks, { capacity: 1200, measure });
    verifyConservation(document, small);
    verifyConservation(document, large);
    for (const page of small) expect(page.at(-1).keepWithNext).not.toBe(true);
    expect(small.length).toBeGreaterThan(large.length);
    expect(large.length).not.toBe(6);
  });
  it('retains every legacy suggestion and activity without inventing detailed analysis', () => {
    const value = { observations: [{ text: '旧版线索', evidenceIds: ['C1'] }], parentSuggestions: ['旧版建议一', '旧版建议二'], childActivities: ['旧版活动'], limitations: ['旧版说明'] };
    const document = buildReportDocument({ body: value }, { canWrite: true });
    const content = document.blocks.map(block => block.text).join('\n');
    for (const item of ['旧版线索', '旧版建议一', '旧版建议二', '旧版活动', '旧版说明']) expect(content).toContain(item);
    expect(document.detailed).toBe(false);
    expect(content).not.toContain('其他可能解释');
    verifyConservation(document, paginateReportDocument(document.blocks));
  });
  it('renders structured V2 content without duplicating its legacy text projections', () => {
    const value = body();
    value.parentSuggestions = value.parentActions.map(action => action.title + '：' + action.steps.join('；'));
    value.childActivities = value.childPractices.map(practice => practice.title + '：' + practice.steps.join('；'));
    const document = buildReportDocument({ body: value });
    expect(document.blocks.filter(block => block.text === '对应行动')).toHaveLength(1);
    expect(document.blocks.filter(block => block.text === '第一步')).toHaveLength(1);
    expect(document.blocks.filter(block => block.text === '练习步骤一')).toHaveLength(1);
    expect(document.blocks.some(block => block.text === '完整邀请话术')).toBe(true);
    expect(document.blocks.some(block => block.text === '孩子不愿意时随时停止')).toBe(true);
  });
  it('never sends restricted detail into visible pages or measurement DOM', () => {
    const original = { ...body(), restricted: true };
    const document = buildReportDocument({ body: original });
    const content = JSON.stringify(document.blocks);
    for (const forbidden of ['完整线索原文', '完整邀请话术', 'C1', '旧关联建议', '完整支持说明']) expect(content).not.toContain(forbidden);
    expect(content).toContain('仅指定安全联系人');
  });
  it('measures the first page and continuation pages with their own available height', () => {
    const value = body();
    value.observations[0].text = '完整长段落与标点，跨页后仍须逐字保留。'.repeat(55);
    const document = buildReportDocument({ body: value });
    const capacity = index => index ? 620 : 240;
    const pages = paginateReportDocument(document.blocks, { capacity, measure, lineHeight: 16 });
    verifyConservation(document, pages);
    pages.forEach((page, index) => expect(page.reduce((sum, block) => sum + measure(block), 0)).toBeLessThanOrEqual(capacity(index)));
    for (const block of document.blocks) {
      let offset = 0;
      for (const part of pages.flat().filter(part => part.originKey === block.key)) {
        expect(part.offset || 0).toBe(offset);
        offset += part.text.length;
      }
    }
    expect(pages.slice(1).some(page => page.reduce((sum, block) => sum + measure(block), 0) > 240)).toBe(true);
  });
  it('fills usable page tails while retaining two lines with a heading', () => {
    const blocks = [{ key:'short',originKey:'short',kind:'paragraph',text:'开头' },{ key:'long',originKey:'long',kind:'paragraph',text:'连续完整文字'.repeat(40) }];
    const height = block => 10 + Math.ceil(block.text.length / 10) * 20;
    const pages = paginateReportDocument(blocks, { capacity: 150, measure: height, lineHeight: 20 });
    expect(pages[0].some(block => block.originKey === 'long')).toBe(true);
    expect(pages[0].reduce((sum, block) => sum + height(block), 0)).toBeGreaterThanOrEqual(130);
    verifyConservation({blocks}, pages);
  });
  it('moves a fitting observation together with its chapter heading instead of splitting it at the page tail', () => {
    const blocks = [
      {key:'intro',originKey:'intro',kind:'paragraph',text:'intro'},
      {key:'chapter',originKey:'chapter',kind:'heading',text:'chapter',keepWithNext:true},
      {key:'title',originKey:'title',kind:'heading',text:'title',groupId:'observation',groupStart:true,keepWithNext:true},
      {key:'body',originKey:'body',kind:'paragraph',text:'body',groupId:'observation',groupEnd:true}
    ];
    const height = block => ({intro:130,chapter:25,title:25,body:80})[block.originKey];
    const pages = paginateReportDocument(blocks,{capacity:240,measure:height});
    expect(pages.map(page => page.map(block => block.key))).toEqual([['intro'],['chapter','title','body']]);
    verifyConservation({blocks},pages);
  });
  it('keeps a fitting field intact when its containing action is longer than a page', () => {
    const blocks = [
      {key:'title',originKey:'title',kind:'heading',text:'action',groupId:'action',groupStart:true,keepWithNext:true},
      {key:'words',originKey:'words',kind:'paragraph',text:'example',groupId:'action',fieldId:'words'},
      {key:'steps-label',originKey:'steps-label',kind:'heading',text:'steps',groupId:'action',fieldId:'steps',keepWithNext:true},
      {key:'step',originKey:'step',kind:'step',text:'step',groupId:'action',fieldId:'steps',groupEnd:true}
    ];
    const height = block => ({title:25,words:130,'steps-label':25,step:110})[block.originKey];
    const pages = paginateReportDocument(blocks,{capacity:240,measure:height});
    expect(pages.map(page => page.map(block => block.key))).toEqual([['title','words'],['steps-label','step']]);
    verifyConservation({blocks},pages);
  });
  it('carries the matching observation and advice context into continuation fragments', () => {
    const document = buildReportDocument({body:body()});
    expect(document.blocks.find(block => block.key === 'observation-0-uncertainty').readingContext).toBe('线索 01 · 一次尝试');
    expect(document.blocks.find(block => block.key === 'parent-0-words').readingContext).toContain('线索 01 · 一次尝试 · 家长建议：对应行动');
    expect(document.blocks.find(block => block.key === 'parent-1-step-0').readingContext).not.toContain('线索 01');
    const pages = paginateReportDocument(document.blocks, {capacity:200,measure});
    expect(pages.flat().filter(block => block.originKey === 'observation-0-uncertainty').every(block => block.readingContext === '线索 01 · 一次尝试')).toBe(true);
  });
});
