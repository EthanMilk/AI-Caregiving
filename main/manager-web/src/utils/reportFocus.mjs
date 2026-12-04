// A reading aid built only from existing report fields, never a new assessment.
export function buildReportFocus(report) {
  const body = report?.body || {};
  if (body.restricted) return null;
  const observations = Array.isArray(body.observations) ? body.observations : [];
  const items = observations.flatMap((item, index) => {
    const uncertainty = typeof item.uncertainty === 'string' ? item.uncertainty.trim() : '';
    const clue = typeof item.text === 'string' ? item.text.trim() : '';
    if (!uncertainty && !clue) return [];
    return [{ key: `observation-${index}-title`, observationId: item.observationId,
      title: item.title || `线索 ${index + 1}`, text: uncertainty || clue,
      label: uncertainty ? '仍待核实' : '对话线索 · AI整理', uncertain: !!uncertainty }];
  });
  const actions = body.schemaVersion === 2 ? body.parentActions : body.parentSuggestions;
  let conversations = (Array.isArray(actions) ? actions : []).flatMap((action, index) => {
    const item = typeof action === 'string' ? { text: action } : action || {};
    const words = typeof item.sampleWords === 'string' ? item.sampleWords.trim() : '';
    const suggestion = typeof item.text === 'string' ? item.text.trim() : '';
    if (!words && !suggestion) return [];
    return [{ key: `parent-${index}-title`, observationId: item.observationId,
      title: item.title || `建议 ${index + 1}`, text: words || suggestion, isWords: !!words, isQuestion: !!words && /[？?]/u.test(words) }];
  });
  if (items.length === 1 && items[0].observationId) conversations = conversations.filter(item => !item.observationId || item.observationId === items[0].observationId);
  let defaultConversation = items.length < 2 && conversations.length === 1 ? conversations[0].key : '';
  if (items.length === 1 && items[0].uncertain && items[0].observationId) {
    const questions = conversations.filter(item => item.isQuestion && item.observationId === items[0].observationId);
    if (questions.length === 1) defaultConversation = questions[0].key;
  }
  const count = body.coverage?.childMessages;
  return { items, conversations, defaultConversation,
    coverage: Number.isInteger(count) && count >= 0 ? `依据 ${count} 条孩子表达 · AI整理，需结合情境核实` : '依据本次报告所引用的对话 · AI整理，需结合情境核实' };
}
