<template>
  <div class="learning-home">
    <section class="today-card" aria-labelledby="today-title">
      <img class="learning-mascot" :src="mascot" alt="" aria-hidden="true" />
      <div class="today-content">
        <div class="today-title-row"><h2 id="today-title">今天的小目标</h2><span class="goal-pill">每日 {{ today.targetMinutes || 10 }} 分钟</span></div>
        <div v-if="tasks.length" class="today-progress"><span>已完成 {{ completed }} / {{ tasks.length }} 项</span><progress :value="completed" :max="tasks.length" aria-label="今日任务完成进度" /></div>
        <div v-if="nextTask && canStudy" class="today-focus">
          <span class="lesson-symbol" aria-hidden="true">{{ nextTask.purpose === 'REVIEW' ? '↻' : '✦' }}</span>
          <div class="today-task-copy"><span class="task-purpose">{{ nextTask.purpose === 'REVIEW' ? '温习一下' : '探索新知识' }}</span><h3>{{ nextTask.title }}</h3><p>约 {{ nextTask.minutes }} 分钟 · {{ nextTask.status === 'ACTIVE' ? '接着上次继续' : '按自己的节奏来' }}</p></div>
          <el-button type="primary" :loading="busy" :disabled="!writable" @click="$emit('start', nextTask.id)"><i class="el-icon-video-play" /> {{ nextTask.status === 'ACTIVE' ? '继续学习' : '开始学习' }}</el-button>
        </div>
        <div v-else class="today-focus today-empty"><div><h3>{{ emptyTitle }}</h3><p>{{ emptyDescription }}</p></div><el-button v-if="!historical" type="primary" :disabled="busy || !(canStudy ? writable : canConfigure)" @click="$emit(canStudy ? 'navigate' : 'settings', 'courses')">{{ canStudy ? '去课程乐园' : '学习设置' }}</el-button><el-button v-else @click="$emit('navigate','records')">查看成长记录</el-button></div>
        <p v-if="canStudy" class="device-voice-tip"><i class="el-icon-microphone" /> 也可以对设备说：开始学习</p>
        <div v-for="task in finishedTasks" :key="task.id" class="today-completed"><i class="el-icon-circle-check" /><span>{{ task.status === 'WAITING' ? '作答已保存 · 待评分或复核' : '已完成' }}：{{ task.title }}</span><small>约 {{ task.minutes }} 分钟</small></div>
        <details v-if="hasHiddenTasks" class="today-all-tasks"><summary>查看全部 {{ tasks.length }} 项任务</summary><div v-for="task in tasks" :key="task.id"><span>{{ task.title }}</span><span>{{ taskLabel(task) }}</span><el-button v-if="['READY','ACTIVE'].includes(task.status)" type="text" :disabled="!canStudy || !writable || busy" @click="$emit('start',task.id)">{{ task.status==='ACTIVE'?'继续':'开始' }}</el-button></div></details>
        <div v-if="canStudy && writable" class="today-secondary"><el-button type="text" size="small" :disabled="busy" @click="$emit('rebuild')">调整未开始的任务</el-button><el-button type="text" size="small" @click="$emit('navigate','plans')">查看学习计划 <i class="el-icon-arrow-right" /></el-button></div>
      </div>
    </section>

    <div class="home-grid">
      <section class="home-panel home-reading" aria-labelledby="resume-title"><header><h2 id="resume-title">继续读一本书</h2><button class="quiet-link" @click="$emit('shelf')">进入书架 <i class="el-icon-right" /></button></header>
        <div v-if="recentBook" class="home-book"><span class="illustrated-cover" aria-hidden="true"><i class="el-icon-reading" /><span>{{ recentBook.title }}</span></span><div class="home-book-copy"><h3>{{ recentBook.title }}</h3><p>{{ recentBook.completed ? '这本书已经读完啦' : '上次读到第 '+(Number(recentBook.readingIndex || 0)+1)+' 段' }}<template v-if="recentBook.paragraphCount"> · 共 {{ recentBook.paragraphCount }} 段</template></p><progress v-if="recentBook.paragraphCount" :value="recentBook.completed ? recentBook.paragraphCount : Number(recentBook.readingIndex || 0)+1" :max="recentBook.paragraphCount" aria-label="书签位置" /><el-button type="primary" plain size="medium" :disabled="!canOpenBook" @click="$emit('read',recentBook.id)">{{ historical ? '回看原文' : recentBook.completed ? '再读一遍' : '继续阅读' }}</el-button></div></div>
        <div v-else class="home-empty"><i class="el-icon-reading" /><p>挑一本喜欢的书，开始新的发现。</p><el-button type="primary" plain size="small" @click="$emit('shelf')">去看看书架</el-button></div>
      </section>
      <section class="home-panel home-reviews" aria-labelledby="home-reviews-title"><header><h2 id="home-reviews-title">再练一练，就更熟悉啦</h2><span class="review-count">{{ dueCount }} 项待复习</span></header><template v-if="dueReviews.length"><button v-for="review in dueReviews.slice(0,2)" :key="review.id" class="home-review-row" :disabled="!canStudy || !writable || busy" @click="$emit('review',review)"><span class="review-symbol" aria-hidden="true"><i :class="review.itemType==='WORD'?'el-icon-edit':'el-icon-notebook-2'" /></span><span>{{ review.title }}</span><i class="el-icon-arrow-right" /></button></template><p v-else class="home-empty-copy">{{ historical ? '历史复习安排可在成长记录中回看。' : '今天没有到期的复习，继续探索吧。' }}</p><button class="quiet-link review-all" @click="$emit('navigate','reviews')">查看复习清单 <i class="el-icon-right" /></button></section>
      <section class="home-panel home-dictionary" aria-labelledby="quick-lookup-title"><header><h2 id="quick-lookup-title">遇到不认识的字？</h2></header><form class="quick-lookup" @submit.prevent="lookup"><el-input v-model="query" maxlength="64" label="快捷查词" placeholder="查汉字、词语或英文单词" prefix-icon="el-icon-search" clearable /><el-button type="primary" native-type="submit" :disabled="!query.trim()">查一查</el-button></form><div class="lookup-suggestions"><button v-for="word in ['明','星','apple']" :key="word" @click="$emit('lookup',word)">{{ word }}</button></div></section>
      <section class="home-panel home-week" aria-labelledby="week-title"><header><h2 id="week-title">{{ historical ? '这一段的成长' : '这一周的小脚印' }}</h2><button class="quiet-link" @click="$emit('navigate','records')">查看成长记录 <i class="el-icon-right" /></button></header><div v-if="!historical" class="home-metrics"><div><i class="el-icon-reading" /><span><strong>{{ summary.completedLessons || 0 }} <small>节</small></strong>完成课程</span></div><div><i class="el-icon-edit" /><span><strong>{{ summary.answeredQuestions || 0 }} <small>题</small></strong>已作答</span></div></div><p class="encouragement">{{ historical ? '每个年龄阶段的尝试，都有迹可循。' : '每一次尝试，都值得被看见。' }}</p></section>
    </div>
  </div>
</template>
<script>
import mascot from '@/assets/learning/reading-robot.png';
export default {
  name:'LearningHome',
  props:{workspace:{type:Object,default:()=>({})},recentBook:Object,canStudy:Boolean,canOpenBook:Boolean,canConfigure:Boolean,writable:Boolean,historical:Boolean,busy:Boolean},
  data:()=>({query:'',mascot}),
  computed:{
    today(){return this.workspace.today || {};}, tasks(){return (this.today.tasks || []).filter(t=>t.status!=='SUPERSEDED');},
    completed(){return this.tasks.filter(t=>t.status==='DONE').length;},
    nextTask(){return this.tasks.find(t=>t.status==='ACTIVE') || this.tasks.find(t=>t.status==='READY');},
    finishedTasks(){return this.tasks.filter(t=>['DONE','WAITING'].includes(t.status)).slice(0,2);},
    hasHiddenTasks(){return this.tasks.length > this.finishedTasks.length + (this.nextTask && this.canStudy ? 1 : 0);},
    summary(){return this.workspace.weeklyLearning || {};},
    dueReviews(){return (this.workspace.reviews || []).filter(r=>r.dueAt && new Date(r.dueAt).getTime()<=Date.now());},
    dueCount(){return this.historical ? 0 : Number(this.summary.reviewsDue ?? this.dueReviews.length);},
    emptyTitle(){return this.historical?'回看这个阶段的学习':!this.canStudy?'准备好，一起开始吧':this.today.planUnavailable?'先调整一下学习计划':this.tasks.length && this.completed===this.tasks.length?'今天的任务完成啦！':this.tasks.some(t=>t.status==='WAITING')?'回答已保存，正在等待评估':'今天想学点什么？';},
    emptyDescription(){return this.historical?'当前为历史档案，新的学习请切回当前年龄段。':!this.canStudy?'完成学习设置，就能安排适合自己的课程。':this.today.planUnavailable?'当前计划已暂停或到期，可在学习计划中调整。':'可以选择喜欢的课程，也可以读书、查词。';}
  },
  methods:{lookup(){const word=this.query.trim();if(word)this.$emit('lookup',word);},taskLabel(task){return {READY:'尚未开始',ACTIVE:'进行中',WAITING:'待评分或复核',DONE:task.outcome==='MASTERED'?'评估通过':task.outcome==='NEEDS_PRACTICE'?'还需练习':'已完成'}[task.status] || task.status;}}
};
</script>
