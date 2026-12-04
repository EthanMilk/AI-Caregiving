<template>
  <section class="plan-chat" aria-label="AI 陪伴方案对话">
    <aside class="plan-chat-history">
      <button type="button" class="plan-primary" :disabled="working" @click="reset()">＋ 新建方案对话</button>
      <h4>方案对话</h4>
      <button v-for="p in conversations" :key="p.id" type="button" :disabled="working" :class="{selected:current && current.planId===p.id}" @click="open(p.id)"><i class="el-icon-chat-line-round"/> {{ p.spec.title }}</button>
      <small v-if="!conversations.length">生成后可在这里继续对话。</small>
      <button type="button" class="manual" :disabled="working" @click="$emit('manual')">手动制定草稿</button>
    </aside>
    <div class="plan-chat-main">
      <header><img src="@/assets/learning/reading-robot.png" alt=""><h3>小智陪伴助手</h3></header>
      <div v-if="!current" class="plan-welcome"><h2>这次想怎样陪伴孩子？</h2><p>告诉我你的想法。我会结合日报、月报、已生成的对话报告和聊天原话拟一份草稿。</p></div>
      <div v-else class="plan-chat-turns" ref="turns" tabindex="0" aria-label="方案制定记录">
        <article v-for="t in current.turns" :key="t.requestId"><p class="guardian-line"><small>家长</small>{{ t.request }}</p><p class="assistant-line"><small>小智</small>{{ t.reply }}</p></article>
      </div>
      <article v-if="current" class="plan-generated-card">
        <small>{{ current.status==='DRAFT'?'待确认草稿':'已保存的方案' }} · {{ current.days }} 天 · 邀请间隔 {{ current.spec.frequencyDays }} 天</small>
        <h3>{{ current.spec.title }}</h3><blockquote>“{{ current.spec.invitation }}”</blockquote>
        <ol><li v-for="(s,i) in current.spec.steps" :key="i">{{ s }}</li></ol><p><b>随时可以停下</b> {{ current.spec.stopRule }}</p><p><b>家长可以配合</b> {{ current.spec.parentSupport }}</p>
        <div v-if="current.status==='DRAFT'" class="plan-card-actions"><button class="plan-primary" :disabled="working" @click="$emit('publish', asPlan)">确认发布方案</button><button class="plan-secondary" :disabled="working" @click="$emit('edit', asPlan)">编辑草稿</button></div>
      </article>
      <p v-if="error" role="status" class="chat-error">{{ error }}</p>
      <form v-if="!current || current.status==='DRAFT'" class="plan-composer" @submit.prevent="send">
        <label><span class="sr-only">家长的要求</span><textarea ref="input" v-model.trim="message" maxlength="1000" :disabled="working" :placeholder="current?'继续调整，例如「开场白再短一点」':'例如，孩子想加入同学的游戏，小智能怎样陪他练习开口？'" @keydown.ctrl.enter.prevent="send"/></label>
        <footer><label>依据日期 <input type="date" v-model="date" :max="today" :disabled="!!current||!!activeSeed.eventId||!!activeSeed.reportId||working"></label>
        <button type="submit" class="plan-primary" :disabled="working||!message||!canGenerate">{{ working?'正在处理…':current?'更新草稿':'生成方案' }}</button></footer>
      </form><p v-if="!canGenerate" class="chat-hint">当前可用手动草稿。AI 生成需要开启观察并获准使用对话原话。</p>
    </div>
    <aside class="plan-chat-sources"><h3>生成依据</h3><p v-if="!current">{{ activeSeed.eventId?'已选中一条聊天原话。':activeSeed.reportId?'已选中一份对话报告。':'生成后可查看引用的资料和对应原话。' }}</p>
      <div v-if="current"><p v-for="m in current.materials" :key="m.label"><b>{{ m.label }}</b><br>{{ m.count }}</p>
        <button v-for="(a,i) in current.citations" :key="a.eventId" class="chat-cite" @click="anchor=a">🔖 引用 {{ i+1 }} · {{ a.corrected?'家长修订':'孩子表达' }}<br>{{ a.time.replace('T',' ').slice(0,16) }} ›</button>
      </div>
    </aside>
    <el-dialog :visible="!!anchor" title="方案引用的原话" custom-class="plan-citation-dialog" append-to-body width="min(800px,96vw)" @close="anchor=null"><MonitorConversation v-if="anchor && current" :child-id="childId" :child-name="child.nickname" :session-id="anchor.sessionId" :permitted="canGenerate" :plan-id="current.planId" :access-key="scope" :highlight-ids="[anchor.eventId]"/></el-dialog>
  </section>
</template>
<script>
import { monitorRequest } from '@/apis/module/monitor';
import { todayInBeijing } from '@/utils/monitorCalendar.mjs';
export default {
  name:'MonitorPlanChat',components:{MonitorConversation:()=>import('./MonitorConversation.vue')},
  props:{childId:String,child:Object,plans:Array,scope:String,seed:{type:Object,default:()=>({})}},
  data:()=>({current:null,message:'',date:todayInBeijing(),today:todayInBeijing(),anchor:null,activeSeed:{},working:false,error:'',epoch:0,requestId:'',fingerprint:''}),
  computed:{
    conversations(){return (this.plans||[]).filter(p=>p.generated&&!p.restricted&&p.spec);},
    canGenerate(){return this.child.state==='ACTIVE' && [1,true,'1'].includes(this.child.shareEvidence) && !this.child.historical;},
    asPlan(){return {...this.current,id:this.current.planId};}
  },
  watch:{scope:'reset',seed:{immediate:true,handler(){this.reset(this.seed);}},plans(){const p=(this.plans||[]).find(x=>x.id===this.current?.planId);if(p?.restricted)this.reset();else if(p&&this.current&&Number(p.revision)>=Number(this.current.revision)){if(Number(p.revision)>Number(this.current.revision))this.open(p.id);else this.current={...this.current,spec:p.spec,status:p.status,days:p.days};}}},
  beforeDestroy(){this.epoch++;},
  methods:{
    reset(seed={}){this.activeSeed=seed?.eventId||seed?.reportId?seed:{};this.epoch++;this.working=false;this.error='';this.current=null;this.anchor=null;this.requestId='';this.fingerprint='';this.date=seed.date||todayInBeijing();this.message=seed.eventId?'请结合这句话和已有报告制定一份陪伴方案。':seed.reportId?'请根据这份报告和近期记录制定陪伴方案。':'';this.$nextTick(()=>this.$refs.input?.focus());},
    async open(id){const seq=++this.epoch;this.working=true;this.error='';this.anchor=null;this.current=null;
      try{const data=await monitorRequest('/children/'+this.childId+'/plans/'+id+'/dialog');if(seq===this.epoch){this.current=data;this.date=data.date;this.message='';}}
      catch(e){if(seq===this.epoch)this.error=e.message;}finally{if(seq===this.epoch)this.working=false;}},
    async send(){if(this.working||!this.message||!this.canGenerate)return;const seq=++this.epoch;this.working=true;this.error='';
      const body={date:this.date,message:this.message,eventId:this.activeSeed.eventId||'',reportId:this.activeSeed.reportId||''};
      if(this.current){body.planId=this.current.planId;body.revision=this.current.revision;}
      const signature=JSON.stringify(body);if(signature!==this.fingerprint){const b=new Uint8Array(16);crypto.getRandomValues(b);this.requestId=Array.from(b,n=>n.toString(16).padStart(2,'0')).join('');this.fingerprint=signature;}
      try{const data=await monitorRequest('/children/'+this.childId+'/plans/dialog','POST',{...body,requestId:this.requestId});if(seq!==this.epoch)return;
        if(data.insufficient){this.error=data.reply;return;}this.current=data;this.date=data.date;this.message='';this.$emit('saved');this.$nextTick(()=>{const box=this.$refs.turns;if(box)box.scrollTop=box.scrollHeight;});}
      catch(e){if(seq===this.epoch)this.error=e.message;}finally{if(seq===this.epoch)this.working=false;}}
  }
};
</script>
<style>
.plan-citation-dialog.el-dialog{display:flex;flex-direction:column;max-height:90vh;margin:5vh auto!important}
.plan-citation-dialog .el-dialog__body{display:flex;flex-direction:column;min-height:0;overflow:hidden}
.plan-citation-dialog .conversation-messages{max-height:53vh}
</style>
<style scoped>
.plan-chat{display:grid;grid-template-columns:minmax(145px,.64fr) minmax(300px,2.6fr) minmax(170px,.83fr);overflow:hidden;background:white;border:1px solid #d9e1d5;border-radius:16px;margin-bottom:16px;color:#294638}.plan-chat-history,.plan-chat-sources{background:#f2f5ed;padding:18px 13px;min-width:0}.plan-chat-history{display:flex;flex-direction:column;align-items:stretch;gap:7px}.plan-chat-history h4{margin:16px 0 2px;color:#69796a;font-size:12px}.plan-chat-history button:not(.plan-primary),.chat-cite{background:transparent;border:0;padding:8px;text-align:left;color:#375744;font:inherit;cursor:pointer;border-radius:7px;overflow-wrap:anywhere}.plan-chat-history button.selected,.chat-cite{background:#e5eddf}.plan-chat-history small,.plan-chat-sources p,.chat-hint{color:#607264;font-size:13px}.plan-chat-history .manual{margin-top:auto}.plan-chat-main{padding:20px 24px;min-width:0}.plan-chat-main header{display:flex;align-items:center;gap:9px}.plan-chat-main header img{width:34px;height:34px;object-fit:contain}.plan-welcome{padding:32px 0 26px}.plan-welcome p,.plan-generated-card p{font-size:14px;line-height:1.7}.plan-chat-turns{max-height:240px;overflow:auto;margin:12px 0}.plan-chat-turns p{white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.55;padding:8px 12px;margin:6px 0}.plan-chat-turns small{display:block;color:#647568}.guardian-line{background:#edf2e8;border-radius:12px;margin-left:12%!important}.plan-generated-card{padding:15px 18px;background:#f3f7ee;border:1px solid #cfddca;border-radius:12px}.plan-generated-card small{color:#5a725a}.plan-generated-card h3{margin:6px 0}.plan-generated-card blockquote{margin:8px 0}.plan-generated-card ol{padding-left:22px}.plan-generated-card li{margin:5px 0}.plan-composer{border:1px solid #abc2ad;border-radius:12px;padding:12px;margin-top:13px}.plan-composer label,.plan-composer textarea{display:block;width:100%}.plan-composer textarea{font:inherit;resize:vertical;min-height:55px;border:0;outline-color:#578660;color:#294638}.plan-composer footer{display:flex;align-items:center;justify-content:space-between;gap:8px}.plan-composer footer label{width:auto;font-size:12px;color:#5d715f}.plan-composer input{border:0;color:inherit}.plan-chat-sources{background:#fafbf7;border-left:1px solid #e2e8dd}.chat-cite{display:block;margin-top:7px;width:100%;font-size:13px}.chat-error{color:#8b431d}.sr-only{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}@media(max-width:900px){.plan-chat{grid-template-columns:155px 1fr}.plan-chat-sources{grid-column:1/-1;border-top:1px solid #dce4d8}}@media(max-width:620px){.plan-chat{display:block}.plan-chat-main{padding:15px}.plan-chat-history{flex-direction:row;overflow-x:auto;align-items:center}.plan-chat-history h4,.plan-chat-history small{display:none}.plan-chat-history button{flex:none}.plan-chat-history .manual{margin:0}}
</style>
