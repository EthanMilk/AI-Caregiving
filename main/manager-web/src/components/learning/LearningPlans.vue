<template>
  <section class="learning-plans" aria-labelledby="plan-library-title">
    <div v-if="currentPlan" class="active-plan-summary"><span class="section-eyebrow">当前计划</span><h3>{{ currentPlan.title }}</h3><p>已完成 {{ currentPlan.completedCount }} / {{ currentPlan.lessonCount }} 节 · 每日 {{ currentPlan.minutes }} 分钟</p><progress :value="currentPlan.completedCount" :max="currentPlan.lessonCount || 1" aria-label="计划进度" /><el-button v-if="writable && !historical" size="small" :disabled="busy" @click="$emit('pause')">暂停计划</el-button></div>
    <div class="section-heading"><h3 id="plan-library-title">我的学习计划</h3><el-button v-if="writable && !historical" type="primary" :disabled="busy" @click="$emit('create')"><i class="el-icon-plus" /> 制定计划</el-button></div>
    <form class="plan-filters" @submit.prevent="search"><el-input v-model="query" clearable placeholder="搜索计划名称" label="搜索学习计划" @clear="search" /><el-select v-model="status" aria-label="计划状态" @change="search"><el-option label="全部状态" value="" /><el-option label="草稿" value="DRAFT" /><el-option label="已发布" value="PUBLISHED" /><el-option label="已暂停" value="PAUSED" /><el-option label="已到期" value="EXPIRED" /></el-select><el-button native-type="submit" :loading="loading">搜索</el-button></form>
    <p v-if="error" class="panel-error" role="alert">{{ error }} <el-button type="text" @click="load">重试</el-button></p>
    <div v-loading="loading" :aria-busy="loading"><article v-for="plan in items" :key="plan.id" class="plan-library-row"><div><h4>{{ plan.title }}</h4><p>{{ lessonSummary(plan) }} · 每日 {{ plan.minutes }} 分钟 · {{ plan.days }} 天</p><small>{{ date(plan.publishedAt || plan.createdAt) }}</small></div><el-tag size="small" :type="plan.status==='PUBLISHED'?'success':'info'">{{ label(plan.status) }}</el-tag><el-button v-if="writable && !historical && plan.status!=='PUBLISHED'" size="small" :disabled="busy" @click="$emit('publish',plan)">{{ plan.status==='DRAFT'?'预览并发布':'重新发布' }}</el-button></article><div v-if="!loading && !error && !items.length" class="empty-state"><i class="el-icon-date" /><p>{{ query || status ? '没有匹配的计划，试试调整筛选。' : '还没有学习计划，可以从一小步开始。' }}</p></div></div>
    <el-pagination v-if="total" background :current-page="page" :page-size="pageSize" :total="total" :pager-count="5" layout="total, prev, pager, next" @current-change="changePage" />
  </section>
</template>
<script>
import { educationRequest as request } from '@/apis/module/education';
export default {
  name:'LearningPlans', props:{childId:String,ageStage:{type:String,default:'current'},historical:Boolean,writable:Boolean,busy:Boolean,currentPlan:Object,lessons:{type:Array,default:()=>[]},revision:Number},
  data:()=>({query:'',appliedQuery:'',status:'',page:1,pageSize:10,total:0,items:[],loading:false,error:'',epoch:0,disposed:false}),
  watch:{childId(){this.reset();},ageStage(){this.reset();},revision(){this.load();}},mounted(){this.load();},beforeDestroy(){this.disposed=true;this.epoch++;},
  methods:{
    reset(){this.epoch++;this.items=[];this.total=0;this.page=1;this.query='';this.appliedQuery='';this.status='';this.load();},
    search(){this.appliedQuery=this.query.trim();this.page=1;this.load();},changePage(page){this.page=page;this.load();},
    async load(){if(!this.childId||this.disposed)return;const epoch=++this.epoch;this.loading=true;this.error='';try{const result=await request(`/children/${encodeURIComponent(this.childId)}/plans?page=${this.page}&pageSize=${this.pageSize}&ageStage=${encodeURIComponent(this.ageStage)}&status=${this.status}&query=${encodeURIComponent(this.appliedQuery)}`);if(this.disposed||epoch!==this.epoch)return;this.items=result.items;this.total=Number(result.total);const last=Math.max(1,Math.ceil(this.total/this.pageSize));if(this.page>last){this.page=last;this.load();}}catch(e){if(!this.disposed&&epoch===this.epoch){this.items=[];this.error=e.message;}}finally{if(epoch===this.epoch)this.loading=false;}},
    label(status){return {DRAFT:'草稿',PUBLISHED:'已发布',PAUSED:'已暂停',EXPIRED:'已到期'}[status] || status;},
    date(value){return value?new Date(value).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}):'';},
    lessonSummary(plan){let ids=plan.lessonIds;try{if(typeof ids==='string')ids=JSON.parse(ids);}catch{ids=[];}return (ids || []).map(id=>this.lessons.find(l=>l.id===id)?.title || id).join('、') || '暂无课程';}
  }
};
</script>
