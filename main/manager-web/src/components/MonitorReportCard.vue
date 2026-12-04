<template>
  <article class="monitor-report report-reader" aria-label="观察报告阅读器">
    <aside class="report-directory" aria-label="报告目录">
      <h3>报告目录</h3>
      <p v-if="childName" class="directory-child">{{ childName }}</p>
      <p class="directory-meta">{{ body.ageBand || '年龄以报告为准' }} · {{ document.detailed ? '详版报告' : '简版报告' }}</p>
      <button v-if="focusSummary" type="button" class="report-focus-entry" :class="{ active: inFocus }" :aria-current="inFocus ? 'location' : null" @click="goToFocus">本次要点</button>
      <nav><div v-for="chapter in directory" :key="chapter.id" class="directory-section"><button type="button" :class="{ active: activeChapter === chapter.id }" :disabled="!chapter.page" :aria-current="activeChapter === chapter.id ? 'location' : null" @click="goToChapter(chapter.id)"><span class="chapter-number">{{ chapter.number }}</span><span class="chapter-title">{{ chapter.title }}</span><span class="chapter-page">{{ chapter.page || '—' }}</span></button><div v-if="chapter.children.length" class="chapter-children"><button v-for="entry in chapter.children" :key="entry.key" type="button" :class="{ selected: selectedTarget === entry.key }" :aria-current="selectedTarget === entry.key ? 'location' : null" @click="goToAnchor(entry.key)"><span>{{ entry.title }}</span><span class="chapter-page">{{ entry.page }}</span></button></div></div></nav>
      <p class="directory-progress">{{ inFocus && focusSummary ? '当前阅读：本次要点' : `当前阅读：第 ${page} 页 / 共 ${pages.length} 页` }}</p>
    </aside>
    <div class="mobile-directory"><label for="report-chapter-select">报告目录</label><select id="report-chapter-select" :value="navigationValue" @change="selectNavigation($event.target.value)"><option v-if="focusSummary" value="focus">本次要点</option><template v-for="chapter in directory"><option :key="chapter.id" :value="chapter.id" :disabled="!chapter.page">{{ chapter.number }} {{ chapter.title }}{{ chapter.page ? ` · 第${chapter.page}页` : ' · 暂无内容' }}</option><option v-for="entry in chapter.children" :key="entry.key" :value="entry.key">　{{ entry.title }} · 第{{ entry.page }}页</option></template></select></div>
    <div class="report-paper-pane">
      <p v-if="['RUNNING', 'PENDING'].includes(report.jobState)" class="report-job-note" role="status">新报告正在后台生成，完成后自动更新；当前仍可阅读上一份报告。</p>
      <div v-if="actionsVisible" class="reader-chat-action"><button type="button" :disabled="!chatAvailable" :title="chatUnavailableReason" @click="$emit('chat', [])">查看聊天记录</button></div>
      <div ref="viewport" class="report-paper-scroll" role="region" aria-label="报告正文，向下滚动连续阅读" tabindex="0" @scroll.passive="trackScroll" @wheel.passive="releaseNavigation" @touchstart.passive="releaseNavigation" @pointerdown="releaseNavigation" @keydown="releaseNavigation">
        <section v-if="focusSummary" ref="focus" class="report-focus" aria-label="本次要点" tabindex="-1">
          <h2>本次要点</h2>
          <template v-if="focusSummary.items.length === 1">
            <p class="focus-topic">{{ focusSummary.items[0].title }} · {{ focusSummary.items[0].label }}</p>
            <p class="focus-statement">{{ focusSummary.items[0].text }}</p>
          </template>
          <template v-else-if="focusSummary.items.length">
            <p class="focus-statement">本次记录涉及 {{ focusSummary.items.length }} 条线索</p>
            <div v-for="item in focusSummary.items" :key="item.key" class="focus-item"><h3>{{ item.title }} · {{ item.label }}</h3><p>{{ item.text }}</p></div>
          </template>
          <p v-else class="focus-statement">本次不足以形成有依据的观察，可先倾听并补充情境。</p>
          <p class="focus-coverage">{{ focusSummary.coverage }}</p>
          <div v-if="focusSummary.conversations.length" class="focus-communication">
            <div class="focus-example-heading"><h3>{{ focusConversation ? (focusConversation.isQuestion ? '可以先这样问' : focusConversation.isWords ? '可以这样沟通' : '可参考的建议') : '可选择的沟通示例' }}</h3><label v-if="focusSummary.conversations.length > 1 || !focusSummary.defaultConversation" class="focus-example-choice">沟通示例<select v-model="selectedCommunication" aria-label="选择沟通示例"><option value="">请选择</option><option v-for="item in focusSummary.conversations" :key="item.key" :value="item.key">{{ item.title }}</option></select></label></div>
            <template v-if="focusConversation"><p class="focus-example">{{ focusConversation.text }}</p><button type="button" class="focus-source-link" @click="goToAnchor(focusConversation.key)">查看对应建议</button></template>
            <p v-else class="focus-choice-note">选择一条沟通示例，结合当时情境使用。</p>
          </div>
          <button type="button" class="focus-source-link focus-full-report" @click="goToChapter('overview')">阅读完整报告 ↓</button>
        </section>
        <div v-for="(blocks, index) in pages" :key="index" class="report-sheet" :class="{ 'sheet-last': index === pages.length - 1 }" :data-page-index="index" :aria-label="`报告第${index + 1}页`" :style="paperStyle(index)" tabindex="-1" ref="sheet">
          <header class="paper-header" :class="{ 'paper-header-first': index === 0 }"><div class="paper-running-header"><span :title="index ? pageContext(blocks) : ''">{{ index ? pageContext(blocks) : '智控台 · 成长观察报告' }}</span><span v-if="childName" :title="childName">{{ childName }}</span></div><template v-if="index === 0"><div class="full-report-heading"><h1>完整报告</h1><button v-if="disclosures.length" type="button" class="expand-report-details" :aria-expanded="allDetailsExpanded ? 'true' : 'false'" @click="toggleAllDetails">{{ allDetailsExpanded ? '收起补充解释' : '展开全部补充解释' }}</button></div><p>{{ date(report.createdAt) }}<span v-if="body.ageBand"> · {{ body.ageBand }}</span> · {{ document.detailed ? '详版报告' : '简版报告' }}</p></template></header>
          <div class="paper-content"><MonitorReportBlock v-for="block in blocks" :key="block.key" :block="block" :expanded="isDetailExpanded(block.disclosureId)" :chat-available="chatAvailable && !document.restricted" :chat-unavailable-reason="chatUnavailableReason" @chat="$emit('chat', $event)" @navigate="goToAnchor($event)" @toggle="toggleDetails" /></div>
          <footer class="paper-footer"><span>AI整理，需结合实际核实；不用于诊断。</span><span>第 {{ index + 1 }} 页 / 共 {{ pages.length }} 页</span></footer>
        </div>
      </div>
      <span class="reading-status" aria-live="polite">{{ inFocus && focusSummary ? '当前阅读本次要点，向下滚动阅读完整报告。' : `当前阅读第 ${page} 页，共 ${pages.length} 页。向下滚动继续阅读。` }}</span>
    </div>
    <div v-if="canWrite && actionsVisible" class="card-actions"><el-button size="small" :disabled="!shareEvidence || busy || document.restricted" @click="$emit('evidence')">依据与纠错</el-button><el-button size="small" type="primary" :disabled="busy" @click="$emit('feedback')">反馈实际情况</el-button><el-button size="small" :disabled="busy" @click="$emit('plan')">设置陪伴计划</el-button><el-button v-if="!document.restricted" size="small" type="text" :disabled="busy || !canGenerate" @click="$emit('regenerate')">重新生成{{ document.detailed ? '' : '详版' }}</el-button></div>
    <div class="report-measurement" :style="{ width: sheetWidth + 'px' }" aria-hidden="true" inert>
      <div v-for="variant in [0, 1]" :key="variant" class="report-sheet" :style="sheetStyle"><header class="paper-header" :class="{ 'paper-header-first': variant === 0 }"><div class="paper-running-header"><span>{{ variant ? '报告正文（续）' : '智控台 · 成长观察报告' }}</span><span v-if="childName">{{ childName }}</span></div><template v-if="variant === 0"><div class="full-report-heading"><h1>完整报告</h1><button v-if="disclosures.length" type="button" class="expand-report-details">{{ allDetailsExpanded ? '收起补充解释' : '展开全部补充解释' }}</button></div><p>{{ date(report.createdAt) }}<span v-if="body.ageBand"> · {{ body.ageBand }}</span> · {{ document.detailed ? '详版报告' : '简版报告' }}</p></template></header><div class="paper-content" ref="measureBody"><MonitorReportBlock v-for="block in visibleBlocks" :key="block.key" :block="block" :expanded="isDetailExpanded(block.disclosureId)" measure /></div><footer class="paper-footer"><span>AI整理，需结合实际核实；不用于诊断。</span><span>第 1 页 / 共 999 页</span></footer></div><div ref="fragmentProbe" class="fragment-probe" />
    </div>
  </article>
</template>

<script>
import MonitorReportBlock from './MonitorReportBlock.vue';
import { buildReportDocument, paginateReportDocument, estimateReportBlock } from '../utils/reportDocument.mjs';
import { buildReportFocus } from '../utils/reportFocus.mjs';

export default {
  name: 'MonitorReportCard',
  components: { MonitorReportBlock },
  props: { report: { type: Object, required: true }, childName: String, canWrite: Boolean, shareEvidence: Boolean, canGenerate: Boolean, busy: Boolean, actionsVisible: { type: Boolean, default: true }, chatAvailable: Boolean, chatUnavailableReason: String },
  data: () => ({ page: 1, selectedChapter: 'overview', selectedTarget: '', measuredPages: null, sheetWidth: 880, sheetHeight: 1245, anchor: null, layoutEpoch: 0, expandedDetails: {}, inFocus: true, selectedCommunication: '' }),
  computed: {
    body() { return this.report.body || {}; },
    document() { return buildReportDocument(this.report, { canWrite: this.canWrite }); },
    disclosures() { return this.document.blocks.filter(block => block.disclosureId); },
    allDetailsExpanded() { return this.disclosures.length > 0 && this.disclosures.every(block => this.isDetailExpanded(block.disclosureId)); },
    visibleBlocks() {
      const blocks = this.document.blocks.filter(block => !block.optionalGroup || this.isDetailExpanded(block.optionalGroup));
      return blocks.map((block, index) => ({ ...block,
        ...(block.disclosureId ? { keepWithNext: this.isDetailExpanded(block.disclosureId) } : {}),
        groupStart: !!block.groupId && block.groupId !== blocks[index - 1]?.groupId,
        groupEnd: !!block.groupId && block.groupId !== blocks[index + 1]?.groupId
      }));
    },
    focusSummary() { return buildReportFocus(this.report); },
    focusConversation() { return this.focusSummary?.conversations.find(item => item.key === this.selectedCommunication) || null; },
    pages() { return this.measuredPages || paginateReportDocument(this.visibleBlocks); },
    blockIndices() { return new Map(this.document.blocks.map((block, index) => [block.key, index])); },
    directory() {
      const pageOf = key => this.pages.findIndex(blocks => blocks.some(block => block.originKey === key)) + 1;
      return this.document.chapters.map(chapter => {
        const blocks = this.document.blocks.filter(block => block.chapter === chapter.id);
        const target = blocks.find(block => block.kind === 'heading' && block.level === 2) || blocks[0];
        let groups = blocks.filter(block => chapter.id === 'observations' ? /^observation-\d+-title$/.test(block.key)
          : chapter.id === 'parents' ? /^parent-\d+-title$/.test(block.key)
            : chapter.id === 'practice' && /^practice-\d+-title$/.test(block.key));
        if (groups.length < 2) groups = [];
        return { ...chapter, targetKey: target?.key, page: target ? pageOf(target.key) : 0,
          children: groups.map(block => ({ key: block.key, title: (block.headingNumber || '') + block.text, page: pageOf(block.key) })) };
      });
    },
    activeChapter() { return this.inFocus && this.focusSummary ? 'focus' : this.selectedChapter; },
    navigationValue() { return this.inFocus && this.focusSummary ? 'focus' : this.directory.some(chapter => chapter.children.some(entry => entry.key === this.selectedTarget)) ? this.selectedTarget : this.activeChapter; },
    sheetStyle() { return { width: this.sheetWidth + 'px', height: this.sheetHeight + 'px' }; },
  },
  watch: {
    'report.id'() { this.page = 1; this.selectedChapter = 'overview'; this.selectedTarget = ''; this.anchor = null; this.expandedDetails = {}; this.inFocus = true; this.selectedCommunication = this.focusSummary?.defaultConversation || ''; this._navigationIntent = null; this._pendingNavigation = null; this._pendingDetailFocus = null; },
    focusSummary: { immediate: true, handler(value) {
      if (!value) { this.inFocus = false; this.selectedChapter = 'overview'; this.selectedTarget = ''; }
      if (!value || !value.conversations.some(item => item.key === this.selectedCommunication)) this.selectedCommunication = value?.defaultConversation || '';
    } },
    visibleBlocks() { this.layoutEpoch++; this.measuredPages = null; this.page = Math.min(this.page, this.pages.length); this.scheduleLayout(); },
    childName() { this.scheduleLayout(); }
  },
  mounted() {
    this.scheduleLayout();
    if (typeof ResizeObserver !== 'undefined') { this._reportResize = new ResizeObserver(() => this.scheduleLayout()); this._reportResize.observe(this.$refs.viewport); }
    window.addEventListener('resize', this.scheduleLayout);
    window.document.fonts?.ready.then(() => { if (!this._isDestroyed) this.scheduleLayout(); });
  },
  beforeDestroy() {
    this.layoutEpoch++;
    this._reportResize?.disconnect();
    window.removeEventListener('resize', this.scheduleLayout);
    if (this._reportFrame) (window.cancelAnimationFrame || window.clearTimeout)(this._reportFrame);
    if (this._reportScrollFrame) (window.cancelAnimationFrame || window.clearTimeout)(this._reportScrollFrame);
  },
  methods: {
    isDetailExpanded(id) { return !!this.expandedDetails[id]; },
    preserveDetailAnchor(closingIds) {
      this.captureAnchor();
      const source = this.document.blocks.find(block => block.key === this.anchor?.originKey);
      if (!source?.optionalGroup || !closingIds.includes(source.optionalGroup)) return;
      const heading = this.disclosures.find(block => block.disclosureId === source.optionalGroup);
      const viewport = this.$refs.viewport;
      const node = Array.from(viewport.querySelectorAll('[data-origin-key]')).find(item => item.dataset.originKey === heading.key);
      this.anchor = { originKey: heading.key, offset: 0, sourceText: heading.text, top: node ? Math.max(16, node.getBoundingClientRect().top - viewport.getBoundingClientRect().top) : 16 };
    },
    toggleDetails(id) {
      const heading = this.disclosures.find(block => block.disclosureId === id);
      if (!heading) return;
      this.preserveDetailAnchor(this.isDetailExpanded(id) ? [id] : []);
      const viewport = this.$refs.viewport;
      const node = Array.from(viewport.querySelectorAll('[data-origin-key]')).find(item => item.dataset.originKey === heading.key);
      if (node) {
        const top = node.getBoundingClientRect().top - viewport.getBoundingClientRect().top;
        this.anchor = { originKey: heading.key, offset: 0, sourceText: heading.text,
          top: Math.min(Math.max(16, viewport.clientHeight - 48), Math.max(16, top)) };
      }
      if (this.$el.contains(window.document.activeElement) && window.document.activeElement.closest('.detail-toggle')) this._pendingDetailFocus = id;
      this.$set(this.expandedDetails, id, !this.isDetailExpanded(id));
    },
    toggleAllDetails() {
      const closing = this.allDetailsExpanded;
      this.preserveDetailAnchor(closing ? this.disclosures.map(block => block.disclosureId) : []);
      this.expandedDetails = Object.fromEntries(this.disclosures.map(block => [block.disclosureId, !closing]));
    },
    scheduleLayout() {
      if (this._isDestroyed) return;
      this._reportLayoutPending = true;
      if (this._reportFrame) (window.cancelAnimationFrame || window.clearTimeout)(this._reportFrame);
      this._reportFrame = (window.requestAnimationFrame || (callback => window.setTimeout(callback, 16)))(() => { this._reportFrame = null; this.layoutPages(); });
    },
    async layoutPages() {
      const viewport = this.$refs.viewport;
      if (!viewport || viewport.clientWidth < 100) { this._reportLayoutPending = false; return; }
      const epoch = ++this.layoutEpoch;
      const anchor = this.anchor;
      const padding = window.getComputedStyle(viewport);
      const availableWidth = viewport.clientWidth - parseFloat(padding.paddingLeft || 0) - parseFloat(padding.paddingRight || 0);
      this.sheetWidth = Math.min(900, Math.max(240, availableWidth));
      this.sheetHeight = Math.max(700, Math.round(this.sheetWidth * 297 / 210));
      await this.$nextTick();
      if (this._isDestroyed || epoch !== this.layoutEpoch) return;
      const bodies = this.$refs.measureBody || [];
      const body = bodies[0];
      const probe = this.$refs.fragmentProbe;
      if (!body || !probe || body.clientHeight < 100) { this._reportLayoutPending = false; return; }
      probe.style.width = body.clientWidth + 'px';
      const nodes = new Map(Array.from(body.children).map(node => [node.dataset.originKey, node]));
      const sources = new Map(this.visibleBlocks.map(block => [block.key, block]));
      const measure = block => {
        const node = nodes.get(block.originKey);
        if (!node) return estimateReportBlock(block);
        if (sources.get(block.originKey)?.text === block.text && !block.continuation) return node.getBoundingClientRect().height;
        const clone = node.cloneNode(true);
        const copy = clone.querySelector('[data-block-text]');
        if (copy) copy.textContent = block.text;
        const continuation = clone.querySelector('[data-continuation]');
        if (continuation) continuation.style.display = block.continuation ? '' : 'none';
        const marker = clone.querySelector('.list-marker');
        if (marker && block.continuation) marker.textContent = '续';
        probe.appendChild(clone);
        const height = clone.getBoundingClientRect().height;
        clone.remove();
        return height;
      };
      const lineHeight = parseFloat(window.getComputedStyle(body.querySelector('.report-block') || body).lineHeight) || 23;
      const pages = paginateReportDocument(this.visibleBlocks, { capacity: index => bodies[index ? 1 : 0].clientHeight - 2, measure, lineHeight });
      if (this._isDestroyed || epoch !== this.layoutEpoch) return;
      this.measuredPages = pages;
      this.page = Math.min(this.page, pages.length);
      await this.$nextTick();
      if (this._isDestroyed || epoch !== this.layoutEpoch) return;
      this.restoreAnchor(anchor);
      if (this._pendingDetailFocus) {
        const heading = this.disclosures.find(block => block.disclosureId === this._pendingDetailFocus);
        const node = heading && Array.from(viewport.querySelectorAll('[data-origin-key]')).find(item => item.dataset.originKey === heading.key);
        node?.querySelector('.detail-toggle')?.focus({ preventScroll: true });
        this._pendingDetailFocus = null;
      }
      if (this._navigationIntent) this._navigationIntent.scrollTop = viewport.scrollTop;
      this._reportLayoutPending = false;
      if (this._pendingNavigation) {
        const pending = this._pendingNavigation; this._pendingNavigation = null;
        this.goToAnchor(pending.key, pending.main); return;
      }
      this.trackScroll();
    },
    paperStyle(index) { return { ...this.sheetStyle, ...(index === this.pages.length - 1 ? { height: 'auto', minHeight: '260px' } : {}) }; },
    pageContext(blocks) {
      const first = blocks[0];
      if (!first) return '成长观察报告（续）';
      const startsSection = first.kind === 'heading' && (first.level === 2 || /^(observation|practice|parent)-\d+-title$/.test(first.originKey));
      return startsSection ? '智控台 · 成长观察报告' : (first.readingContext || this.document.chapters.find(chapter => chapter.id === first.chapter)?.title || '成长观察报告') + '（续）';
    },
    textRect(copy, offset) {
      if (!copy) return null;
      const walker = window.document.createTreeWalker(copy, 4);
      let node, remaining = Math.max(0, offset), last;
      while ((node = walker.nextNode())) {
        last = node;
        if (remaining < node.textContent.length) break;
        remaining -= node.textContent.length;
      }
      node = node || last;
      if (!node || !node.textContent.length) return copy.getBoundingClientRect();
      const range = window.document.createRange();
      const start = Math.min(remaining, node.textContent.length - 1);
      range.setStart(node, start); range.setEnd(node, start + 1);
      return typeof range.getBoundingClientRect === 'function' ? range.getBoundingClientRect() : copy.getBoundingClientRect();
    },
    captureAnchor() {
      const viewport = this.$refs.viewport;
      if (!viewport || (viewport.scrollTop < 1 && !this._navigationIntent)) { this.anchor = null; return; }
      if (this.inFocus && this.$refs.focus && !this._navigationIntent) { this.anchor = { focus: true, scrollTop: viewport.scrollTop }; return; }
      const rect = viewport.getBoundingClientRect();
      const copies = Array.from(viewport.querySelectorAll('[data-block-text]'));
      const y = rect.top + Math.min(200, viewport.clientHeight / 3);
      const intent = this._navigationIntent;
      const intended = intent && copies.find(copy => copy.closest('[data-origin-key]').dataset.originKey === intent.key);
      const copy = intended || copies.find(node => { const r = node.getBoundingClientRect(); return r.top <= y && r.bottom > y; })
        || copies.find(node => { const r = node.getBoundingClientRect(); return r.top >= rect.top && r.top < rect.bottom; });
      if (!copy) return;
      const block = copy.closest('[data-origin-key]');
      let offset = 0;
      if (!intended) {
        const cr = copy.getBoundingClientRect();
        const pointY = Math.max(cr.top + 1, Math.min(y, cr.bottom - 1));
        const doc = window.document;
        const position = doc.caretPositionFromPoint?.(cr.left + 2, pointY);
        const caret = position ? { startContainer: position.offsetNode, startOffset: position.offset } : doc.caretRangeFromPoint?.(cr.left + 2, pointY);
        if (caret && copy.contains(caret.startContainer)) {
          const prefix = doc.createRange(); prefix.selectNodeContents(copy); prefix.setEnd(caret.startContainer, caret.startOffset);
          offset = prefix.toString().length;
        }
      }
      offset = Math.min(offset, Math.max(0, copy.textContent.length - 1));
      const source = this.document.blocks.find(item => item.key === block.dataset.originKey);
      this.anchor = { originKey: block.dataset.originKey, offset: Number(block.dataset.fragmentOffset || 0) + offset,
        top: this.textRect(copy, offset).top - rect.top, sourceText: source?.text };
    },
    restoreAnchor(anchor) {
      const viewport = this.$refs.viewport;
      if (!anchor) { viewport.scrollTop = 0; return; }
      if (anchor.focus) { viewport.scrollTop = anchor.scrollTop; return; }
      const source = this.document.blocks.find(block => block.key === anchor.originKey && block.text === anchor.sourceText)
        || this.document.blocks.find(block => block.text === anchor.sourceText);
      const target = source && Array.from(viewport.querySelectorAll('[data-origin-key]')).find(node => node.dataset.originKey === source.key
        && Number(node.dataset.fragmentOffset) <= anchor.offset
        && Number(node.dataset.fragmentOffset) + (node.querySelector('[data-block-text]')?.textContent.length || 1) > anchor.offset);
      if (!target) { viewport.scrollTop = 0; this._navigationIntent = null; return; }
      const copy = target.querySelector('[data-block-text]');
      const rect = this.textRect(copy, anchor.offset - Number(target.dataset.fragmentOffset || 0)) || target.getBoundingClientRect();
      viewport.scrollTop += rect.top - viewport.getBoundingClientRect().top - anchor.top;
    },
    releaseNavigation() { this._navigationIntent = null; },
    trackScroll() {
      if (this._reportScrollFrame || this._isDestroyed) return;
      this._reportScrollFrame = (window.requestAnimationFrame || (callback => window.setTimeout(callback, 16)))(() => {
        this._reportScrollFrame = null;
        const viewport = this.$refs.viewport;
        if (!viewport || !viewport.clientHeight || this._reportLayoutPending) return;
        const top = viewport.getBoundingClientRect().top;
        if (this.$refs.focus && this.$refs.focus.getBoundingClientRect().bottom > top + 32 && !this._navigationIntent) {
          this.inFocus = true; this.selectedTarget = ''; this.page = 1; this.captureAnchor(); return;
        }
        this.inFocus = false;
        const sheets = Array.from(viewport.querySelectorAll('.report-sheet'));
        const index = sheets.findIndex(sheet => sheet.getBoundingClientRect().bottom > top + 64);
        const sheet = sheets[index < 0 ? sheets.length - 1 : index];
        if (!sheet) return;
        const nodes = Array.from(sheet.querySelectorAll('[data-origin-key]'));
        let block = nodes.find(node => node.getBoundingClientRect().bottom > top + 32) || nodes[nodes.length - 1];
        const intent = this._navigationIntent;
        if (intent && Math.abs(intent.scrollTop - viewport.scrollTop) < 2) {
          block = Array.from(viewport.querySelectorAll('[data-origin-key]')).find(node => node.dataset.originKey === intent.key) || block;
        } else {
          this._navigationIntent = null;
          if (viewport.scrollTop >= viewport.scrollHeight - viewport.clientHeight - 2) block = viewport.querySelector('.report-sheet:last-child .paper-content')?.lastElementChild || block;
        }
        if (block) {
          this.page = Number(block.closest('.report-sheet').dataset.pageIndex) + 1;
          this.selectedChapter = block.dataset.chapter;
          const chapter = this.directory.find(item => item.id === block.dataset.chapter);
          const position = this.blockIndices.get(block.dataset.originKey);
          this.selectedTarget = this._navigationIntent?.main ? '' : chapter?.children.slice().reverse().find(entry => this.blockIndices.get(entry.key) <= position)?.key || '';
          this.captureAnchor();
        }
      });
    },
    goToChapter(id) {
      const chapter = this.directory.find(item => item.id === id);
      if (!chapter?.page) return;
      this.goToAnchor(chapter.targetKey, true);
    },
    goToFocus() {
      this.inFocus = true; this.selectedTarget = ''; this.page = 1; this.anchor = null; this._navigationIntent = null; this._pendingNavigation = null;
      this.$refs.viewport.scrollTop = 0;
      this.$refs.focus?.focus({ preventScroll: true });
    },
    selectNavigation(value) { if (value === 'focus') this.goToFocus(); else if (this.directory.some(chapter => chapter.id === value)) this.goToChapter(value); else this.goToAnchor(value); },
    goToAnchor(key, main = false) {
      const source = this.document.blocks.find(block => block.key === key);
      if (!source) return;
      this.inFocus = false;
      this.selectedChapter = source.chapter; this.selectedTarget = main ? '' : key;
      this.page = this.pages.findIndex(blocks => blocks.some(block => block.originKey === key)) + 1;
      if (this._reportLayoutPending) { this._pendingNavigation = { key, main }; return; }
      this.$nextTick(() => {
        const viewport = this.$refs.viewport;
        const target = viewport && Array.from(viewport.querySelectorAll('[data-origin-key]')).find(node => node.dataset.originKey === key);
        if (!target) return;
        viewport.scrollTop += target.getBoundingClientRect().top - viewport.getBoundingClientRect().top - 16;
        target.setAttribute('tabindex', '-1'); target.focus({ preventScroll: true });
        this._navigationIntent = { key, main, scrollTop: viewport.scrollTop };
        this.captureAnchor(); this.trackScroll();
      });
    },
    date(value) { return value ? new Date(value).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false }) : '生成时间以报告为准'; }
  }
};
</script>

<style scoped>
.report-reader{display:grid;grid-template-columns:218px minmax(0,1fr);height:100%;min-height:0;overflow:hidden;text-align:left;color:#222;background:#fff;font-family:"Microsoft YaHei","PingFang SC",sans-serif;font-size:16px;font-weight:400}
.report-directory{min-height:0;overflow-y:auto;padding:24px 18px;border-right:1px solid #e5e5e5;background:#fff}
.report-directory h3{margin:0 0 14px;font-size:16px;line-height:1.6;font-weight:600;color:#222}
.directory-child,.directory-meta{margin:3px 0;font-size:14px;line-height:1.7;color:#666;overflow-wrap:anywhere}
.report-focus-entry{display:block;width:100%;margin:22px 0 8px;padding:10px 9px;border:0;border-left:2px solid transparent;background:none;font:inherit;font-size:14px;text-align:left;color:#444;cursor:pointer}
.report-focus-entry.active{border-left-color:#325c9c;color:#325c9c;font-weight:600}
.report-directory nav{margin:0;padding:0}
.report-directory nav button{display:grid;grid-template-columns:22px minmax(0,1fr) 22px;gap:7px;align-items:start;width:100%;border:0;border-bottom:1px solid #efefef;border-left:2px solid transparent;background:none;padding:12px 0 12px 8px;font:inherit;font-size:14px;line-height:1.7;text-align:left;color:#555;cursor:pointer}
.chapter-page{font-size:14px;text-align:right;color:#777}
.report-directory nav button.active{border-left-color:#325c9c;color:#325c9c}
.report-directory nav button:disabled{color:#999;cursor:default}
.directory-progress{border-top:1px solid #e5e5e5;margin:16px 0 0;padding-top:14px;font-size:14px;line-height:1.7;color:#666}
.chapter-children{padding:2px 0 7px 28px}
.report-directory .chapter-children button{grid-template-columns:minmax(0,1fr) 22px;border:0;padding:7px 3px;font-size:14px;line-height:1.6;color:#666}
.report-directory .chapter-children button.selected{color:#325c9c;font-weight:600}
.mobile-directory{display:none}
.report-paper-pane{display:flex;flex-direction:column;min-width:0;min-height:0}
.report-paper-scroll{flex:1;min-height:0;padding:24px 26px;overflow:auto;overscroll-behavior:contain;scrollbar-gutter:stable;overflow-anchor:none;background:#fff}
.report-focus{box-sizing:border-box;max-width:900px;margin:0 auto 24px;padding:4px 32px 28px;border-bottom:1px solid #ddd;outline:none}
.report-focus h2{margin:0 0 18px;font-size:14px;font-weight:400;line-height:1.7;color:#666}
.focus-topic{margin:0 0 10px;font-size:14px;line-height:1.7;color:#666}
.focus-statement{margin:0;font-size:20px;font-weight:600;line-height:1.75;color:#222;white-space:pre-wrap;overflow-wrap:anywhere}
.focus-coverage{margin:14px 0 0;font-size:14px;line-height:1.7;color:#666}
.focus-item{margin-top:18px}.focus-item h3{margin:0 0 6px;font-size:16px;font-weight:600;line-height:1.75}.focus-item p{margin:0;font-size:16px;line-height:1.85;white-space:pre-wrap;overflow-wrap:anywhere}
.focus-communication{margin-top:26px;padding-top:20px;border-top:1px solid #e5e5e5}
.focus-example-heading{display:flex;justify-content:space-between;align-items:baseline;gap:10px 20px;flex-wrap:wrap;margin-bottom:12px}
.focus-example-heading h3{margin:0;font-size:16px;line-height:1.7;font-weight:600;color:#222}
.focus-example-choice{display:flex;align-items:center;gap:8px;font-size:14px;line-height:1.7;color:#666}
.focus-example-choice select{max-width:260px;min-width:100px;padding:4px 6px;border:1px solid #d7d7d7;border-radius:3px;background:#fff;color:#444;font:inherit;font-size:14px}
.focus-example,.focus-choice-note{margin:0;font-size:16px;line-height:1.85;font-weight:400;color:#333;white-space:pre-wrap;overflow-wrap:anywhere}
.focus-choice-note{color:#666}
.focus-source-link,.expand-report-details{border:0;background:none;padding:4px 0;font:inherit;font-size:14px;font-weight:400;line-height:1.7;color:#325c9c;cursor:pointer;text-align:left}
.focus-source-link{margin-top:9px}.focus-full-report{display:block;margin-top:22px}
.full-report-heading{display:flex;align-items:baseline;justify-content:space-between;gap:12px;flex-wrap:wrap}
.report-sheet{box-sizing:border-box;display:flex;flex-direction:column;margin:0 auto 24px;padding:20px 32px 18px;border:0;background:#fff;color:#222;box-shadow:none;outline:none;overflow:visible}
.report-sheet:last-child{margin-bottom:0}
.paper-header{flex-shrink:0;padding-bottom:12px}
.paper-running-header{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:14px;align-items:center;padding-bottom:9px;border-bottom:1px solid #e5e5e5;font-size:14px;line-height:1.7;color:#666;font-weight:400}
.paper-running-header>span{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.paper-running-header>span:last-child{max-width:280px}
.paper-header h1{margin:16px 0 6px;font-size:20px;line-height:1.7;font-weight:600;color:#222}
.paper-header>p{margin:0;font-size:14px;line-height:1.7;color:#666}
.paper-content{flex:1;min-height:0}
.paper-footer{display:flex;flex-shrink:0;justify-content:space-between;align-items:start;gap:12px;margin-top:10px;padding-top:10px;border-top:1px solid #e5e5e5;font-size:14px;line-height:1.7;color:#666}
.paper-footer>span:last-child{flex-shrink:0}
.sheet-last .paper-content{flex:0 0 auto}.sheet-last .paper-footer{margin-top:14px}
.report-job-note{margin:0;padding:10px 20px;border-bottom:1px solid #e5e5e5;font-size:14px;line-height:1.7;color:#555;background:#fff}
.reader-chat-action{display:flex;justify-content:flex-end;padding:10px 22px 0}
.reader-chat-action button{border:1px solid #d7d7d7;background:#fff;padding:6px 10px;border-radius:3px;color:#325c9c;font:inherit;font-size:14px;cursor:pointer}
.reader-chat-action button:disabled{color:#999;cursor:default}
.card-actions{grid-column:1/-1;display:flex;justify-content:flex-end;flex-wrap:wrap;gap:8px;padding:12px 20px;background:#fff;border-top:1px solid #e5e5e5}.card-actions .el-button{margin:0}
.report-measurement{position:fixed;left:-100000px;top:0;visibility:hidden;pointer-events:none;z-index:-1}.report-measurement .report-sheet{margin:0}.fragment-probe{box-sizing:border-box}
.reading-status{position:absolute;width:1px;height:1px;margin:-1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap}
.report-focus-entry:focus-visible,.report-directory button:focus-visible,.focus-source-link:focus-visible,.expand-report-details:focus-visible{outline:2px solid #325c9c;outline-offset:2px;border-radius:2px}
.focus-source-link:hover,.expand-report-details:hover{text-decoration:underline;text-underline-offset:4px}
@media(max-width:1050px){.report-reader{grid-template-columns:190px minmax(0,1fr)}.report-directory{padding:20px 12px}.report-paper-scroll{padding:20px 16px}.report-focus{padding-left:24px;padding-right:24px}.report-sheet{padding-left:24px;padding-right:24px}.paper-running-header>span:last-child{max-width:200px}.chapter-children{padding-left:22px}}
@media(max-width:700px){.report-reader{display:flex;flex-direction:column}.report-directory{display:none}.mobile-directory{display:flex;align-items:center;gap:9px;flex-shrink:0;padding:10px 12px;border-bottom:1px solid #e5e5e5;background:#fff;font-size:14px}.mobile-directory label{white-space:nowrap;color:#666}.mobile-directory select{min-width:0;flex:1;padding:6px;border:1px solid #d7d7d7;border-radius:3px;background:#fff;color:#444;font:inherit}.report-paper-pane{flex:1}.report-paper-scroll{padding:20px 12px}.report-focus{padding:0 10px 24px;margin-bottom:18px}.report-focus h2{margin-bottom:14px}.focus-communication{margin-top:22px;padding-top:16px}.focus-example-heading{gap:8px;margin-bottom:10px}.focus-example-choice{width:100%}.focus-example-choice select{min-width:0;max-width:100%;flex:1}.focus-full-report{margin-top:18px}.report-sheet{padding:16px 10px}.paper-running-header{gap:8px}.paper-running-header>span:last-child{max-width:115px}.paper-footer{gap:8px}.full-report-heading{gap:6px}.card-actions{padding:10px;gap:6px}}
</style>
