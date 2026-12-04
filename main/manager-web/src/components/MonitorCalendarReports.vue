<template>
  <section class="monitor-calendar" aria-label="按日期汇总的对话报告" :aria-busy="loading">
    <header class="cal-heading">
      <h2>{{ monthly ? '每月总结报告' : '每日总结报告' }}</h2>
      <div class="cal-controls">
        <div class="cal-switch" aria-label="报告周期"><button v-for="v in modes" :key="v.key" :aria-label="v.label" :aria-pressed="mode===v.key?'true':'false'" @click="changeMode(v.key)"><i :class="v.icon" aria-hidden="true"/> {{ v.label }}</button></div>
        <div class="cal-date-nav"><button :disabled="!canShift(-1)" aria-label="上一期" @click="move(-1)">‹</button>
          <label class="cal-date-control"><span>{{ dateLabel }}</span><i class="el-icon-arrow-down"/><input :aria-label="monthly?'选择月份':'选择日期'" :type="monthly?'month':'date'" :value="monthly?date.slice(0,7):date" :max="monthly?today.slice(0,7):today" :min="monthly?retained.slice(0,7):retained" @change="pick($event.target.value)"></label>
          <button :disabled="!canShift(1)" aria-label="下一期" @click="move(1)">›</button></div>
      </div>
    </header>
    <p v-if="error" class="cal-notice" role="alert">{{ error }} <button @click="load">重新加载</button></p>
    <p v-else-if="!data" class="cal-notice" role="status">正在读取这段时间的报告…</p>
    <p v-else-if="!data.enabled" class="cal-notice">陪伴观察尚未开启。开启并取得授权后，这里会自动整理新的对话。</p>
    <template v-else>
      <p v-if="Number(data.pending)" class="cal-notice" role="status">有 {{ data.pending }} 个会话正在整理，完成后会自动更新。</p>
      <div class="cal-summary">
        <article class="cal-overview">
          <small><i :class="monthly?'el-icon-date':'el-icon-sunny'"/> {{ monthly?'本月观察':'今日观察' }}</small>
          <h3 v-if="monthly"><b>{{ data.coveredDays }}</b><em> / {{ daysInMonth }}</em> 天有对话</h3>
          <h3 v-else>{{ summary }}</h3>
          <div class="cal-meta">{{ data.total }} 段对话 <span>·</span> <button v-if="counts.UNKNOWN && mayRead" @click="openRows(unknown,'线索不足的对话')">{{ counts.UNKNOWN }} 段线索不足</button><span v-else>{{ counts.UNKNOWN }} 段线索不足</span></div>
          <p v-if="monthly">{{ summary }}</p>
        </article>
        <button v-for="m in marks" :key="m.key" class="cal-stat" :class="m.key.toLowerCase()" :disabled="!rows.length" :aria-label="m.label+'，'+counts[m.key]+'段'" :aria-pressed="grade===m.key?'true':'false'" @click="toggleGrade(m.key)">
          <strong><i class="cal-mark" :class="m.key.toLowerCase()"/>{{ m.label }}</strong>
          <span class="cal-number"><b>{{ rows.length ? counts[m.key] : '—' }}</b> <small v-if="rows.length">段</small></span>
          <small>{{ !rows.length?'等待对话记录':!counts[m.key]?'当前记录暂无此类线索':monthly?'分布在 '+gradeDays[m.key]+' 个有对话的日子':m.hint }}</small>
          <span v-if="m.key!=='UNKNOWN'" aria-hidden="true" class="cal-face" :class="m.key.toLowerCase()"/>
        </button>
      </div>
      <slot />
      <div class="cal-records" v-if="rows.length && mayRead">
        <aside><h3>{{ monthly?'本月':'当天' }}的对话</h3><button v-for="r in recordPage" :key="r.eventId" type="button" :aria-pressed="String(detailRow && detailRow.eventId===r.eventId)" @click="recordId=r.eventId"><small>{{ r.day }} · {{ r.time }}</small><strong>{{ r.scene }}</strong><span>{{ gradeLabel(r.grade) }}</span></button><el-pagination v-if="rows.length>8" small layout="prev, pager, next" :page-size="8" :current-page="recordIndex" :total="rows.length" @current-change="recordIndex=$event;recordId=''" /></aside>
        <article v-if="detailRow"><header><h3>{{ detailRow.topic }} · {{ detailRow.scene }}</h3><button v-if="detailRow.reportId" class="cal-link" @click="$emit('report',detailRow.reportId)">查看单次报告 ›</button></header><MonitorConversation v-if="!activeRow" :child-id="childId" :child-name="child.nickname" :session-id="detailRow.sessionId" :permitted="mayRead" :access-key="access+'|'+detailRow.sourceRevision" :highlight-ids="[detailRow.eventId]" :calendar-anchor="detailRow.eventId" :calendar-stage="ageStage" :can-plan="writable && !child.historical" @plan="$emit('plan',$event)" /></article>
      </div>
      <div class="cal-grid">
        <article class="cal-panel"><header><div class="cal-panel-title"><i class="cal-icon el-icon-data-line"/><div><h3>{{ monthly?'本月':'今天' }}的对话趋势</h3><small>按{{ monthly?(grain==='week'?'自然周':'日期'):'时段' }}统计有表达依据的对话段数</small></div></div>
          <div v-if="monthly" class="cal-switch cal-small"><button v-for="g in grains" :key="g.key" :aria-pressed="grain===g.key?'true':'false'" @click="changeGrain(g.key)">{{ g.label }}</button></div><small v-else>单位 · 段</small></header>
          <div class="cal-legend"><button v-for="m in marks" :key="m.key" :class="{dim:grade && grade!==m.key}" :aria-pressed="grade===m.key?'true':'false'" @click="toggleGrade(m.key)"><i class="cal-mark" :class="m.key.toLowerCase()"/>{{ m.label }}</button></div>
          <MonitorCalendarTrend v-if="rows.length" :slots="slots" :grade="grade" :selected="slotKey" @select="selectSlot"/>
          <p v-else class="cal-empty">这段时间还没有可绘制的对话。</p>
          <footer><i class="el-icon-mouse"/> {{ selectedSlot?'已选 '+selectedSlot.label:mayRead?'点选时段，查看对应的原话和前后文。':'点选时段，查看对应的话题。' }} <button v-if="slotKey" @click="resetFilters">清除筛选</button></footer>
        </article>
        <article class="cal-panel"><header><div class="cal-panel-title"><i class="cal-icon el-icon-share"/><div><h3>对话主题树</h3><small>展开话题，找到当时的表达</small></div></div><button v-if="grade||slotKey" class="cal-link" @click="resetFilters">全部对话</button></header>
          <div v-if="tree.length" class="cal-tree"><div class="cal-tree-inner" :style="{minWidth:tree.length*93+'px'}">
            <button class="cal-root" @click="resetFilters"><i class="el-icon-connection"/> {{ selectedSlot?selectedSlot.label:monthly?'本月对话':'今日对话' }} · {{ filtered.length }} 段</button>
            <div class="cal-branches"><div v-for="t in tree" :key="t.label" class="cal-branch"><button class="cal-topic" :class="{open:expandedTopic===t.label}" :aria-expanded="expandedTopic===t.label?'true':'false'" @click="expanded=expandedTopic===t.label?'':t.label">{{ t.label }} <b>{{ t.count }}</b></button>
              <div v-if="expandedTopic===t.label" class="cal-leaves"><button v-for="scene in t.scenes" :key="scene.label" :disabled="!mayRead" @click="openRows(scene.rows,scene.label)">{{ scene.label }} {{ scene.rows.length }} <span v-if="mayRead">›</span></button></div>
            </div></div></div></div><p v-else class="cal-empty">当前筛选范围没有对话。</p>
          <footer><i class="el-icon-share"/> {{ mayRead?'每段对话归入一个主要话题，点选情境可查看原话。':'当前账号可查看观察摘要，原文按家庭分享设置展示。' }}</footer>
        </article>
      </div>
      <div class="cal-grid cal-bottom">
        <article v-if="monthly" class="cal-panel cal-month"><header><h3><i class="el-icon-date"/> 本月对话日历</h3><small>有对话　·　浅灰为暂无记录</small></header>
          <div class="cal-days"><button v-for="d in daysInMonth" :key="d" :class="{recorded:coverage[dayKey(d)]}" :disabled="dayKey(d)>today||dayKey(d)<retained" :aria-label="d+'日，'+(coverage[dayKey(d)]||0)+'段对话，打开日报'" @click="openDay(dayKey(d))">{{ d }}</button></div><small>选择日期可打开对应的每日总结报告。</small>
        </article>
        <article v-else class="cal-panel cal-excerpt"><h3><i class="el-icon-chat-line-square"/> 一句值得回看的话</h3>
          <template v-if="data.highlight"><small>{{ data.highlight.time }} · {{ data.highlight.topic }} › {{ data.highlight.scene }}</small>
            <p v-if="mayRead && data.excerpt">“{{ data.excerpt }}” <small v-if="data.corrected">含监护人修订</small></p><p v-else>{{ mayRead?'可展开查看聊天情境。':'当前账号可查看摘要。' }}</p>
            <button v-if="mayRead" class="cal-link" @click="openRows([data.highlight],'对话前后文')">查看前后文 →</button></template><p v-else>有对话后，可以在这里回看孩子当时说的话。</p>
        </article>
        <article class="cal-panel cal-tip" :class="{priority:monthly && counts.RED}"><h3><i :class="monthly && counts.RED?'el-icon-flag':'el-icon-chat-dot-round'"/> {{ monthly && counts.RED?'本月优先回看':'可以这样聊' }}</h3>
          <template v-if="monthly && counts.RED"><p>有 {{ counts.RED }} 段表达需要优先核实，先了解孩子当时说了什么。</p><button v-if="mayRead" class="cal-link" @click="openRows(rows.filter(r=>r.grade==='RED'),'优先回看的对话')">查看对应对话 →</button><span class="cal-face red"/></template>
          <template v-else><p>{{ question }}</p><button v-if="writable" class="cal-link" @click="$emit('feedback',data.highlight && data.highlight.reportId || null)">✎ 补充家长观察</button><img src="@/assets/learning/reading-robot.png" alt=""/></template>
        </article>
      </div>
      <p class="cal-foot"><i class="el-icon-lock"/> 仅整理已授权的对话表达，供家长结合实际情境理解。</p>
    </template>
    <el-dialog :visible="Boolean(activeRow)" :title="dialogTitle+(activeRow?' · '+gradeLabel(activeRow.grade):'')" append-to-body width="min(760px, 96vw)" :custom-class="'cal-dialog cal-original-'+(activeRow?activeRow.grade.toLowerCase():'unknown')" @close="closeEvidence">
      <template v-if="activeRow && mayRead"><label v-if="choices.length>1" class="cal-choice">选择对话 <select v-model="activeId"><option v-for="r in choices" :key="r.eventId" :value="r.eventId">{{ r.day }} {{ r.time }} · {{ r.scene }} · {{ gradeLabel(r.grade) }}</option></select></label>
        <MonitorConversation :child-id="childId" :child-name="child.nickname" :session-id="activeRow.sessionId" :permitted="mayRead" :access-key="access+'|'+activeRow.sourceRevision" :highlight-ids="[activeRow.eventId]" :calendar-anchor="activeRow.eventId" :calendar-stage="ageStage" :can-plan="writable && !child.historical" @plan="$emit('plan',$event)"/>
        <button v-if="monthly" class="cal-link cal-jump" @click="openDay(activeRow.day)">打开这一天的日报 →</button>
      </template>
    </el-dialog>
  </section>
</template>
<script>
import { monitorRequest } from '@/apis/module/monitor';
import { marks, todayInBeijing, monthLength, shiftDate, trendSlots, topicTree, pad } from '@/utils/monitorCalendar.mjs';
import MonitorCalendarTrend from './MonitorCalendarTrend.vue';
import MonitorConversation from './MonitorConversation.vue';
export default {
  name:'MonitorCalendarReports',components:{MonitorCalendarTrend,MonitorConversation},
  props:{initialPeriod:Object,childId:{type:String,required:true},child:{type:Object,required:true},ageStage:{type:String,default:'current'},revision:Number},
  data:()=>({marks,modes:[{key:'day',label:'日报',icon:'el-icon-sunny'},{key:'month',label:'月报',icon:'el-icon-date'}],
    grains:[{key:'week',label:'按周'},{key:'day',label:'按日'}],mode:'day',date:todayInBeijing(),grain:'week',recordId:'',recordIndex:1,grade:'',slotKey:'',expanded:null,
    data:null,error:'',loading:false,epoch:0,disposed:false,choiceIds:[],activeId:'',dialogTitle:'',lastToday:todayInBeijing()}),
  computed:{
    recordPage(){const end=this.rows.length-(this.recordIndex-1)*8;return this.rows.slice(Math.max(0,end-8),Math.max(0,end)).reverse();},detailRow(){return this.recordPage.find(r=>r.eventId===this.recordId)||this.recordPage[0];},
    monthly(){return this.mode==='month';},today(){return this.data?.today||todayInBeijing();},retained(){return this.data?.retainedFrom||'';},
    writable(){return ['OWNER','GUARDIAN'].includes(this.child.role);},
    access(){const actor=this.$store?.state?.userInfo;return JSON.stringify([this.childId,this.ageStage,this.child.role,this.child.state,this.child.shareEvidence,this.child.policyVersion,this.child.safetyContactId,actor?.id||actor?.username]);},
    queryKey(){return JSON.stringify([this.access,this.mode,this.monthly?this.date.slice(0,7):this.date]);},
    mayRead(){return !!this.data?.canRead && this.writable && [true,1,'1'].includes(this.child.shareEvidence);},
    rows(){return this.data?.segments||[];},counts(){return this.data?.counts||{};},unknown(){return this.rows.filter(r=>r.grade==='UNKNOWN');},
    summary(){return Number(this.data?.pending)&&!this.rows.length?'正在整理已记录的对话。':this.data?.summary;},
    gradeDays(){return Object.fromEntries(marks.map(m=>[m.key,new Set(this.rows.filter(r=>r.grade===m.key).map(r=>r.day)).size]));},
    daysInMonth(){return monthLength(this.date);},coverage(){const map={};this.rows.forEach(r=>{map[r.day]=(map[r.day]||0)+1;});return map;},
    dateLabel(){const d=new Date(this.date+'T12:00:00Z');return this.monthly?this.date.slice(0,4)+'年'+(d.getUTCMonth()+1)+'月':(d.getUTCMonth()+1)+'月'+d.getUTCDate()+'日 · 星期'+'日一二三四五六'[d.getUTCDay()];},
    slots(){return trendSlots(this.rows,this.date,this.mode,this.grain);},selectedSlot(){return this.slots.find(s=>s.key===this.slotKey);},
    filtered(){return (this.selectedSlot?this.selectedSlot.rows:this.rows).filter(r=>!this.grade||r.grade===this.grade);},
    tree(){return topicTree(this.filtered);},expandedTopic(){if(this.expanded!==null)return this.expanded;return this.tree.find(t=>t.label==='校园生活')?.label||this.tree[0]?.label;},
    choices(){const ids=new Set(this.choiceIds);return this.mayRead?this.rows.filter(r=>ids.has(r.eventId)):[];},
    activeRow(){return this.choices.find(r=>r.eventId===this.activeId);},
    question(){return {RED:'“你现在想让哪位信任的大人陪在身边？”',ORANGE:'“你想让我先听你说，还是一起想个办法？”',GREEN:'“刚才提到的事，你最喜欢哪个部分？”'}[this.data?.highlight?.grade]||'可以先听听孩子愿意分享什么。';}
  },
  created(){if(this.initialPeriod){this.mode=this.initialPeriod.mode;this.date=this.initialPeriod.date;}},
  watch:{
    queryKey:{immediate:true,handler(){this.epoch++;this.data=null;this.recordId='';this.recordIndex=1;this.closeEvidence();this.resetFilters();this.load();}},
    activeId(id){if(!id)return;const index=this.rows.findIndex(row=>row.eventId===id);if(index>=0){this.recordIndex=Math.floor((this.rows.length-1-index)/8)+1;this.recordId=id;}},
    revision(){this.load();}
  },
  beforeDestroy(){this.disposed=true;this.epoch++;},
  methods:{
    gradeLabel(key){return marks.find(m=>m.key===key)?.label||'线索不足';},
    async load(){
      if(this.disposed||!this.childId)return;
      const epoch=++this.epoch,key=this.queryKey;
      this.loading=true;this.error='';
      try{
        const value=this.monthly?this.date.slice(0,7):this.date;
        const result=await monitorRequest('/children/'+encodeURIComponent(this.childId)+'/workspace/calendar?ageStage='+encodeURIComponent(this.ageStage)+'&period='+this.mode+'&date='+encodeURIComponent(value));
        if(!this.disposed&&epoch===this.epoch&&key===this.queryKey){
          const follow=this.date===this.lastToday && result.today && result.today!==this.lastToday;
          this.lastToday=result.today||this.lastToday;
          if(follow)this.date=this.lastToday;
          this.data=result;this.recordIndex=Math.min(this.recordIndex,Math.max(1,Math.ceil(this.rows.length/8)));this.$emit('period',{mode:this.mode,date:this.date});if(this.activeId&&!this.activeRow)this.closeEvidence();
        }
      }catch(e){if(!this.disposed&&epoch===this.epoch){this.data=null;this.closeEvidence();this.error=e.message||'报告读取失败，请重试。';}}
      finally{if(!this.disposed&&epoch===this.epoch)this.loading=false;}
    },
    resetFilters(){this.grade='';this.slotKey='';this.expanded=null;},toggleGrade(key){this.grade=this.grade===key?'':key;this.slotKey='';this.expanded=null;},
    changeMode(mode){this.mode=mode;},changeGrain(g){this.grain=g;this.slotKey='';this.expanded=null;},
    dayKey(d){return this.date.slice(0,7)+'-'+pad(d);},
    pick(v){if(!v)return;const d=this.monthly?v+'-'+pad(Math.min(Number(this.date.slice(8)),monthLength(v))):v;this.date=d>this.today?this.today:this.retained&&d<this.retained?this.retained:d;},
    canShift(step){const v=shiftDate(this.date,step,this.mode),clip=d=>this.monthly?d.slice(0,7):d;return clip(v)<=clip(this.today)&&(!this.retained||clip(v)>=clip(this.retained));},
    move(step){if(this.canShift(step)){const d=shiftDate(this.date,step,this.mode);this.pick(this.monthly?d.slice(0,7):d);}},
    openDay(date){this.closeEvidence();this.mode='day';this.date=date;},
    selectSlot(slot){this.slotKey=slot.key;this.expanded=null;this.openRows(slot.rows.filter(r=>!this.grade||r.grade===this.grade),slot.label+'的对话');},
    openRows(rows,title){if(!this.mayRead||!rows.length)return;this.dialogTitle=title;this.choiceIds=rows.map(r=>r.eventId);this.activeId=rows[0].eventId;},
    closeEvidence(){this.choiceIds=[];this.activeId='';}
  }
};
</script>
<style scoped>.cal-summary{grid-template-columns:1.35fr repeat(4,minmax(0,1fr))}.cal-stat.unknown{background:#eef0e9;border:1px solid #d1d7ca}.cal-mark.unknown{background:#889486}@media(max-width:760px){.cal-summary{grid-template-columns:repeat(2,minmax(0,1fr))}}.cal-records{display:grid;grid-template-columns:minmax(145px,24%) minmax(0,1fr);border:1px solid #dce2cd;border-radius:15px;background:#fffefa;overflow:hidden;margin:16px 0}.cal-records aside{padding:15px;background:#f4f6ee}.cal-records aside>button{display:block;text-align:left;width:100%;border:1px solid transparent;border-radius:8px;padding:8px;background:transparent;margin:4px 0;color:#385340;cursor:pointer}.cal-records aside>button[aria-pressed=true]{background:#e5eedd;border-color:#c7d6be}.cal-records aside small,.cal-records aside strong{display:block}.cal-records aside span{font-size:12px}.cal-records article{padding:14px;min-width:0}.cal-records article header{display:flex;justify-content:space-between;align-items:center;gap:9px;margin-bottom:8px}.cal-records h3{margin:0;font-size:16px}.cal-records article >>> .conversation-messages{max-height:370px}@media(max-width:680px){.cal-records{display:block}.cal-records aside{max-height:210px;overflow:auto}}</style>
<style src="@/assets/monitor-calendar.css"></style>
