<template>
  <section class="reading-explanation">
    <h4>AI 讲解</h4>
    <form class="explain-form" @submit.prevent="explain">
      <el-input v-model="question" maxlength="300" aria-label="想了解的问题" placeholder="这一段哪里没读懂？" />
      <el-button native-type="submit" type="primary" plain size="small" :loading="loading">讲解这一段</el-button>
    </form>
    <p class="citation-meta">提交时会将当前段落和提问交给已配置的模型。</p>
    <p v-if="error" role="alert">{{ error }}</p>
    <div v-if="result" class="explain-result" aria-live="polite">
      <p class="explain-answer">{{ result.answer }}</p>
      <details v-for="(citation,index) in citations" :key="citation.index" open>
        <summary>{{ index === 0 ? '出处' : '补充出处' }} · 《{{ citation.title }}》第 {{ citation.index + 1 }} 段</summary>
        <p class="citation-meta">{{ citation.author }} · {{ citation.source }}
          <template v-if="citation.datasetName"> · {{ citation.datasetName }} / {{ citation.documentName }}</template>
          <template v-if="citation.sourceVersion"> · 版本 {{ citation.sourceVersion.slice(0,12) }}</template>
        </p>
        <blockquote>{{ citation.text }}</blockquote>
      </details>
    </div>
  </section>
</template>

<script>
import { educationRequest } from '@/apis/module/education';

export default {
  props: {
    childId: { type: String, required: true },
    reading: { type: Object, required: true }
  },
  data: () => ({ question: '', result: null, error: '', loading: false }),
  computed: {
    citations() { return this.result?.reference ? [this.result.citation, this.result.reference] : [this.result?.citation].filter(Boolean); }
  },
  methods: {
    async explain() {
      if (this.loading) return;
      this.loading = true;
      this.result = null;
      this.error = '';
      try {
        const stage = encodeURIComponent(this.reading.ageStage || 'current');
        const path = `/children/${encodeURIComponent(this.childId)}/books/${encodeURIComponent(this.reading.id)}/explanation?ageStage=${stage}`;
        this.result = await educationRequest(path, 'POST', {
          index: this.reading.index,
          question: this.question.trim() || '请解释这一段'
        });
      } catch (error) {
        this.error = error.message;
      } finally {
        this.loading = false;
      }
    }
  }
};
</script>

<style scoped>
.reading-explanation { margin-top: 18px; border-top: 1px solid #dfe7f6; padding-top: 12px; }
.reading-explanation h4 { margin: 0 0 10px; }
.explain-form { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; }
.explain-form .el-input { flex: 1; min-width: 170px; }
.explain-result { margin-top: 14px; padding: 12px 16px; background: #f1f5ff; border-radius: 8px; }
.explain-answer { margin: 0 0 8px; overflow-wrap: anywhere; }
.explain-result summary { cursor: pointer; color: #3159a1; }
.citation-meta { margin: 4px 0; color: #62779c; font-size: 13px; }
blockquote { margin: 6px 0 0; padding-left: 12px; border-left: 3px solid #c4d6fa; }
</style>
