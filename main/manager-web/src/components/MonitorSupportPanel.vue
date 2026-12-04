<template>
  <section class="support-panel" :class="{'plan-content':mode==='plans','plan-history':mode==='reviews'}" :aria-label="mode === 'reviews' ? '阶段回顾' : '具体陪伴方案'">
    <p v-if="error && mode==='reviews'" class="error" role="alert">{{ error }} <el-button size="mini" @click="load">重试加载</el-button></p>
    <template v-if="mode === 'plans'">
      <MonitorPlanChat v-if="writable" ref="chat" :child-id="childId" :child="child" :scope="accessKey" :plans="loadedPlans" :seed="chatSeed" @saved="load();$emit('changed')" @manual="newDraft" @edit="edit" @publish="publish" />
      <section class="plan-library" aria-labelledby="plan-library-title">
        <header class="plan-library-header">
          <h3 id="plan-library-title" ref="planLibraryTitle" tabindex="-1">我的方案</h3>
          <div class="plan-library-filters">
            <button v-if="planId" type="button" class="plan-text-button" @click="$emit('all')">查看全部方案</button>
            <label class="plan-filter"><select v-model="filterState" aria-label="方案状态筛选" @change="filterPlans">
              <option v-for="option in planFilters" :key="option.value" :value="option.value">{{ option.label }}</option>
            </select><i class="el-icon-arrow-down" aria-hidden="true" /></label>
          </div>
        </header>
        <p v-if="notice" class="plan-notice" role="status">{{ notice }}</p>
        <p v-if="error" class="error" role="alert">{{ error }} <button type="button" class="plan-text-button" @click="load">重试加载</button></p>
        <p v-else-if="loadedPlans===null" class="plan-empty" role="status">正在读取方案…</p>
        <p v-else-if="!visiblePlans.length" class="plan-empty">{{ planId ? '这份方案暂不可查看。' : filterState ? '这个筛选范围内没有方案。' : '还没有保存的方案。' }}</p>
        <template v-else>
          <div class="plan-saved-grid"><article v-for="p in visiblePlans" :key="p.id" class="plan-saved-card">
            <div class="plan-card-header">
              <h4>{{ planTitle(p) }}</h4><span class="plan-state" :class="p.status.toLowerCase()">{{ planState(p) }}</span>
            </div>
            <template v-if="!p.restricted && p.spec">
              <p class="plan-card-meta">{{ p.days }} 天 · {{ p.style==='GENTLE'?'温和倾听':'鼓励尝试' }}</p>
              <button v-if="p.generated && writable" class="plan-text-button" @click="$refs.chat.open(p.id)">打开方案对话</button><p v-if="p.version && p.status==='PUBLISHED'" class="plan-card-meta">{{ p.deviceReceived ? '设备已接收此版本' : '已发布 · 等待设备接收' }} · 版本 {{ p.version }}</p><p v-if="p.ownerPractice" class="plan-card-meta">主人演练 · {{ {INVITED:'已发出邀请',ACTIVE:'进行中',DECLINED:'已选择停止',COMPLETED:'本轮结束',PAUSED:'已暂停'}[p.ownerPractice.state] }} · 已回应 {{ p.ownerPractice.stepIndex }} 步</p><p v-if="p.spec.invitation" class="plan-invitation">“{{ p.spec.invitation }}”</p>
              <p v-if="p.progress && p.progress.state" class="plan-card-meta">{{ progressStates[p.progress.state] }} · 已记录 {{ Math.min(Number(p.progress.stepIndex || 0),(p.spec.steps || []).length) }} / {{ (p.spec.steps || []).length }} 步回应</p>
              <details class="plan-details">
                <summary>查看步骤与家长配合</summary>
                <ol><li v-for="(step,i) in p.spec.steps" :key="i">{{ step }}</li></ol>
                <p><strong>随时可以停下</strong> {{ p.spec.stopRule }}</p>
                <p><strong>家长可以这样配合</strong> {{ p.spec.parentSupport }}</p>
                <p class="plan-card-meta">邀请间隔 {{ p.spec.frequencyDays }} 天 · 回顾 {{ p.reviewDay || '未安排' }}<span v-if="p.expiresAt"> · 到期 {{ date(p.expiresAt) }}</span></p>
              </details>
              <div class="plan-card-actions">
                <button v-if="writable" type="button" class="plan-secondary" :disabled="busy" @click="edit(p)">{{ p.status==='DRAFT'?'编辑草稿':'复制并调整' }}</button>
                <button v-if="writable && p.id!==child.activePlanId" type="button" class="plan-primary" :disabled="busy || child.state!=='ACTIVE'" @click="publish(p)">{{ p.status==='DRAFT'?'发布方案':'重新发布' }}</button>
                <button v-if="writable && p.id===child.activePlanId && p.status==='PUBLISHED'" type="button" class="plan-secondary" :disabled="busy" @click="pause">暂停方案</button>
                <button v-if="p.publishedAt" type="button" class="plan-text-button" @click="$emit('review',p)">阶段回顾</button>
                <button type="button" class="plan-text-button" @click="openActivity(p)">执行记录</button>
              </div>
            </template>
          </article></div>
          <el-pagination v-if="total>limit" class="plan-pagination" aria-label="陪伴方案翻页"
            :current-page="page" :page-size="limit" :total="total" :pager-count="5" layout="total, prev, pager, next" @current-change="load" />
        </template>
      </section>
    </template>
    <template v-if="mode === 'reviews'">
      <div class="heading"><h3>{{ planId ? '这个方案的阶段回顾' : '阶段回顾' }}</h3><el-button size="small" :disabled="busy" @click="load">刷新</el-button></div>
      <p class="muted">到回顾日期后自动进入分析队列，也可在具体方案中提前生成。调整建议需要家长修改并发布后生效。</p>
      <article v-for="r in reviews" :key="r.id" class="record">
        <div class="heading"><strong>{{ date(r.createdAt) }}</strong><span>{{ reviewStates[r.state] || r.state }}</span></div>
        <p v-if="r.body && r.body.restricted">本次详情仅指定安全联系人可查看。</p>
        <template v-else-if="r.state === 'DONE' && r.body">
          <p v-if="r.body.comparison">发布前 {{ r.body.comparison.beforeChildMessages }} 条孩子表达，发布后 {{ r.body.comparison.afterChildMessages }} 条。{{ r.body.comparison.canCompare ? '可核对表达差异，不能证明由计划造成变化。' : '缺少前后材料，暂不能比较。' }}</p>
          <p v-if="r.body.coverage" class="muted">本回顾分析 {{ r.body.coverage.analyzedMessages }} / {{ r.body.coverage.availableMessages }} 条已授权消息{{ r.body.coverage.partial ? '，仅覆盖部分资料。' : '。' }}</p>
          <article v-for="(o,i) in r.body.observations" :key="i" class="observation"><strong>{{ o.title }} · 待核实</strong><p v-if="o.hasGuardianCorrection" class="muted">包含监护人修订内容，请核对来源。</p><p>{{ o.text }}</p><p>{{ o.interpretation }}</p><p class="muted">{{ o.uncertainty }}</p><p class="muted">依据 {{ (o.evidenceIds || []).length }} 条孩子表达</p><el-button v-for="(link,j) in evidenceLinks(r,o)" :key="link.sessionId" size="mini" :disabled="!canReadOriginal" @click="reviewEvidence=link">核对第 {{ j + 1 }} 段对话</el-button></article>
          <div v-for="(a,i) in r.body.parentActions" :key="'action'+i"><h4>{{ a.title }}</h4><p>{{ a.sampleWords }}</p><ul><li v-for="(s,j) in a.steps" :key="j">{{ s }}</li></ul></div>
          <details><summary>核对来源与限制</summary><p v-if="r.body.period">方案发布于 {{ date(r.body.period.planPublishedAt) }} · 资料截至 {{ date(r.body.period.until) }}</p><p v-for="(l,i) in r.body.limitations" :key="i">{{ l }}</p><h4>家长观察（家长提供）</h4><p v-for="f in r.body.guardianFeedback" :key="f.id">{{ date(f.createdAt) }}：{{ f.content }}</p><h4>回访自述与家长补充</h4><p v-for="f in r.body.followups" :key="f.id">{{ f.question }} · 孩子自述：{{ f.childResponse || '暂无' }} · 家长补充：{{ f.parentObservation || '暂无' }}</p></details>
          <el-button v-if="writable" size="small" :disabled="busy" @click="adjustReview(r)">根据回顾调整草稿</el-button>
        </template>
        <p v-else-if="r.state === 'STALE'" class="muted">依据或授权已变化，旧内容已隐藏，请重新生成。</p>
        <p v-else-if="r.state === 'ERROR'" class="muted">{{ r.errorCode === 'NO_CHILD_EVIDENCE' ? '暂无可分析的孩子表达。' : '本次分析未完成，可重试。' }}</p>
        <el-button v-if="writable && ['ERROR','STALE'].includes(r.state)" size="mini" :disabled="busy" @click="queueReview({id:r.planId})">重新生成</el-button>
      </article>
      <div v-if="!reviews.length && !error" class="support-empty"><i class="el-icon-date" /><h3>给陪伴留一点时间</h3><p>发布方案并积累一些交流后，再一起回顾。没有足够前后资料时，会明确说明。</p><el-button v-if="writable && planId" :disabled="busy" @click="queueReview({id:planId})">生成阶段回顾</el-button></div><el-button v-else-if="writable && planId" :disabled="busy" @click="queueReview({id:planId})">生成新的回顾</el-button>
    </template>
    <el-pagination v-if="mode==='reviews' && total>limit" class="support-pagination" background :current-page="page" :page-size="limit" :total="total" :pager-count="5" layout="total, prev, pager, next" @current-change="load" />
    <el-dialog :visible.sync="activityVisible" custom-class="monitor-form-dialog" title="陪伴执行记录" append-to-body width="min(700px, 94vw)">
      <p class="muted">自述尝试、主动跳过与播放回执分别记录。</p><p v-if="activityError" class="error" role="alert">{{ activityError }}</p>
      <ul class="activity-timeline"><li v-for="a in activityRows" :key="a.id"><strong>{{ activities[a.kind] || a.kind }}</strong><span>第 {{ Number(a.stepIndex)+1 }} 步 · {{ date(a.createdAt) }}</span><small v-if="a.deliveryState">{{ delivery[a.deliveryState] || a.deliveryState }}</small></li></ul><p v-if="!activityRows.length && !activityError" class="muted">暂时没有执行记录。</p>
      <el-pagination v-if="activityTotal>10" :current-page="activityPage" :page-size="10" :total="activityTotal" layout="total, prev, pager, next" @current-change="loadActivity" />
    </el-dialog>
    <el-dialog custom-class="monitor-form-dialog plan-editor-dialog" :visible.sync="editor" :title="draft && draft.planId ? '编辑陪伴草稿' : '制定陪伴方案'" append-to-body width="min(680px, 94vw)" :close-on-click-modal="false" :close-on-press-escape="!busy" :show-close="!busy">
      <p class="plan-dialog-note">可以按孩子的意愿调整。保存后，在「我的方案」中确认发布。</p>
      <el-form v-if="draft" label-position="top" :disabled="busy" @submit.native.prevent="save">
        <el-form-item label="支持方向"><el-select v-model="draft.goal" aria-label="支持方向"><el-option v-for="(preset,goal) in directions" :key="goal" :label="preset.title" :value="goal" /></el-select><el-button type="text" :disabled="busy" @click="applyPreset">应用这个方向的预设内容</el-button></el-form-item>
        <el-form-item label="方案名称"><el-input v-model="draft.spec.title" aria-label="方案名称" maxlength="60" /></el-form-item>
        <el-form-item label="邀请话术"><el-input v-model="draft.spec.invitation" aria-label="邀请话术" maxlength="240" /></el-form-item>
        <el-form-item label="具体步骤（每步一行，最多4步）"><el-input v-model="stepsText" label="具体步骤" type="textarea" :rows="4" maxlength="963" /></el-form-item>
        <el-form-item label="停止条件"><el-input v-model="draft.spec.stopRule" label="停止条件" maxlength="240" /></el-form-item>
        <el-form-item label="家长配合事项"><el-input v-model="draft.spec.parentSupport" label="家长配合事项" type="textarea" :rows="2" maxlength="240" /></el-form-item>
        <el-form-item label="陪伴风格"><el-radio-group v-model="draft.style"><el-radio label="GENTLE">温和倾听</el-radio><el-radio label="ENCOURAGING">鼓励尝试</el-radio></el-radio-group></el-form-item>
        <div class="form-row"><el-form-item label="计划期限（天）"><el-input-number v-model="draft.days" :min="1" :max="14" /></el-form-item><el-form-item label="邀请间隔（天）"><el-input-number v-model="draft.spec.frequencyDays" :min="1" :max="7" /></el-form-item></div>
        <el-form-item label="回顾日期"><el-date-picker v-model="draft.reviewDay" type="date" value-format="yyyy-MM-dd" /></el-form-item>
      </el-form>
      <p v-if="editorError" class="error" role="alert">{{ editorError }}</p>
      <span slot="footer" class="plan-dialog-actions"><button type="button" class="plan-secondary" :disabled="busy" @click="editor=false">取消</button><button type="button" class="plan-primary" :disabled="busy" @click="save">{{ busy ? '正在保存…' : '保存草稿' }}</button></span>
    </el-dialog>
    <el-dialog :visible="!!reviewEvidence" title="阶段回顾的对话依据" append-to-body width="min(960px, 96vw)" @close="reviewEvidence=null"><MonitorConversation v-if="reviewEvidence" :child-id="childId" :child-name="child.nickname" :session-id="reviewEvidence.sessionId" :highlight-ids="reviewEvidence.ids" :permitted="canReadOriginal" :access-key="String(child.policyVersion)" /></el-dialog>
    <el-dialog custom-class="plan-editor-dialog" :visible="!!publishTarget" title="确认发布方案" append-to-body width="min(520px, 94vw)" :close-on-click-modal="false" :close-on-press-escape="!busy" :show-close="!busy" @close="cancelPublication">
      <div v-if="publishTarget">
        <h3 class="plan-publish-name">{{ publishTarget.title }}</h3>
        <p v-if="publishTarget.invitation" class="plan-publish-quote">“{{ publishTarget.invitation }}”</p>
        <p class="plan-dialog-note">设备同步后，会在合适的对话中邀请。有效期 {{ publishTarget.days }} 天。孩子可以选择是否尝试。</p>
        <p v-if="child.activePlanId && child.activePlanId!==publishTarget.id" class="plan-dialog-note">确认后，当前陪伴方案将归档。</p>
        <p v-if="publishError" class="error" role="alert">{{ publishError }}</p>
      </div>
      <span slot="footer" class="plan-dialog-actions"><button type="button" class="plan-secondary" :disabled="busy" @click="cancelPublication">返回</button><button type="button" class="plan-primary" :disabled="busy || !publishTarget" @click="confirmPublication">{{ busy ? '正在发布…' : '确认发布' }}</button></span>
    </el-dialog>
  </section>
</template>

<script>
import { monitorRequest as request } from '@/apis/module/monitor';

const directions = {
  EXPRESSION: {
    title: '表达感受和需要', description: '试着说一句「我觉得……」。',
    invitation: '你愿意跟我说说，刚才是什么感觉吗？',
    step: '可以用「我觉得……，我希望……」说一句，也可以用自己的说法。',
  },
  FRIENDSHIP: {
    title: '同伴沟通与求助', description: '练习怎么加入，或开口求助。',
    invitation: '你愿意一起试试，怎么向同伴开口吗？',
    step: '选择一个你愿意聊的同伴情境，试着说出想表达的一句话。',
  },
  RESILIENCE: {
    title: '面对挫折', description: '一起找一个能试的小步骤。',
    invitation: '刚才哪一步有点难？你愿意一起找个小办法试试吗？',
    step: '说出一件卡住的小事，自己选一个可以尝试的小步骤。',
  },
  ROUTINE: {
    title: '商量生活习惯', description: '和孩子商量一个日常安排。',
    invitation: '你想先商量哪件日常小事？我们可以一起决定怎么做。',
    step: '选择一件日常小事，商量什么时候做比较合适。',
  },
};

export default {
  name:'MonitorSupportPanel',
  components:{MonitorPlanChat:()=>import('./MonitorPlanChat.vue'),MonitorConversation:()=>import('@/components/MonitorConversation.vue')},
  props:{ chatSeed:{type:Object,default:()=>({})},startDraft:Number,planId:String,sourceReviewId:String,childId:{type:String,required:true}, child:{type:Object,required:true}, ageStage:{type:String,default:'current'}, mode:{type:String,default:'plans'}, sourceReportId:String },
  data:()=>({disposed:false,page:1,total:0,limit:6,loadedPlans:null,filterState:'',activityVisible:false,activityPlan:null,activityRows:[],activityPage:1,activityTotal:0,activityError:'',activityEpoch:0,planFilters:[{value:'',label:'全部方案'},{value:'current',label:'当前方案'},{value:'DRAFT',label:'草稿'},{value:'PAUSED',label:'已暂停'},{value:'ARCHIVED',label:'已归档'}],busy:false,error:'',editorError:'',editor:false,draft:null,stepsText:'',reviews:[],epoch:0,timer:null,reviewEvidence:null,
    directions,selectedGoal:'EXPRESSION',publishTarget:null,publishError:'',notice:'',
    states:{DRAFT:'草稿',PUBLISHED:'已发布',PAUSED:'已暂停',ARCHIVED:'已归档'}, progressStates:{READY:'等待邀请',INVITED:'已安排邀请，等待意愿',ACTIVE:'练习进行中',DECLINED:'孩子已拒绝',PAUSED:'已暂停',COMPLETED:'本轮练习流程结束'},
    activities:{INVITATION_GENERATED:'已安排邀请',CHILD_ACCEPTED:'孩子表达愿意',CHILD_DECLINED:'孩子表达停止',CHILD_REPORTED_STEP:'孩子自述尝试了步骤',CHILD_CHANGED_TOPIC:'转回自然聊天，练习暂放',CHILD_SKIPPED_STEP:'孩子选择跳过步骤'},
    delivery:{GENERATED:'已生成',TRANSPORT_COMPLETED:'音频传输结束',DEVICE_READY:'设备回到收听，非听取证明',INTERRUPTED:'已打断'},
    reviewStates:{PENDING:'排队中',RUNNING:'分析中',DONE:'已生成',ERROR:'分析未完成',STALE:'依据已变化'} }),
  computed:{
    accessKey(){
      const actor=this.$store?.state?.userInfo;
      return JSON.stringify([this.childId,this.ageStage,actor?.id ?? actor?.username,this.child.role,this.child.historical,
        this.child.policyVersion,this.child.shareEvidence,this.child.state,this.child.safetyContactId]);
    },
    writable(){return ['OWNER','GUARDIAN'].includes(this.child.role)&&!this.child.historical;},
    canReadOriginal(){return this.child.role!=='VIEWER'&&[true,1,'1'].includes(this.child.shareEvidence);},
    visiblePlans(){return this.loadedPlans || [];},
  },
  watch:{
    startDraft:{immediate:true,handler(value){if(value){this.$nextTick(()=>this.$refs.chat?.reset(this.chatSeed));this.$emit('draft-opened');}}},
    sourceReportId:{immediate:true,handler(value){if(value)this.fromReport(value);}},
    mode(){this.filterState='';this.resetPage();},
    planId(){this.resetPage();},
    sourceReviewId(){this.resetPage();},
    accessKey(){
      this.epoch++;this.activityEpoch++;
      this.editor=false;this.draft=null;this.publishTarget=null;this.publishError='';
      this.reviewEvidence=null;this.activityVisible=false;this.loadedPlans=null;this.reviews=[];this.total=0;
      this.resetPage();
    },
  },
  mounted(){this.load();this.timer=setInterval(()=>{if(!document.hidden&&!this.editor&&!this.publishTarget&&!this.busy)this.load();},8000);},
  beforeDestroy(){this.disposed=true;this.epoch++;this.activityEpoch++;clearInterval(this.timer);},
  methods:{
    evidenceLinks(r,o){const groups={};for(const source of r.body.sources||[]){if((o.evidenceIds||[]).includes(source.id))(groups[source.sessionId] ||= []).push(source.id);}return Object.entries(groups).map(([sessionId,ids])=>({sessionId,ids}));},
    creation(){const bytes=new Uint8Array(16);crypto.getRandomValues(bytes);return {creationId:Array.from(bytes,b=>b.toString(16).padStart(2,'0')).join(''),basePolicyVersion:this.child.policyVersion};},
    date(value){return value?new Date(value).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}):'';},
    planState(p){if(p.status==='PUBLISHED'&&p.expiresAt&&new Date(p.expiresAt)<new Date())return '已到期';return p.id===this.child.activePlanId&&p.status==='PUBLISHED'?'当前陪伴':this.states[p.status]||p.status;},
    planTitle(p){return p.restricted ? '指定联系人可查看的方案' : p.spec?.title || directions[p.goal]?.title || '陪伴方案';},
    resetPage(){this.page=1;this.load();},
    filterPlans(){
      this.notice='';
      if(this.planId) this.$emit('all');
      else this.resetPage();
    },
    async load(page=this.page){
      if(typeof page!=='number')page=this.page;const epoch=++this.epoch,key=this.accessKey;
      let path='/children/'+encodeURIComponent(this.childId)+'/workspace/'+this.mode+'?ageStage='+encodeURIComponent(this.ageStage)+'&page='+page+'&limit='+this.limit;
      if(this.filterState)path+='&state='+encodeURIComponent(this.filterState);
      if(this.mode==='reviews'&&this.planId)path+='&planId='+encodeURIComponent(this.planId);
      if(this.mode==='reviews'&&this.sourceReviewId)path+='&anchor='+encodeURIComponent(this.sourceReviewId);
      if(this.mode==='plans'&&this.planId)path+='&anchor='+encodeURIComponent(this.planId);
      try{const data=await request(path);if(epoch!==this.epoch||key!==this.accessKey)return;
        const rows=Array.isArray(data)?data:(data.list||[]);
        if(this.mode==='plans')this.loadedPlans=rows;
        if(this.mode==='reviews')this.reviews=rows;
        this.total=Number(data.total||rows.length);this.page=Number(data.page||page);this.error='';
      }catch(e){if(epoch===this.epoch&&key===this.accessKey){this.error=e.message;this.loadedPlans=[];this.reviews=[];}}
    },
    async openActivity(p){this.activityPlan=p;this.activityVisible=true;this.activityPage=1;this.activityRows=[];await this.loadActivity(1);},
    async loadActivity(page=1){const epoch=++this.activityEpoch,key=this.accessKey;this.activityError='';try{const data=await request('/children/'+encodeURIComponent(this.childId)+'/workspace/activity?ageStage='+encodeURIComponent(this.ageStage)+'&planId='+encodeURIComponent(this.activityPlan.id)+'&page='+page+'&limit=10');if(epoch!==this.activityEpoch||key!==this.accessKey)return;this.activityRows=data.list;this.activityTotal=Number(data.total);this.activityPage=Number(data.page);}catch(e){if(epoch===this.activityEpoch){this.activityRows=[];this.activityError=e.message;}}},
    pause(){this.action(()=>request('/children/'+this.childId+'/plans/pause','POST'));},
    async action(fn){if(this.busy)return false;const key=this.accessKey;this.busy=true;this.error='';try{await fn();if(this.disposed||key!==this.accessKey)return false;this.$emit('changed');await this.load();return true;}catch(e){if(!this.disposed&&key===this.accessKey)this.error=e.message;return false;}finally{this.busy=false;}},
    presetSpec(goal){
      const preset=directions[goal];
      return {
        title:preset.title,invitation:preset.invitation,steps:[preset.step],
        stopRule:'不愿意、不舒服或想换话题时随时停止。',
        parentSupport:'先倾听孩子的实际表达，尊重拒绝。',frequencyDays:1,
      };
    },
    newDraft(){
      if(!this.writable||this.busy||this.editor||this.publishTarget)return;
      const goal=this.selectedGoal;
      this.editorError='';
      this.draft={...this.creation(),goal,style:'GENTLE',days:7,spec:this.presetSpec(goal)};
      this.stepsText=this.draft.spec.steps.join('\n');
      this.editor=true;
    },
    async fromReport(id){if(!this.writable)return;const key=this.accessKey;await this.action(async()=>{const draft=await request(`/children/${this.childId}/reports/${encodeURIComponent(id)}/plan-draft`);if(this.disposed||key!==this.accessKey)return;this.draft={...draft,...this.creation()};this.stepsText=draft.spec.steps.join('\n');this.editorError='';this.editor=true;this.$emit('draft-opened');});},
    applyPreset(){
      if(!this.writable||!this.draft||!directions[this.draft.goal])return;
      this.draft.spec=this.presetSpec(this.draft.goal);
      this.stepsText=this.draft.spec.steps.join('\n');
    },
    edit(p){if(!this.writable||p.restricted)return;this.editorError='';this.draft=JSON.parse(JSON.stringify({goal:p.goal,style:p.style,days:p.days,spec:p.spec,...(p.status==='DRAFT'?{planId:p.id,revision:p.revision,reviewDay:p.reviewDay,basePolicyVersion:this.child.policyVersion}: {...this.creation(),basedOnPlanId:p.id})}));this.stepsText=this.draft.spec.steps.join('\n');this.editor=true;},
    adjust(id){const p=(this.child.plans||[]).find(p=>p.id===id&&!p.restricted);if(p)this.edit(p);else this.error='该计划当前不可查看，请切回对应年龄段。';},
    async adjustReview(r){if(!this.writable)return;const key=this.accessKey;await this.action(async()=>{const draft=await request(`/children/${this.childId}/reviews/${r.id}/plan-draft`);if(this.disposed||key!==this.accessKey)return;this.draft={...draft,...this.creation()};this.stepsText=draft.spec.steps.join('\n');this.editorError='';this.editor=true;this.$emit('draft-opened');});},
    async showSavedPlan(id, notice){
      const originalPlan=this.planId;
      this.notice=notice;
      this.filterState='';
      this.$emit('changed');
      if(id)this.$emit('show-plan',id);
      await this.$nextTick();
      if(this.disposed)return;
      if(this.planId===originalPlan)await this.load(1);
      this.$refs.planLibraryTitle?.focus();
    },
    async save(){
      if(this.busy||!this.writable||!this.draft)return;
      const key=this.accessKey;
      this.busy=true;
      this.editorError='';
      try{
        const spec={...this.draft.spec,steps:this.stepsText.split(/\r?\n/).map(s=>s.trim()).filter(Boolean)};
        const saved=await request(`/children/${this.childId}/plans`,'POST',{...this.draft,spec});
        if(this.disposed||key!==this.accessKey)return;
        this.editor=false;
        await this.showSavedPlan(saved?.id,'草稿已保存。');
      }catch(e){
        if(!this.disposed&&key===this.accessKey)this.editorError=e.message;
      }finally{this.busy=false;}
    },
    publish(p){
      if(this.busy||!this.writable||this.child.state!=='ACTIVE'||!p.id||p.restricted||p.revision==null)return;
      this.publishError='';
      this.publishTarget={id:p.id,revision:p.revision,title:this.planTitle(p),invitation:p.spec?.invitation,days:p.days};
    },
    cancelPublication(){
      if(!this.busy){this.publishTarget=null;this.publishError='';}
    },
    async confirmPublication(){
      const plan=this.publishTarget;
      if(!plan||this.busy||!this.writable||this.child.state!=='ACTIVE')return;
      const key=this.accessKey;
      this.busy=true;
      this.publishError='';
      try{
        await request(`/children/${this.childId}/plans/${encodeURIComponent(plan.id)}/publish`,'POST',{expectedRevision:plan.revision});
        if(this.disposed||key!==this.accessKey)return;
        this.publishTarget=null;
        await this.showSavedPlan(plan.id,'方案已发布，设备接收后会在合适的对话中邀请。');
      }catch(e){
        if(!this.disposed&&key===this.accessKey)this.publishError=e.message;
      }finally{this.busy=false;}
    },
    queueReview(p){this.action(()=>request(`/children/${this.childId}/plans/${p.id}/review`,'POST'));},
  }
};
</script>
<style scoped>
.support-panel{margin-top:20px;min-width:0}.heading,.actions,.form-row{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}.heading h3{margin:0}.muted{color:#667085;font-size:13px;line-height:1.7}.record{padding:20px 0;border-bottom:1px solid #e6eaf0;overflow-wrap:anywhere}.record p,.record li{font-size:14px;line-height:1.8}.record li+li{margin-top:6px}.record details{margin-top:14px}.record summary{cursor:pointer;color:#47637d}.actions{justify-content:flex-start;margin-top:14px}.error{color:#b42318;line-height:1.7}.urgent{border-left:3px solid #d92d20;padding-left:14px}.observation{background:#f7f9fc;padding:14px;margin:14px 0;border-radius:8px}.form-row>.el-form-item{flex:1;min-width:180px}@media(max-width:600px){.record{padding:16px 0}.heading{align-items:flex-start}.actions{gap:10px}.actions .el-button{margin-left:0}}
</style>
