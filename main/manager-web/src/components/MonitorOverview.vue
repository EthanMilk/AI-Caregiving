<template>
  <section class="companion-overview" aria-label="陪伴概览" :aria-busy="loading">
    <div v-if="error" class="workspace-error" role="alert">{{ error }} <el-button size="small" @click="load">重新加载</el-button></div>
    <div v-if="data && compact" class="companion-brief">
      <button @click="$emit('plans')"><i class="el-icon-position"/> 正在进行的陪伴 <b>{{ plan && !plan.restricted ? (plan.spec && plan.spec.title) || '查看方案' : '查看陪伴计划' }}</b> ›</button>
      <button @click="$emit('messages',Number(data.pendingSafety)>0?'alerts':'')"><i class="el-icon-bell"/> 全部日期待处理 <b>{{ pending }} 项</b> ›</button>
      <button v-if="writable" @click="$emit('feedback',null)">补充家长观察 ›</button>
    </div>
    <template v-else-if="data">
      <div v-if="Number(data.pendingSafety)>0" class="urgent-overview" role="status"><i class="el-icon-warning-outline" /><span>有 {{ data.pendingSafety }} 条安全事项待核实 <small>全部待处理，不受日期筛选影响</small></span><el-button size="small" @click="$emit('messages','alerts')">查看安全事项</el-button></div>
      <div class="overview-top">
        <article class="companion-card insight-card">
          <div class="card-eyebrow"><i class="el-icon-chat-dot-round" /><h2>最近一次对话，有这些线索</h2><span class="soft-tag">AI 整理 · 待核实</span></div>
          <div class="insight-content"><div class="insight-copy">
            <template v-if="report && !report.body.restricted">
              <h3>{{ topic }}</h3>
              <div v-if="data.quote" class="expression-quote"><small>{{ data.quote.correction ? '孩子的表达 · 含监护人修订' : '孩子的表达 · 设备文字记录' }}</small><p>“{{ data.quote.correction || data.quote.content }}”</p></div>
              <p v-else class="insight-statement">{{ summary }}</p>
              <p v-if="data.quote" class="insight-explanation">{{ summary }}</p>
              <p class="card-meta">{{ focus.coverage }} · {{ date(report.createdAt) }}</p>
              <div class="card-actions"><el-button type="primary" @click="$emit('report',report.id)">查看报告{{ canRead ? '与原话' : '' }}</el-button><el-button v-if="writable" @click="$emit('feedback',report.id)">补充我的观察</el-button></div>
            </template>
            <template v-else-if="report"><h3>这份内容需要指定联系人查看</h3><p>这里仅展示当前账号获授权的资料。</p><el-button @click="$emit('report',report.id)">查看可见信息</el-button></template>
            <template v-else><h3>从一次自然的聊天开始</h3><p>{{ child.state === 'ACTIVE' ? '所选时间内还没有可查看的报告。孩子愿意时，和小智聊聊今天吧。' : '先了解观察与分享范围，再决定是否开启。' }}</p><p class="card-meta">资料不足时不会生成关于孩子的判断。</p><el-button @click="$emit(child.state === 'ACTIVE' ? 'records' : 'settings')">{{ child.state === 'ACTIVE' ? '查看已有对话' : '查看设备与隐私' }}</el-button></template>
          </div><img class="companion-mascot" src="@/assets/learning/reading-robot.png" alt="" /></div>
        </article>
        <article class="companion-card attention-card"><div class="card-eyebrow"><i class="el-icon-view" /><h2>需要你看一看</h2><span class="soft-tag peach">{{ pending }}</span></div><p class="card-meta">全部待处理 · 与当前账号的权限一致</p>
          <button v-if="Number(data.pendingSafety)" class="todo-item safety" @click="$emit('messages','alerts')"><span class="todo-icon"><i class="el-icon-warning-outline" /></span><span><strong>{{ data.pendingSafety }} 条安全事项待核实</strong><small>先了解当下情况，再记录处理</small></span><i class="el-icon-arrow-right" /></button>
          <button v-if="Number(data.unreadReports)" class="todo-item" @click="$emit('messages','REPORT')"><span class="todo-icon"><i class="el-icon-document" /></span><span><strong>{{ data.unreadReports }} 份新报告</strong><small>了解对话中的线索与情境</small></span><i class="el-icon-arrow-right" /></button>
          <button v-if="Number(data.pendingAttention)" class="todo-item peach" @click="$emit('messages','attention')"><span class="todo-icon"><i class="el-icon-chat-dot-round" /></span><span><strong>{{ data.pendingAttention }} 条成长关注待核实</strong><small>补充实际沟通，帮助核对线索</small></span><i class="el-icon-arrow-right" /></button>
          <button v-if="Number(data.unreadReviews)" class="todo-item" @click="$emit('messages','REVIEW')"><span class="todo-icon"><i class="el-icon-date" /></span><span><strong>{{ data.unreadReviews }} 份阶段回顾</strong><small>一起看看这段时间的记录</small></span><i class="el-icon-arrow-right" /></button>
          <div v-if="!pending" class="gentle-empty"><i class="el-icon-chat-line-round" /><p>暂时没有需要你处理的事项</p><small>这只表示当前没有待办，仍可随时记录实际沟通。</small></div>
        </article>
      </div>
      <div class="overview-bottom">
        <article class="companion-card plan-preview"><div class="card-eyebrow"><span class="sprout-mark" aria-hidden="true"></span><h2>{{ child.historical ? '这个阶段的陪伴' : '正在进行的陪伴' }}</h2></div>
          <template v-if="plan && !plan.restricted"><h3>{{ plan.spec.title }}</h3><p>{{ progressText }}</p><div class="step-dots" aria-hidden="true"><span v-for="(step,index) in plan.spec.steps" :key="index" :class="{done:index<Number((plan.progress||{}).stepIndex||0)}" /></div><p class="card-meta">回应记录含自述尝试与主动跳过，不作能力评分。</p><p v-if="plan.reviewDay" class="review-date"><i class="el-icon-date" /> 下次回顾 · {{ plan.reviewDay }}</p><el-button @click="$emit('plans',plan.id)">查看陪伴计划 <i class="el-icon-right" /></el-button></template>
          <template v-else><h3>{{ child.historical ? '回看这个阶段的陪伴记录' : '一起选择一个小小的尝试' }}</h3><p>可以从报告建议开始，也可以自己制定。先听听孩子是否愿意。</p><el-button @click="$emit('plans')">查看陪伴计划 <i class="el-icon-right" /></el-button></template>
        </article>
        <article class="companion-card recent-card"><div class="card-eyebrow"><i class="el-icon-tickets" /><h2>近期记录</h2><button class="inline-link" @click="$emit('records')">查看记录 <i class="el-icon-right" /></button></div><ol v-if="data.timeline.length" class="companion-timeline"><li v-for="item in data.timeline" :key="item.kind+item.id"><button @click="openActivity(item)"><time>{{ date(item.createdAt) }}</time><span>{{ activityLabel(item) }}</span></button></li></ol><div v-else class="gentle-empty"><p>这个时间范围内还没有记录</p><small>每一次自然交流，都可以成为下一次沟通的起点。</small></div></article>
        <article class="companion-card conversation-tip"><div class="card-eyebrow"><i class="el-icon-chat-dot-square" /><h2>可以试着这样{{ conversation && !conversation.isQuestion ? '说' : '问' }}</h2></div><span v-if="conversation" class="soft-tag">来自本次报告的沟通建议</span><blockquote v-if="conversation">{{ conversation.text }}</blockquote><p v-else>先听听孩子愿意分享什么。资料有限时，不急着给出解释。</p><p class="card-meta">先听孩子说，也允许暂时不聊。</p><el-button v-if="writable" @click="$emit('feedback',report && !report.body.restricted ? report.id : null)">记下这次沟通 <i class="el-icon-right" /></el-button><el-button v-else-if="report" @click="$emit('report',report.id)">阅读报告</el-button></article>
      </div>
    </template>
    <div v-else-if="loading" class="overview-loading" role="status"><i class="el-icon-loading" /> 正在整理你可以查看的陪伴记录…</div>
  </section>
</template>
<script>
import { monitorRequest } from '@/apis/module/monitor';
import { buildReportFocus } from '@/utils/reportFocus.mjs';
export default {
  name:'MonitorOverview',
  props:{compact:Boolean,childId:String,child:{type:Object,required:true},ageStage:{type:String,default:'current'},days:{type:Number,default:7},revision:Number},
  data:()=>({data:null,loading:false,error:'',epoch:0}),
  computed:{
    accessKey(){return JSON.stringify([this.childId,this.ageStage,this.days,this.child.role,this.child.shareEvidence,this.child.policyVersion,this.child.state]);},
    report(){return this.data && this.data.report;},
    focus(){return this.report && buildReportFocus(this.report);},
    topic(){return this.focus && this.focus.items.length===1 ? this.focus.items[0].title : this.focus && this.focus.items.length>1 ? '这次对话里，有 '+this.focus.items.length+' 条线索' : '先了解孩子当时的表达';},
    summary(){return this.focus && this.focus.items.length===1 ? this.focus.items[0].text : '结合当时的情境，逐条核对孩子的表达。';},
    conversation(){return this.focus && this.focus.conversations.find(c=>c.key===this.focus.defaultConversation);},
    writable(){return this.child.role!=='VIEWER';},
    canRead(){return this.writable && [true,1,'1'].includes(this.child.shareEvidence);},
    plan(){return this.data && this.data.currentPlan;},
    pending(){return this.data ? ['pendingSafety','pendingAttention','unreadReports','unreadReviews'].reduce((n,key)=>n+Number(this.data[key]||0),0):0;},
    progressText(){const p=this.plan.progress||{};const labels={READY:'等待合适的话题，再发出邀请',INVITED:'已安排邀请，等待孩子回应',ACTIVE:'孩子愿意参与，正在继续',DECLINED:'孩子选择不参加，尊重这次决定',PAUSED:'暂时放一放，继续自然聊天',COMPLETED:'本轮流程已结束'};return (labels[p.state]||'已发布，等待开始')+' · 已记录 '+Math.min(Number(p.stepIndex||0),this.plan.spec.steps.length)+' / '+this.plan.spec.steps.length+' 步回应';}
  },
  watch:{accessKey:{immediate:true,handler(){this.data=null;this.load();}},revision(){this.load();}},
  beforeDestroy(){this.epoch++;},
  methods:{
    async load(){if(!this.childId)return;const epoch=++this.epoch,key=this.accessKey;this.loading=true;try{const data=await monitorRequest('/children/'+encodeURIComponent(this.childId)+'/workspace/overview?ageStage='+encodeURIComponent(this.ageStage)+'&days='+this.days);if(epoch!==this.epoch||key!==this.accessKey)return;this.data=data;this.error='';this.$emit('counts',{unread:Number(data.unread||0)});}catch(e){if(epoch===this.epoch){this.data=null;this.error=e.message||'暂时无法加载概览';this.$emit('counts',{unread:null});}}finally{if(epoch===this.epoch)this.loading=false;}},
    date(value){return value?new Date(value).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false}):'时间待确认';},
    activityLabel(item){return {REPORT:'生成了一份对话报告',FEEDBACK:'家长补充了沟通记录',PLAN:'保存了一份陪伴方案'}[item.kind]||'更新了陪伴记录';},
    openActivity(item){if(item.kind==='REPORT')this.$emit('report',item.id);else if(item.kind==='PLAN')this.$emit('plans',item.id);else this.$emit('observations');}
  }
};
</script>
<style scoped>.companion-brief{display:flex;gap:10px;flex-wrap:wrap;margin:13px 0}.companion-brief button{flex:auto;background:#fffef9;border:1px solid #dce2d3;color:#365642;border-radius:9px;padding:10px 14px;text-align:left;cursor:pointer}.companion-brief b{margin:0 8px}</style>
