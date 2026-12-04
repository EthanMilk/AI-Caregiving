<template>
  <div class="report-block" :class="['block-' + block.kind, 'level-' + (block.level || 0), { grouped: block.groupId, 'group-start': block.groupStart && !block.continuation, 'group-end': block.groupEnd }]" :data-block-key="block.key" :data-origin-key="block.originKey" :data-fragment-offset="block.offset || 0" :data-chapter="block.chapter" :data-group-id="block.groupId">
    <component :is="'h' + (block.level || 4)" v-if="block.kind === 'heading'" class="block-heading">
      <button v-if="block.disclosureId" type="button" class="detail-toggle" :aria-expanded="expanded ? 'true' : 'false'" @click="$emit('toggle', block.disclosureId)"><span class="disclosure-marker" aria-hidden="true">{{ expanded ? '−' : '+' }}</span><span data-block-text>{{ block.text }}</span><small>{{ block.detailCount ? `（${block.detailCount}条）` : '' }} · {{ expanded ? '收起' : '展开' }}</small></button>
      <template v-else>
      <span v-if="block.headingNumber" class="heading-number">{{ block.headingNumber }}</span>
      <span data-block-text>{{ block.text }}</span>
      <small v-if="block.context" class="block-context">{{ block.context }}</small>
      <small v-if="block.domain" class="block-context">{{ domainLabel(block.domain) }}</small>
      </template>
    </component>
    <dl v-else-if="block.kind === 'meta'" class="document-meta"><div v-for="(entry, i) in block.entries" :key="i"><dt>{{ entry.label }}</dt><dd>{{ entry.value }}</dd></div></dl>
    <div v-else-if="block.kind === 'evidence'" class="document-evidence">
      <div class="evidence-label">对话摘要 · AI整理<span v-show="block.continuation" data-continuation>（续）</span></div>
      <p class="block-copy evidence-copy" data-block-text>{{ block.text }}</p>
      <div class="document-evidence-source"><small>引用 {{ block.evidenceIds.length }} 条孩子表达<span v-if="block.hasGuardianCorrection"> · 含监护人修订</span></small><button type="button" :disabled="measure || !chatAvailable || !block.evidenceIds.length" :title="chatUnavailableReason" @click="$emit('chat', block.evidenceIds)">查看对应原文</button></div>
    </div>
    <button v-else-if="block.kind === 'reference'" type="button" class="observation-reference" @click="$emit('navigate', block.targetKey)"><span data-block-text>{{ block.text }}</span><span aria-hidden="true"> ↗</span></button>
    <div v-else-if="block.kind === 'bullet' || block.kind === 'step'" class="document-list-item"><span class="list-marker">{{ block.continuation ? '续' : block.marker || '•' }}</span><p class="block-copy" data-block-text>{{ block.text }}</p></div>
    <blockquote v-else-if="block.kind === 'quote'" class="block-copy document-quote" data-block-text>{{ block.text }}</blockquote>
    <p v-else class="block-copy" data-block-text>{{ block.text }}</p>
  </div>
</template>

<script>
export default {
  name: 'MonitorReportBlock',
  props: { block: { type: Object, required: true }, chatAvailable: Boolean, chatUnavailableReason: String, measure: Boolean, expanded: Boolean },
  methods: { domainLabel(value) { return { EMOTION: '情绪表达', PEERS: '同伴相处', EXPRESSION: '沟通需要', COPING: '应对尝试', STRENGTHS: '积极资源', CONTEXT: '情境' }[value] || '待核实的解释'; } }
};
</script>

<style scoped>
.report-block{box-sizing:border-box;padding:0 0 14px;color:#333;overflow-wrap:anywhere;font-size:16px;line-height:1.85;font-weight:400}
.block-copy{margin:0;font-size:16px;font-weight:400;line-height:1.85;white-space:pre-wrap;overflow-wrap:anywhere}
.block-heading{display:block;margin:0;font-weight:600;line-height:1.75;color:#222}
.level-2{padding-top:24px;padding-bottom:12px;border-bottom:1px solid #ddd}.level-2 .block-heading{font-size:20px;font-weight:600}
.grouped{padding-left:0;padding-right:0;border:0}.group-start{padding-top:20px;padding-bottom:8px}.group-end{padding-bottom:24px}
.level-3 .block-heading{font-size:16px;font-weight:600}
.level-4{padding-top:14px;padding-bottom:6px}.level-4 .block-heading{font-size:16px;font-weight:600;color:#333}
.level-5{padding-top:8px;padding-bottom:6px}.level-5 .block-heading{font-size:14px;font-weight:600;color:#555}
.level-5.group-end{padding-bottom:24px}
.heading-number{margin-right:5px}.block-context{display:inline-block;margin-left:12px;font-size:14px;font-weight:400;color:#666}
.document-meta{display:flex;flex-wrap:wrap;gap:12px 30px;margin:0;padding:5px 0 10px}.document-meta dt{font-size:14px;color:#666}.document-meta dd{margin:3px 0 0;font-size:16px;font-weight:400;color:#333}
.document-evidence{border:0;border-left:2px solid #ddd;border-radius:0;padding:6px 0 6px 16px;background:transparent;color:#333}
.evidence-label{font-size:14px;font-weight:400;line-height:1.7;color:#666}.evidence-copy{margin-top:7px;color:#333}
.document-evidence-source{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-top:9px;font-size:14px;line-height:1.7;color:#666}.document-evidence-source small{font-size:14px}
.document-evidence-source button{border:0;background:none;padding:3px 0;font:inherit;font-size:14px;font-weight:400;line-height:1.7;color:#325c9c;cursor:pointer}.document-evidence-source button:disabled{color:#888;cursor:default}
.document-list-item{display:flex;align-items:flex-start;gap:10px}.list-marker{min-width:20px;flex-shrink:0;color:#666}
.document-quote{padding:6px 0 6px 16px;border-left:2px solid #ddd;border-radius:0;background:transparent}
.block-notice{color:#555}
.detail-toggle,.observation-reference{border:0;background:none;padding:3px 0;font:inherit;font-size:14px;font-weight:400;line-height:1.7;text-align:left;color:#325c9c;cursor:pointer}
.detail-toggle{display:flex;align-items:baseline;flex-wrap:wrap;gap:7px}.detail-toggle small{font-size:14px;font-weight:400;color:#666}.disclosure-marker{display:inline-block;min-width:14px;font-size:14px}
.block-reference{padding-bottom:6px}
.detail-toggle:hover,.observation-reference:hover{text-decoration:underline;text-underline-offset:4px}
.detail-toggle:focus-visible,.observation-reference:focus-visible,.document-evidence-source button:focus-visible{outline:2px solid #325c9c;outline-offset:3px;border-radius:2px}
@media(max-width:600px){.block-context{margin-left:8px}.document-meta{gap:10px 20px}.document-evidence,.document-quote{padding-left:12px}}
</style>
