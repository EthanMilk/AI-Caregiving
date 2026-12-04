<template>
  <span>
    <el-button v-if="!hideTrigger" size="small" icon="el-icon-sunny" @click="open">宠物与家长设置</el-button>
    <el-drawer title="我的 ESP32 宠物" :visible.sync="visible" size="min(760px, 96vw)" :append-to-body="true" @closed="closed">
      <div class="pet-panel" v-loading="loading">
        <p class="pet-note">ESP32 就是孩子的宠物，保留 Otto 形象与台湾音色。名字与设备唤醒词分别设置。</p>
        <el-tabs v-model="tab" @tab-click="tabChanged">
          <el-tab-pane label="专属宠物" name="profile">
            <el-form label-position="top" :disabled="!writable || busy" @submit.native.prevent>
              <el-form-item label="宠物名字"><el-input v-model="form.petName" maxlength="16" show-word-limit /><p class="pet-note">各端统一使用最多16字、48字节的名字。</p></el-form-item>
              <el-form-item label="性格（最多三项）"><el-checkbox-group v-model="form.traits" :max="3"><el-checkbox v-for="(label,id) in workspace.traitOptions" :key="id" :label="id">{{ label }}</el-checkbox></el-checkbox-group></el-form-item>
              <el-form-item label="兴趣主题（最多四项）"><el-checkbox-group v-model="form.interests" :max="4"><el-checkbox v-for="(label,id) in workspace.interestOptions" :key="id" :label="id">{{ label }}</el-checkbox></el-checkbox-group></el-form-item>
              <el-form-item label="表达方式"><el-radio-group v-model="form.verbosity"><el-radio label="NATURAL">随话题自然展开</el-radio><el-radio label="BRIEF">偏简洁</el-radio><el-radio label="DETAILED">偏详细</el-radio></el-radio-group></el-form-item>
              <el-form-item><el-checkbox v-model="form.memoryEnabled">允许跨会话使用兴趣偏好和已确认的成长记忆</el-checkbox><p class="pet-note">在“记忆与回访”中核对具体事实。孩子主动提出的记忆需家长确认；不自动读取心理报告作为聊天记忆。</p></el-form-item>
              <el-form-item><el-checkbox v-model="form.childRenameAllowed">允许孩子通过语音给宠物改名</el-checkbox></el-form-item>
              <el-button v-if="writable" size="small" @click="forget">清除长期记忆</el-button>
            </el-form>
          </el-tab-pane>
          <el-tab-pane label="未成年人设置" name="controls">
            <el-form label-position="top" :disabled="!writable || busy" @submit.native.prevent>
              <el-form-item label="陪伴与游戏"><el-switch v-model="form.enabled" /><p class="pet-note">陪伴、学习和陪伴观察分别授权。关闭陪伴不关闭另行开启的学习；暂停观察后，已开启的普通陪伴仍可使用且不保存观察记录。</p></el-form-item>
              <el-form-item label="额外限制的主题"><el-checkbox-group v-model="form.blockedTopics"><el-checkbox v-for="(label,id) in workspace.topicOptions" :key="id" :label="id">{{ label }}</el-checkbox></el-checkbox-group><p class="pet-note">平台基础保护始终开启。正常的身体安全教育和现实求助不因主题设置被隐藏。</p></el-form-item>
              <el-form-item>
                <div class="quiet-hours-heading">
                  <span>安静时段</span>
                  <button type="button" class="quiet-hours-switch" role="switch" aria-label="安静时段"
                    :aria-checked="String(quietHoursEnabled)" :disabled="!writable || loading || busy"
                    @click="quietHoursEnabled = !quietHoursEnabled">
                    <span class="quiet-hours-indicator" aria-hidden="true"></span>
                    <span aria-hidden="true">{{ quietHoursEnabled ? '开启' : '关闭' }}</span>
                  </button>
                </div>
                <div class="quiet-hours-range">
                  <el-time-select v-model="form.quietStart" :picker-options="timeOptions"
                    :disabled="loading || !quietHoursEnabled" placeholder="开始时间" />
                  <span>至</span>
                  <el-time-select v-model="form.quietEnd" :picker-options="timeOptions"
                    :disabled="loading || !quietHoursEnabled" placeholder="结束时间" />
                </div>
                <p v-if="!quietHoursEnabled" class="pet-note">关闭并保存后，设备全天可响应。</p>
              </el-form-item>
              <el-form-item><el-checkbox v-model="form.cameraAllowed">允许孩子发起摄像头识别</el-checkbox></el-form-item>
              <el-form-item label="定时提醒">
                <div v-for="(label,kind) in reminderLabels" :key="kind" class="reminder-row">
                  <span>{{ label }}</span>
                  <el-time-picker v-model="form.reminders[kind]" format="HH:mm" value-format="HH:mm" placeholder="未设置" />
                  <span class="pet-note">{{ reminderStatus(kind) }}</span>
                </div>
                <p class="pet-note">按北京时间提醒，遵守安静时段。支持提醒轮询的固件可在待命时播报，超过 15 分钟不补播；旧固件仍需语音连接。清空时间即可关闭。</p>
                <p class="pet-note">播放回执表示设备播放队列完成，不能确认孩子已听到。</p>
              </el-form-item>
            </el-form>
          </el-tab-pane>
          <el-tab-pane label="食物篮" name="foods">
            <p class="pet-note">食物由学习活动获得，知识始终可以直接学习。这里是屏幕里的虚拟食物，请勿将真实食物或液体放进设备。</p>
            <div class="food-grid"><div class="food-card" v-for="food in workspace.foods || []" :key="food.id"><img :src="food.image" :alt="food.name" /><strong>{{ food.name }}</strong><span>{{ food.quantity }} 份</span><el-button v-if="writable" size="mini" :disabled="busy || !food.quantity || !mac" @click="feed(food)">投喂</el-button></div></div>
            <el-form v-if="writable" label-position="top"><el-form-item label="接收投喂的设备"><el-select v-model="mac"><el-option v-for="d in workspace.devices || []" :key="d.macAddress" :value="d.macAddress" :label="d.macAddress" /></el-select></el-form-item><el-form-item label="学习奖励偏好的食物"><el-select v-model="form.favoriteFood"><el-option v-for="f in workspace.foods || []" :key="f.id" :value="f.id" :label="f.name" /></el-select></el-form-item></el-form>
            <p class="pet-note">每日最多获得 10 份；同一知识活动不会重复领取。没有食物、答错或选择休息，都不影响正常陪伴。</p>
            <p class="pet-note">首次有效参与获得1份，知识核对通过可再获得1份，完成符合条件的复习获得1份。奖励按知识活动去重，核对未完成时不认定已经掌握。</p>
          </el-tab-pane>
          <el-tab-pane label="知识游戏" name="game">
            <p class="pet-note">没有食物也能开始。设备上可以说“围绕刚才来个知识游戏”，结合本次对话的知识继续探索。</p>
            <el-select v-model="gameLesson" placeholder="选择适龄知识" :disabled="busy || !writable"><el-option v-for="lesson in workspace.lessons || []" :key="lesson.id" :label="lesson.title" :value="lesson.id" /></el-select>
            <el-button type="primary" :disabled="!writable || busy" @click="startGame">开始小挑战</el-button>
            <div v-if="game.challengeId" class="history-card">
              <strong>{{ game.title }}</strong><p>{{ game.text }}</p><p class="pet-note">来源：{{ game.source }}</p>
              <el-input v-model="gameAnswer" maxlength="1000" placeholder="说说你的想法" :disabled="busy || !writable" />
              <el-button :disabled="busy || !writable || !gameAnswer.trim()" @click="gameTurn(gameAnswer)">提交回答</el-button>
              <el-button :disabled="busy || !writable" @click="gameTurn('给个提示')">给个提示</el-button>
              <el-button :disabled="busy || !writable" @click="gameTurn('讲解这题')">一起看讲解</el-button>
              <el-button :disabled="busy || !writable" @click="gameTurn('退出游戏')">先休息</el-button>
            </div>
            <p v-if="gameFeedback" role="status" class="game-feedback">{{ gameFeedback }}</p>
          </el-tab-pane>
          <el-tab-pane label="成长记录" name="history">
            <el-radio-group v-model="historyKind" size="small" @change="changeKind"><el-radio-button label="rewards">学习奖励</el-radio-button><el-radio-button label="feeds">投喂记录</el-radio-button><el-radio-button label="challenges">知识互动</el-radio-button></el-radio-group>
            <div v-for="row in history.items || []" :key="row.id" class="history-card">
              <div class="pet-record-meta">{{ date(row.createdAt) }} · {{ foodName(row.foodId) || row.lessonId || '' }}</div>
              <template v-if="historyKind === 'rewards'"><p>{{ row.knowledgeLabel || '学习活动' }} · {{ rewardLabel(row.sourceKind) }} · 获得 {{ row.quantity }} 份</p></template>
              <template v-else-if="historyKind === 'feeds'"><p>{{ feedLabel(row.status) }}</p><p v-if="row.status === 'UNKNOWN'" class="pet-note">结果待核对，系统不会盲目重复播放或恢复数量。</p><template v-if="writable && ['UNKNOWN','RESERVED'].includes(row.status)"><el-button type="text" @click="resolve(row,'COMPLETED')">已核对：播放完成</el-button><el-button type="text" @click="resolve(row,'NOT_STARTED')">已核对：没有播放</el-button></template></template>
              <template v-else><p>{{ row.aiStatus === 'NOT_AN_ANSWER' ? '指令纠正' : '作答' }}：{{ row.content || '等待作答' }}</p><p v-if="row.asrContent && row.asrContent !== row.content" class="pet-note">原始转写：{{ row.asrContent }}</p><p>核对状态：{{ aiLabel(row.aiStatus) }}<span v-if="row.aiStatus === 'DONE'"> · AI 建议 {{ row.score }} 分</span></p><p>{{ row.feedback }}</p><p v-if="row.humanScore != null">监护成员复核 {{ row.humanScore }} 分：{{ row.humanFeedback }}</p><el-button v-if="writable && row.aiStatus === 'REVIEW_REQUIRED'" type="text" @click="review(row)">核对本题结果</el-button><el-button v-if="writable && row.content" type="text" @click="correct(row)">纠正识别并重新核对</el-button></template>
            </div>
            <el-empty v-if="!history.total" description="还没有这类记录" />
            <el-pagination v-if="history.total" layout="prev, pager, next, total" :total="history.total" :page-size="10" :current-page.sync="page" @current-change="loadHistory" />
          </el-tab-pane>
          <el-tab-pane label="记忆与回访" name="growth"><PetGrowthPanel v-if="visible && tab==='growth'" :child-id="childId" :writable="writable" /></el-tab-pane>
          <el-tab-pane label="权限与操作记录" name="access"><FamilyAccessPanel v-if="visible && tab==='access'" :child-id="childId" @changed="refreshActivity" /></el-tab-pane>
        </el-tabs>
        <div v-if="writable && tab!=='access'" class="pet-footer"><el-checkbox v-model="consent">已向孩子说明个性化、学习奖励和模型处理范围</el-checkbox><el-button type="primary" :loading="busy" @click="save">保存设置</el-button></div>
        <template v-if="tab!=='access'"><p class="pet-note">食物素材：Suzana Assets / ghostpixxells。AI 评分用于学习反馈，可由监护人核对；不评价人格或心理。</p><el-button v-if="writable" type="text" @click="erase">清除宠物活动数据</el-button></template>
      </div>
    </el-drawer>
  </span>
</template>
<script>
import { petRequest as request } from '@/apis/module/pet';
import FamilyAccessPanel from './FamilyAccessPanel.vue';
import PetGrowthPanel from './PetGrowthPanel.vue';
export default {
  components:{FamilyAccessPanel,PetGrowthPanel},
  name: 'PetPanel', props: { childId: { type:String, required:true }, hideTrigger:Boolean },
  data:()=>({ visible:false,loading:false,busy:false,epoch:0,timer:null,workspace:{},form:{traits:[],interests:[],blockedTopics:[],reminders:{}},quietHoursEnabled:false,game:{},gameLesson:'',gameAnswer:'',gameFeedback:'',gameEvent:'',reminderLabels:{BIRTHDAY:'生日当天',STUDY:'每日学习',REST:'每日休息'},consent:false,tab:'profile',mac:'',historyKind:'rewards',history:{items:[],total:0},page:1,timeOptions:{start:'00:00',step:'00:30',end:'23:30'} }),
  computed:{ writable(){return ['OWNER','GUARDIAN'].includes(this.workspace.role);} },
  watch:{childId(){this.closed();this.visible=false;this.workspace={};this.game={};this.gameEvent='';this.gameFeedback='';this.gameAnswer='';this.gameLesson='';this.history={items:[],total:0};},gameLesson(){this.gameEvent='';}},
  beforeDestroy(){this.closed();},
  methods:{
    async review(row){const child=this.childId,epoch=this.epoch;try{const {value:score}=await this.$prompt('请核对题目与孩子实际回答，填写0—100的分数。','核对本题结果',{inputPattern:/^(?:100|[0-9]{1,2})$/,inputErrorMessage:'填写0—100整数'});if(epoch!==this.epoch||child!==this.childId)return;const {value:feedback}=await this.$prompt('请说明核对依据，原模型结果会保留。','核对依据',{inputValidator:v=>!!v?.trim()&&v.length<=600});if(epoch!==this.epoch||child!==this.childId)return;await request(`/children/${child}/challenges/${row.id}/review`,'POST',{score:Number(score),feedback,expectedContent:row.content,confirmed:true});if(epoch===this.epoch)await this.loadHistory();}catch(e){if(e?.message&&epoch===this.epoch)this.$message.error(e.message);}},
    async startGame(){if(this.busy||!this.writable)return;const child=this.childId,epoch=this.epoch;this.busy=true;this.gameEvent ||= window.crypto?.randomUUID?.() || Date.now().toString(36);try{const value=await request(`/children/${encodeURIComponent(child)}/games`,'POST',{eventId:this.gameEvent,...(this.gameLesson?{lessonId:this.gameLesson}:{})});if(epoch===this.epoch&&child===this.childId){this.game=value;this.gameFeedback='';this.gameAnswer='';this.gameEvent='';}}catch(e){if(epoch===this.epoch)this.$message.error(e.message);}finally{this.busy=false;}},
    async gameTurn(content){if(this.busy||!this.writable||!this.game.challengeId)return;const child=this.childId,epoch=this.epoch,game=this.game.challengeId;this.busy=true;try{const value=await request(`/children/${encodeURIComponent(child)}/games/${encodeURIComponent(game)}/turn`,'POST',{content});if(epoch===this.epoch&&child===this.childId&&game===this.game.challengeId){this.gameFeedback=value.reply;await this.refreshActivity(true);if(content==='退出游戏')this.game={};}}catch(e){if(epoch===this.epoch)this.$message.error(e.message);}finally{this.busy=false;}},
    tabChanged(){if(this.tab==='history')this.loadHistory();},
    date(v){return v?new Date(v).toLocaleString('zh-CN'):'';},
    foodName(id){return this.workspace.foods?.find(x=>x.id===id)?.name || '';},
    reminderStatus(kind){const row=this.workspace.reminderDeliveries?.find(x=>x.kind===kind);return row?({OFFERED:'等待设备领取',SENT:'已下发，播放未确认',PLAYED:'设备已回报播放完成',INTERRUPTED:'本次播放未完成',CANCELLED:'原提醒时间已取消'}[row.state]||'待核对'):'';},
    feedLabel(v){return {RESERVED:'等待设备接收',STARTED:'设备正在进食',COMPLETED:'设备已完成动画',NOT_STARTED:'未开始，食物已保留',INTERRUPTED:'已停止投喂',UNKNOWN:'结果待确认'}[v]||v;},
    aiLabel(v){return {WAITING:'等待作答',PENDING:'等待核对',RUNNING:'正在核对',DONE:'已核对',REVIEW_REQUIRED:'与参考答案不一致，待监护成员复核',NOT_AN_ANSWER:'已纠正为指令，不评分',PAUSED:'已暂停',FAILED:'核对未完成，可纠正后重试'}[v]||v;},
    rewardLabel(v){return {LEARNING:'完成学习任务',UNDERSTANDING:'知识核对',REVIEW:'完成复习',GAME_PARTICIPATION:'参与知识互动',GAME_UNDERSTANDING:'互动知识核对'}[v]||v;},
    closed(){this.epoch++;clearInterval(this.timer);this.timer=null;},
    async open(){this.visible=true;await this.load();clearInterval(this.timer);if(this.visible)this.timer=setInterval(()=>this.refreshActivity(),5000);},
    async refreshActivity(force=false){if((this.busy&&!force)||this.loading||!this.visible)return;const epoch=this.epoch,child=this.childId;try{const value=await request(`/children/${child}`);if(epoch!==this.epoch||child!==this.childId)return;this.workspace={...this.workspace,foods:value.foods,devices:value.devices,usage:value.usage,role:value.role,reminderDeliveries:value.reminderDeliveries};if(this.tab==='history')await this.loadHistory();}catch{/* User-triggered operations report failures; polling preserves the current form. */}},
    async load() {
      const epoch=++this.epoch, child=this.childId;
      this.loading=true;
      try {
        const value=await request(`/children/${encodeURIComponent(child)}`);
        if(epoch!==this.epoch || child!==this.childId) return;
        this.workspace=value;
        this.form={...value.profile,traits:[...value.profile.traits],interests:[...value.profile.interests],blockedTopics:[...value.profile.blockedTopics],reminders:{...value.reminders}};
        const { quietStart, quietEnd }=this.form;
        this.quietHoursEnabled=Boolean(quietStart && quietEnd && quietStart!==quietEnd);
        for(const k of ['enabled','cameraAllowed','memoryEnabled','childRenameAllowed']) this.form[k]=[true,1,'1'].includes(this.form[k]);
        this.mac=value.devices?.[0]?.macAddress || '';
        this.consent=false;
        await this.loadHistory();
      } catch(e) {
        if(epoch===this.epoch) this.$message.error(e.message);
      } finally {
        if(epoch===this.epoch) this.loading=false;
      }
    },
    async save() {
      if(this.busy || this.loading || !this.writable) return;
      const profile={...this.form,consentConfirmed:this.consent};
      if(!this.quietHoursEnabled) {
        // The profile API treats equal times as disabled.
        profile.quietStart='00:00';
        profile.quietEnd='00:00';
      } else if(!profile.quietStart || !profile.quietEnd || profile.quietStart===profile.quietEnd) {
        this.$message.warning('请选择不同的开始时间和结束时间');
        return;
      }
      const child=this.childId, epoch=this.epoch;
      this.busy=true;
      try {
        await request(`/children/${encodeURIComponent(child)}/profile`,'PUT',profile);
        if(epoch===this.epoch) {
          this.$message.success('设置已保存，设备会在核对后应用');
          await this.load();
        }
      } catch(e) {
        if(epoch===this.epoch) this.$message.error(e.message);
      } finally {
        this.busy=false;
      }
    },
    async forget(){const child=this.childId,epoch=this.epoch;try{await this.$confirm('清除已保存的兴趣偏好和成长记忆，并关闭跨会话记忆？','清除长期记忆');if(epoch!==this.epoch||child!==this.childId)return;await request(`/children/${child}/memory`,'DELETE');if(epoch===this.epoch)await this.load();}catch(e){if(e?.message)this.$message.error(e.message);}},
    async erase(){const child=this.childId,epoch=this.epoch;try{await this.$confirm('清除该孩子的食物、投喂与互动记录？家长限制和宠物设置保留。设备请先停止投喂。','清除活动数据');if(epoch!==this.epoch||child!==this.childId)return;await request(`/children/${child}/data`,'DELETE');if(epoch===this.epoch)await this.load();}catch(e){if(e?.message)this.$message.error(e.message);}},
    async resolve(row,status){const child=this.childId,epoch=this.epoch;try{await this.$confirm(status==='NOT_STARTED'?'确认设备没有播放本次投喂？核对后恢复一份食物，并记录本次操作。':'确认设备已播放完成？核对后关闭待确认状态，并记录本次操作。','人工核对');if(epoch!==this.epoch||child!==this.childId)return;await request(`/children/${child}/feeds/${row.id}/resolve`,'POST',{status,confirmed:true});if(epoch===this.epoch){await this.refreshActivity();await this.loadHistory();}}catch(e){if(e?.message)this.$message.error(e.message);}},
    async feed(food){if(this.busy)return;const child=this.childId,epoch=this.epoch;this.busy=true;try{const eventId=window.crypto?.randomUUID?.()||Date.now().toString(36)+Math.random().toString(36).slice(2);await request(`/children/${child}/feeds`,'POST',{foodId:food.id,eventId,mac:this.mac});if(epoch===this.epoch){this.$message.success('已提交，等待已连接的设备回执；请刷新查看结果');await this.refreshActivity(true);}}catch(e){if(epoch===this.epoch)this.$message.error(e.message);}finally{this.busy=false;}},
    async loadHistory(){if(!this.visible||!this.childId)return;const child=this.childId,epoch=this.epoch,kind=this.historyKind,page=this.page;try{const value=await request(`/children/${child}/history?kind=${kind}&page=${page}`);if(child===this.childId&&epoch===this.epoch&&kind===this.historyKind&&page===this.page)this.history=value;}catch(e){if(epoch===this.epoch)this.$message.error(e.message);}},
    changeKind(){this.page=1;this.loadHistory();},
    async correct(row){const child=this.childId,epoch=this.epoch;try{const {value}=await this.$prompt('请填写孩子实际说的话，提交后重新核对。','纠正识别',{inputValue:row.content,inputValidator:v=>!!v?.trim()&&v.length<=1000});if(epoch!==this.epoch||child!==this.childId)return;await request(`/children/${child}/challenges/${row.id}`,'PUT',{content:value});if(epoch===this.epoch&&child===this.childId)await this.loadHistory();}catch(e){if(e?.message)this.$message.error(e.message);}}
  }
};
</script>
<style scoped>
.pet-panel{padding:0 24px 24px;color:#213b64}.pet-note{color:#7889a7;line-height:1.7;font-size:12px}.pet-panel .el-form-item{margin-bottom:20px}.pet-panel .el-checkbox{margin-right:18px;line-height:30px}.food-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(110px,1fr));gap:12px;margin:18px 0}.food-card{border:1px solid #e0e7f4;background:#f7f9ff;border-radius:12px;padding:14px;display:flex;align-items:center;gap:8px;flex-direction:column}.food-card img{width:64px;height:64px;object-fit:contain;image-rendering:pixelated}.food-card span,.pet-record-meta{font-size:12px;color:#7889a7}.history-card{border:1px solid #e0e7f4;border-radius:12px;padding:16px;margin:14px 0;line-height:1.7}.pet-footer{border-top:1px solid #e0e7f4;padding-top:16px;display:flex;gap:14px;justify-content:space-between;align-items:center;flex-wrap:wrap}
</style>
<style scoped>
.quiet-hours-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding-bottom: 10px;
  line-height: 22px;
  color: #606266;
}
.quiet-hours-switch {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 2px 0;
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  cursor: pointer;
}
.quiet-hours-switch:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}
.quiet-hours-indicator {
  position: relative;
  width: 40px;
  height: 20px;
  border-radius: 10px;
  background: #c0c4cc;
}
.quiet-hours-indicator::after {
  position: absolute;
  top: 2px;
  left: 2px;
  width: 16px;
  height: 16px;
  border-radius: 50%;
  background: #fff;
  content: '';
}
.quiet-hours-switch[aria-checked='true'] .quiet-hours-indicator { background: #409eff; }
.quiet-hours-switch[aria-checked='true'] .quiet-hours-indicator::after { transform: translateX(20px); }
.quiet-hours-range {
  display: grid;
  grid-template-columns: minmax(0, 198px) auto minmax(0, 198px);
  align-items: center;
  justify-content: start;
  gap: 8px;
}
.quiet-hours-range > .el-date-editor { width: 100%; }
.reminder-row { display:flex; align-items:center; gap:12px; margin-bottom:8px; flex-wrap:wrap; }
.reminder-row > span { min-width:5em; }
</style>
