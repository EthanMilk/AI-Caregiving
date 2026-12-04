// Presentation only: preserve every source string and each source array's order.
// Chapters follow the directory; associations never move advice into observations.
export const REPORT_CHAPTERS = Object.freeze([
  ['overview', '报告概览'], ['observations', '本次对话的线索与理解'],
  ['parents', '家长可以尝试'], ['practice', '孩子愿意时的小练习'],
  ['questions', '下次可以温和了解'], ['review', '如何回顾这次尝试'],
  ['support', '何时需要更多支持'], ['limits', '报告使用说明']
].map(([id, title], index) => Object.freeze({ id, title, number: String(index + 1).padStart(2, '0'), numeral: ['一','二','三','四','五','六','七','八'][index] })));

const subheadingNumber = index => `（${['一','二','三','四','五','六','七','八','九','十'][index] || index + 1}）`;

const list = value => Array.isArray(value) ? value : [];
const text = value => value == null ? '' : String(value);

export function buildReportDocument(report, { canWrite = false } = {}) {
  const body = report?.body || {};
  const detailed = body.schemaVersion === 2;
  const blocks = [];
  let readingContext = '报告概览';
  let group = {}, field = {};
  const add = (key, chapter, kind, value, extra = {}) => {
    blocks.push({ key, originKey: key, chapter, kind, text: text(value), readingContext, ...group, ...field, ...extra });
  };
  const grouped = (id, kind, callback) => {
    const start = blocks.length;
    group = { groupId: id, groupKind: kind };
    callback();
    if (blocks.length > start) {
      blocks[start].groupStart = true;
      blocks[blocks.length - 1].groupEnd = true;
    }
    group = {};
  };
  const fieldset = (id, callback) => { field = { fieldId: id }; callback(); field = {}; };
  const heading = (key, chapter, title, extra = {}) => add(key, chapter, 'heading', title, { keepWithNext: true,
    ...(extra.level === 2 ? { headingNumber: REPORT_CHAPTERS.find(item => item.id === chapter).numeral + '、' } : {}), ...extra });
  const section = (id, title) => { readingContext = title; heading(`${id}-heading`, id, title, { level: 2 }); };
  const label = (key, chapter, title, extra = {}) => heading(key, chapter, title, { level: 4, ...extra });
  section('overview', '报告概览');
  if (body.restricted) {
    add('restricted-notice', 'overview', 'paragraph', '本次报告仅指定安全联系人可查看详细内容。');
    return { blocks, chapters: REPORT_CHAPTERS, detailed, restricted: true };
  }
  add('overview-meta', 'overview', 'meta', '', { entries: [
    { label: '分析范围', value: body.coverage ? `${body.coverage.childMessages} 条孩子表达` : '现有资料有限' },
    ...(body.ageBand ? [{ label: '适用年龄', value: body.ageBand }] : []),
    { label: '报告类型', value: detailed ? '详版报告' : '简版报告' }
  ] });
  if (body.coverage?.partial) add('overview-partial', 'overview', 'notice', '仅覆盖部分对话');
  if (body.dataQuality) {
    if (body.dataQuality.label) label('quality-label', 'overview', body.dataQuality.label);
    if (body.dataQuality.description) add('quality-description', 'overview', 'paragraph', body.dataQuality.description);
  }
  add('overview-scope', 'overview', 'paragraph', 'AI 整理，需结合实际核实。分析范围与完整聊天消息总数分别统计。');

  const observations = list(body.observations);
  const actions = detailed ? list(body.parentActions) : list(body.parentSuggestions);
  function advice(action, index, context = '') {
    const item = typeof action === 'string' ? { text: action } : action || {};
    const prefix = `parent-${index}`;
    const observationIndex = observations.findIndex(observation => item.observationId && item.observationId === observation.observationId);
    const related = observationIndex < 0 ? null : observations[observationIndex];
    readingContext = `${related ? `线索 ${String(observationIndex + 1).padStart(2, '0')} · ${related.title || '对话线索'} · ` : ''}家长建议${item.title ? `：${item.title}` : ''}`;
    grouped(prefix, 'advice', () => {
      heading(`${prefix}-title`, 'parents', item.title || '家长可以尝试', { level: 3, headingNumber: subheadingNumber(index), context });
      if (related) add(`${prefix}-association`, 'parents', 'reference', `对应线索 ${String(observationIndex + 1).padStart(2, '0')}：${related.title || '对话线索'}`, { targetKey: `observation-${observationIndex}-title` });
      if (item.sampleWords) {
        fieldset(`${prefix}-words`, () => {
          label(`${prefix}-words-label`, 'parents', '可以这样说');
          add(`${prefix}-words`, 'parents', 'quote', item.sampleWords);
        });
      }
      if (list(item.steps).length || item.text) {
        fieldset(`${prefix}-steps`, () => {
          label(`${prefix}-steps-label`, 'parents', '具体怎么做');
          list(item.steps).forEach((step, i) => add(`${prefix}-step-${i}`, 'parents', 'step', step, { marker: `${i + 1}.` }));
          if (item.text) add(`${prefix}-text`, 'parents', 'paragraph', item.text);
        });
      }
      if (item.observe) {
        fieldset(`${prefix}-observe`, () => {
          label(`${prefix}-observe-label`, 'parents', '留意孩子的反应');
          add(`${prefix}-observe`, 'parents', 'paragraph', item.observe);
        });
      }
    });
  }

  section('observations', '本次对话的线索与理解');
  if (!observations.length) add('observations-empty', 'observations', 'paragraph', '本次不足以形成有依据的观察，可先倾听并补充情境。');
  observations.forEach((item, index) => {
    const prefix = `observation-${index}`;
    readingContext = `线索 ${String(index + 1).padStart(2, '0')} · ${item.title || '对话线索'}`;
    grouped(prefix, 'observation', () => {
      heading(`${prefix}-title`, 'observations', item.title || '对话线索', { level: 3, headingNumber: subheadingNumber(index), domain: item.domain });
      fieldset(`${prefix}-clue`, () => {
        label(`${prefix}-clue-label`, 'observations', '对话线索 · AI整理');
        add(`${prefix}-evidence`, 'observations', 'evidence', item.text, {
          evidenceIds: list(item.evidenceIds), hasGuardianCorrection: !!item.hasGuardianCorrection
        });
      });
      if (detailed) {
        fieldset(`${prefix}-interpretation`, () => {
          label(`${prefix}-interpretation-label`, 'observations', '可能理解 · 待核实');
          add(`${prefix}-interpretation`, 'observations', 'paragraph', item.interpretation);
        });
        fieldset(`${prefix}-uncertainty`, () => {
          heading(`${prefix}-details`, 'observations', '其他解释与待核实信息', { level: 4 });
          label(`${prefix}-uncertainty-label`, 'observations', '目前不能确定', { level: 5 });
          add(`${prefix}-uncertainty`, 'observations', 'paragraph', item.uncertainty);
        });
        fieldset(`${prefix}-alternatives`, () => {
          const disclosureId = `${prefix}-alternatives`;
          label(`${prefix}-alternatives-label`, 'observations', '其他可能解释', { level: 5, disclosureId, detailCount: list(item.alternatives).length });
          if (list(item.alternatives).length) {
            item.alternatives.forEach((value, i) => add(`${prefix}-alternative-${i}`, 'observations', 'bullet', value, { optionalGroup: disclosureId }));
          } else add(`${prefix}-alternatives-empty`, 'observations', 'paragraph', '现有对话不足以支持其他解释，先补充情境。', { optionalGroup: disclosureId });
        });
      }
    });
  });
  if (actions.length) {
    section('parents', '家长可以尝试');
    actions.forEach((action, i) => advice(action, i));
  }

  const practices = detailed ? list(body.childPractices) : list(body.childActivities);
  if (practices.length) {
    section('practice', '孩子愿意时的小练习');
    practices.forEach((item, i) => {
      if (!detailed) { add(`activity-${i}`, 'practice', 'bullet', item); return; }
      readingContext = `小练习 ${i + 1} · ${item.title || '小练习'}`;
      grouped(`practice-${i}`, 'practice', () => {
        heading(`practice-${i}-title`, 'practice', item.title || '小练习', { level: 3, headingNumber: subheadingNumber(i) });
        fieldset(`practice-${i}-invitation`, () => {
          label(`practice-${i}-invitation-label`, 'practice', '先邀请');
          add(`practice-${i}-invitation`, 'practice', 'paragraph', item.invitation);
        });
        fieldset(`practice-${i}-steps`, () => {
          list(item.steps).forEach((step, j) => add(`practice-${i}-step-${j}`, 'practice', 'step', step, { marker: `${j + 1}.` }));
        });
        fieldset(`practice-${i}-stop`, () => {
          label(`practice-${i}-stop-label`, 'practice', '尊重孩子的选择');
          add(`practice-${i}-stop`, 'practice', 'paragraph', item.stopRule);
        });
      });
    });
  }
  if (detailed && list(body.followUpQuestions).length) {
    section('questions', '下次可以温和了解');
    add('questions-intro', 'questions', 'paragraph', '先确认相关情境是否发生，再按孩子意愿选一两个问题。');
    body.followUpQuestions.forEach((value, i) => add(`question-${i}`, 'questions', 'bullet', value));
  }
  if (detailed && body.reviewPlan) {
    section('review', '如何回顾这次尝试');
    add('review-timeframe', 'review', 'paragraph', body.reviewPlan.timeframe);
    list(body.reviewPlan.signals).forEach((value, i) => add(`review-signal-${i}`, 'review', 'bullet', value));
  }
  if (body.supportGuidance) {
    section('support', '何时需要更多支持');
    add('support-text', 'support', 'paragraph', body.supportGuidance);
  }
  section('limits', '报告使用说明');
  list(body.limitations).forEach((value, i) => add(`limitation-${i}`, 'limits', 'paragraph', value));
  if (!detailed && canWrite) add('legacy-upgrade-note', 'limits', 'paragraph', '可重新生成，查看包含依据、待核实问题和具体步骤的详版报告。');
  return { blocks, chapters: REPORT_CHAPTERS, detailed, restricted: false };
}

export function estimateReportBlock(block) {
  const rows = Math.max(1, Math.ceil(text(block.text).length / 38));
  if (block.kind === 'heading') return block.level === 2 ? 64 : block.level === 3 ? 52 : 40;
  if (block.kind === 'meta') return 84;
  return rows * 30 + (block.kind === 'evidence' ? 92 : 16);
}

function takeFragment(block, capacity, measure) {
  const segments = typeof Intl.Segmenter === 'function'
    ? Array.from(new Intl.Segmenter('zh', { granularity: 'grapheme' }).segment(block.text), part => part.segment)
    : Array.from(block.text);
  let low = 1, high = segments.length, best = 0;
  const candidate = count => ({ ...block, text: segments.slice(0, count).join('') });
  while (low <= high) {
    const mid = Math.floor((low + high) / 2);
    if (measure(candidate(mid)) <= capacity) { best = mid; low = mid + 1; }
    else high = mid - 1;
  }
  if (!best) return null;
  // Keep every character, preferring a nearby sentence or word boundary.
  if (best < segments.length) {
    for (let cut = best; cut >= Math.ceil(best * 0.85); cut--) {
      if (/[。！？；\n\s，、]$/.test(segments[cut - 1])) { best = cut; break; }
    }
  }
  const value = segments.slice(0, best).join('');
  const offset = block.offset || 0;
  return {
    head: { ...block, key: `${block.originKey}-part-${offset}`, text: value, offset, continuation: offset > 0 },
    tail: best < segments.length ? { ...block, text: segments.slice(best).join(''), offset: offset + value.length, continuation: true, breakBefore: false } : null
  };
}

export function paginateReportDocument(blocks, { capacity = 800, measure = estimateReportBlock, lineHeight = 24 } = {}) {
  const pages = [];
  let current = [], used = 0;
  const roomAt = index => Math.max(120, typeof capacity === 'function' ? capacity(index) : capacity);
  const room = () => roomAt(pages.length);
  const heights = blocks.map(measure);
  const spanHeight = (index, property) => {
    const id = blocks[index][property];
    if (!id) return 0;
    let height = 0;
    for (let j = index; j < blocks.length && blocks[j][property] === id; j++) height += heights[j];
    return height;
  };
  const flush = () => { if (current.length) pages.push(current); current = []; used = 0; };
  const append = block => { current.push(block); used += measure(block); };
  const minimum = block => !block ? 0 : block.text && block.kind !== 'heading'
    ? Math.min(measure(block), measure({ ...block, text: Array.from(block.text)[0] }) + lineHeight) : measure(block);
  for (let i = 0; i < blocks.length; i++) {
    const block = blocks[i];
    if (block.breakBefore && current.length) flush();
    // Keep a complete observation, action or field on a page when it fits.
    // Oversize groups still flow through the character-preserving splitter.
    if (current.length && !current[current.length - 1].keepWithNext) {
      const candidates = [
        block.groupStart ? spanHeight(i, 'groupId') : 0,
        block.fieldId !== blocks[i - 1]?.fieldId ? spanHeight(i, 'fieldId') : 0
      ].filter(height => height && height <= roomAt(pages.length + 1));
      if (candidates.length && used + Math.max(...candidates) > room()) flush();
    }
    if (block.keepWithNext) {
      let next = i, reserved = 0;
      while (next < blocks.length && blocks[next].keepWithNext && (next === i || !blocks[next].breakBefore)) reserved += heights[next++];
      let needed = reserved + Math.min(Math.max(0, room() - reserved), minimum(blocks[next]));
      let prefix = 0;
      // Chapter headings can precede a group; reserve that group before the
      // heading chain consumes its start marker, so no chapter is orphaned.
      for (let j = i; j < next; j++) {
        for (const height of [blocks[j].groupStart ? spanHeight(j, 'groupId') : 0,
          blocks[j].fieldId !== blocks[j - 1]?.fieldId ? spanHeight(j, 'fieldId') : 0]) {
          if (height && prefix + height <= roomAt(pages.length + 1)) needed = Math.max(needed, prefix + height);
        }
        prefix += heights[j];
      }
      if (current.length && used + needed > room()) flush();
      for (let heading = i; heading < next; heading++) append(blocks[heading]);
      i = next - 1;
      continue;
    }
    if (used + measure(block) <= room()) { append(block); continue; }
    if (!block.text) { flush(); append(block); continue; }
    // Fill the available tail with real text instead of moving an entire long
    // paragraph to another page. Keep the preceding heading with its first lines.
    if (current.length && !current[current.length - 1].keepWithNext && room() - used < minimum(block)) flush();
    let remaining = block;
    while (remaining) {
      if (used + measure(remaining) <= room()) { append(remaining); break; }
      const part = takeFragment(remaining, Math.max(0, room() - used), measure);
      if (!part) {
        if (current.length) { flush(); continue; }
        // Atomic content cannot be shortened. Preserve it for the reader to size.
        append(remaining); break;
      }
      append(part.head);
      remaining = part.tail;
      if (remaining) flush();
    }
  }
  flush();
  return pages.length ? pages : [[]];
}
