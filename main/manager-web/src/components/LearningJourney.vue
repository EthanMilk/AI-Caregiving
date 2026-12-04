<template>
  <section class="learning-journey">
    <template v-if="section==='courses' && !historical">
      <div class="today-heading"><div><h3>今日学习</h3><p class="muted">{{ today.day }} · 每日目标 {{ today.targetMinutes || 10 }} 分钟</p></div><el-button size="small" :loading="busy" @click="load">刷新</el-button></div>
      <p>{{ today.notice }}</p>
      <ol v-if="today.tasks && today.tasks.length" class="daily-tasks"><li v-for="task in today.tasks" :key="task.id"><div><span class="task-kind">{{ task.purpose==='REVIEW'?'复习':'新课' }}</span><strong>{{ task.title }}</strong><p class="muted">预计 {{ task.minutes }} 分钟 · {{ taskStatus(task) }}</p></div><el-button v-if="writable && ['READY','ACTIVE'].includes(task.status)" size="small" type="primary" plain :loading="busy" @click="start(task.id)">{{ task.status==='ACTIVE'?'继续':'开始' }}</el-button></li></ol>
      <p v-else class="muted">开启学习后可按计划生成任务，也可直接从课程列表选择。</p>
      <p class="muted">设备可说“开始学习”“开始复习”“简单一点”“分步骤讲”。待评分任务确认后会自动更新。</p>
      <div v-if="writable" class="journey-actions"><el-button size="small" :disabled="busy" @click="start()">开始今日任务</el-button><el-button size="small" :disabled="busy" @click="rebuild">重新安排未开始任务</el-button></div>
      <education-course-editor v-if="writable" :key="childId+':'+ageStage" :child-id="childId" @published="$emit('refresh')" />
    </template>
    <template v-if="section==='records'">
      <div class="today-heading"><h3>学习进展</h3><div class="journey-actions"><el-select v-model="days" size="small" @change="load"><el-option :value="1" label="今日" /><el-option :value="7" label="最近7天" /><el-option :value="30" label="最近30天" /></el-select><el-select v-model="subject" size="small" @change="load"><el-option value="" label="全部学科" /><el-option v-for="s in ['语文','数学','英语']" :key="s" :value="s" :label="s" /></el-select><el-button size="small" :disabled="!report || busy" @click="exportReport">导出记录</el-button></div></div>
      <template v-if="report"><div class="learning-metrics"><div><strong>{{ report.summary.completedLessons }}</strong><span>完成学习次数</span></div><div><strong>{{ report.summary.masteredRuns }}</strong><span>评估通过次数</span></div><div><strong>{{ report.summary.needsPractice }}</strong><span>还需练习次数</span></div><div><strong>{{ report.summary.pendingAssessment }}</strong><span>等待评分或复核</span></div></div>
        <p>作答 {{ report.summary.answeredQuestions }} 题 · 请求教学帮助 {{ report.summary.helpCount }} 次 · 完成复习 {{ report.summary.completedReviews }} 次</p><p>{{ report.nextStep }}</p>
        <details v-if="report.knowledge.length"><summary>查看各知识点最近情况</summary><div v-for="row in report.knowledge" :key="row.subject+row.knowledgePoint" class="knowledge-row"><strong>{{ row.knowledgePoint }}</strong><span>{{ row.subject }} · {{ assessmentLabel(row.status) }}<template v-if="row.score!=null"> · {{ row.score }} 分</template></span></div></details>
        <p class="muted">{{ report.notice }} 同一知识点的新课与复习分别计为一次学习。</p>
      </template>
    </template>
    <p v-if="message" role="status">{{ message }}</p>
  </section>
</template>
<script>
import { educationRequest as request } from '@/apis/module/education';
import EducationCourseEditor from '@/components/EducationCourseEditor.vue';
export default {
  components:{EducationCourseEditor},props:{childId:String,ageStage:{type:String,default:'current'},historical:Boolean,writable:Boolean,section:String,today:{type:Object,default:()=>({})}},
  data:()=>({report:null,days:7,subject:'',busy:false,message:'',epoch:0,disposed:false}),
  watch:{childId(){this.reset();},ageStage(){this.reset();},section(){this.reset();}},
  mounted(){this.load();},beforeDestroy(){this.disposed=true;this.epoch++;},
  methods:{
    context(){return {epoch:++this.epoch,child:this.childId,stage:this.ageStage,section:this.section};},
    current(c){return !this.disposed&&c.epoch===this.epoch&&c.child===this.childId&&c.stage===this.ageStage&&c.section===this.section;},
    reset(){this.epoch++;this.report=null;this.message='';this.busy=false;this.load();},
    assessmentLabel(value){return {MASTERED:'评估通过',NEEDS_PRACTICE:'还需练习',WAITING:'待评分或复核',IN_PROGRESS:'进行中'}[value]||value;},
    taskStatus(task){return task.status==='DONE'?this.assessmentLabel(task.outcome):{READY:'尚未开始',ACTIVE:'进行中',WAITING:'待评分或复核'}[task.status]||task.status;},
    async load(){if(!this.childId)return;const c=this.context();this.message='';
      if(this.section==='courses'){this.$emit('refresh');return;}
      try{const value=await request(`/children/${c.child}/learning-report?ageStage=${encodeURIComponent(c.stage)}&days=${this.days}&subject=${encodeURIComponent(this.subject)}`);if(this.current(c))this.report=value;}catch(e){if(this.current(c))this.message=e.message;}
    },
    async start(taskId){if(this.busy||this.historical||!this.writable)return;const c=this.context();this.busy=true;this.message='';
      try{const run=await request(`/children/${c.child}/today/start`,'POST',taskId?{taskId}:{});if(!this.current(c))return;if(run)this.$emit('run',run);else this.message='今日任务已完成或等待评分，可刷新查看';this.$emit('refresh');}catch(e){if(this.current(c))this.message=e.message;}finally{if(this.current(c))this.busy=false;}
    },
    async rebuild(){if(this.busy||!this.writable||this.historical)return;const c=this.context();this.busy=true;
      try{await request(`/children/${c.child}/today/rebuild`,'POST');if(this.current(c))this.$emit('refresh');}catch(e){if(this.current(c))this.message=e.message;}finally{if(this.current(c))this.busy=false;}
    },
    exportReport(){
      if(!this.report)return;const columns=['课程','学科','学习年级','学习类型','状态','最低题目分数','作答题数','帮助次数','开始时间'];
      const cell=value=>'"'+String(value??'').replace(/^[=+@-]/,"'$&").replace(/"/g,'""')+'"';
      const rows=this.report.records.map(r=>[r.title,r.subject,r.grade,r.purpose==='REVIEW'?'复习':'学习',this.assessmentLabel(r.status),r.score,r.answered,r.helpCount,r.createdAt]);
      const blob=new Blob(['\ufeff'+[columns,...rows].map(row=>row.map(cell).join(',')).join('\r\n')],{type:'text/csv;charset=utf-8'});
      const url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download='学习记录-'+new Date().toLocaleDateString('sv-SE',{timeZone:'Asia/Shanghai'})+'.csv';a.click();URL.revokeObjectURL(url);
    }
  }
};
</script>
<style scoped>
.learning-journey{padding:18px;background:#f6f9fd;border:1px solid #dce5ef;border-radius:14px;margin:12px 0 22px}.today-heading{display:flex;justify-content:space-between;gap:16px;align-items:center;flex-wrap:wrap}.today-heading h3{margin:0}.muted{color:#607084;line-height:1.6;font-size:13px}.daily-tasks{padding:0;list-style:none}.daily-tasks li{display:flex;justify-content:space-between;gap:16px;padding:14px 0;border-bottom:1px solid #e2e9f1;align-items:center}.daily-tasks p{margin:6px 0 0}.task-kind{display:inline-block;margin-right:10px;color:#376c9e}.journey-actions{display:flex;gap:8px;flex-wrap:wrap}.journey-actions .el-select{width:140px}.learning-metrics{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:18px 0}.learning-metrics div{padding:14px;background:white;border:1px solid #e3e9f1;border-radius:10px}.learning-metrics strong{display:block;font-size:25px;color:#285a87}.learning-metrics span{font-size:12px;color:#607084}.knowledge-row{display:flex;justify-content:space-between;gap:12px;padding:12px 0;border-bottom:1px solid #e2e9f1}summary{cursor:pointer}@media(max-width:650px){.learning-metrics{grid-template-columns:repeat(2,minmax(0,1fr))}.daily-tasks li,.knowledge-row{align-items:flex-start;flex-direction:column}.learning-journey{padding:14px}}
</style>
