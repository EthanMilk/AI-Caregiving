<template>
  <section v-if="suggestion" class="suggestion-panel parent-panel" :aria-label="heading">
    <h4><i class="el-icon-chat-dot-round" aria-hidden="true" /> {{ heading }}</h4>
    <div class="action-item">
      <h5 v-if="suggestion.title">{{ suggestion.title }}</h5>
      <div v-if="suggestion.sampleWords" class="suggestion-block">
        <strong>可以这样说</strong>
        <p>{{ suggestion.sampleWords }}</p>
      </div>
      <div class="suggestion-block">
        <strong>具体怎么做</strong>
        <ol v-if="suggestion.steps"><li v-for="(step, i) in suggestion.steps" :key="i">{{ step }}</li></ol>
        <p v-else>{{ suggestion.text }}</p>
      </div>
      <div v-if="suggestion.observe" class="suggestion-block">
        <strong>留意孩子的反应</strong>
        <p>{{ suggestion.observe }}</p>
      </div>
    </div>
    <nav v-if="suggestions.length > 1" class="suggestion-navigation" :aria-label="heading + '分页'">
      <span aria-live="polite">第 {{ page }} 条 / 共 {{ suggestions.length }} 条</span>
      <div>
        <el-button size="mini" :disabled="page === 1" @click="page--">上一条建议</el-button>
        <el-button size="mini" :disabled="page === suggestions.length" @click="page++">下一条建议</el-button>
      </div>
    </nav>
  </section>
</template>

<script>
export default {
  name: 'MonitorParentSuggestions',
  props: { heading: String, suggestions: { type: Array, required: true } },
  data: () => ({ page: 1 }),
  computed: {
    suggestion() {
      const value = this.suggestions[this.page - 1];
      return typeof value === 'string' ? { text: value } : value;
    }
  },
  watch: {
    'suggestions.length'(count) { this.page = Math.min(this.page, Math.max(1, count)); }
  }
};
</script>

<style scoped>
.parent-panel{border:1px solid #d4deef;border-radius:8px;padding:12px;min-width:0;background:#fff}
h4{font-size:14px;margin:0 0 8px;padding-bottom:8px;border-bottom:1px solid #e5ebf5;color:#425e8b}
h5{font-size:14px;margin:0 0 4px}.action-item{display:grid;gap:6px}
.suggestion-block{padding:7px 9px;border-radius:6px;background:#f6f8fc;overflow-wrap:anywhere}
.suggestion-block strong{font-size:12px;color:#526986}.suggestion-block p{margin:3px 0 0}.suggestion-block ol{margin:3px 0 0;padding-left:19px}
.suggestion-navigation{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:6px;margin-top:8px;padding:0;color:#526986;font-size:13px}
</style>
