<template>
  <section class="monitor-conversation" aria-label="孩子与机器人的聊天记录" v-loading="loading">
    <div class="conversation-heading"><div><h3>孩子与机器人的对话</h3><p>本次会话已保存 {{ total }} 条消息 · 每页 {{ limit }} 条</p></div><el-button v-if="permitted" size="small" type="text" :disabled="loading" @click="load(page, false)">刷新记录</el-button></div>
    <p class="conversation-notice">以下为已保存的文字记录；AI生成回复不能确认设备实际完整播出。</p>
    <details class="conversation-scope"><summary>记录范围说明</summary><p>仅展示当前孩子、当前会话且仍在保留范围内的记录，不是原始录音。唤醒、设备控制、被打断或保存失败的回复可能不在其中，缺失的历史内容不会补写。报告引用条数与本次聊天消息总数分别统计。</p></details>
    <div ref="messageList" class="conversation-messages" tabindex="0" aria-label="按时间排列的聊天消息">
      <div v-if="error" class="conversation-empty" role="status"><p>{{ error }}</p><el-button v-if="permitted" size="small" @click="load(retryPage, retryLocate)">重新加载</el-button></div>
      <p v-else-if="!items.length && !loading" class="conversation-empty">本次会话暂无可查看的已保存文字。</p>
      <article v-for="message in items" v-else :key="message.id" :data-message-id="message.id" class="conversation-message" :class="{ 'from-child': message.role === 'CHILD', 'is-cited': highlightIds.includes(message.id) }">
        <div v-if="message.role === 'CHILD'" class="message-avatar child-avatar" role="img" :aria-label="(childName || '孩子') + '的昵称头像'">{{ childInitial }}</div>
        <div v-else class="message-avatar robot-avatar" role="img" aria-label="机器人头像"><img src="@/assets/xiaozhi-logo.png" alt="" /></div>
        <div class="message-main">
          <div class="message-label"><strong>{{ message.role === 'CHILD' ? '💬 孩子 · 设备记录' : '🤖 机器人 · AI生成回复' }}</strong><time>{{ date(message.createdAt) }}</time><span v-if="highlightIds.includes(message.id)" class="message-citation">🔖 {{ planId ? '方案引用' : '报告引用' }}</span></div>
          <div class="message-bubble"><small v-if="message.correction">原记录</small><p class="message-text">{{ message.content }}</p><div v-if="message.correction" class="message-correction"><strong>监护人修订</strong><p class="message-text">{{ message.correction }}</p></div><p v-if="isTrue(message.excluded)" class="message-excluded">已排除 · 本条不参与报告分析</p></div>
          <div v-if="message.role==='CHILD' && !isTrue(message.excluded)" class="utterance-tools"><span v-if="selfReport(message)">{{ selfReport(message) }}</span><button v-if="canPlan" type="button" @click="$emit('plan',{eventId:message.id,date:dayOf(message.createdAt)})">引用这句话制定方案</button></div>
        </div>
      </article>
    </div>
    <div v-if="!error && total" class="conversation-pagination"><el-pagination aria-label="聊天记录翻页" background :current-page="page" :page-size="limit" :total="total" :pager-count="5" layout="total, prev, pager, next" :disabled="loading" @current-change="load($event, false)" /></div>
  </section>
</template>

<script>
import { monitorRequest } from '@/apis/module/monitor';

export default {
  name: 'MonitorConversation',
  props: { canPlan:Boolean,planId:String,childId: String, childName: String, sessionId: String, permitted: Boolean, permissionMessage: String, accessKey: String, calendarAnchor: String, calendarStage: String, highlightIds: { type: Array, default: () => [] } },
  data: () => ({ items: [], page: 1, limit: 20, total: 0, error: '', loading: false, epoch: 0, disposed: false, retryPage: 1, retryLocate: true }),
  computed: {
    childInitial() { return Array.from((this.childName || '孩子').trim())[0] || '孩'; },
    requestKey() { const actor = this.$store?.state?.userInfo; return JSON.stringify([this.planId,this.childId, this.sessionId, this.permitted, this.highlightIds, this.calendarAnchor, this.calendarStage, this.calendarAnchor ? this.accessKey : '', actor?.id || actor?.username || '']); }
  },
  watch: {
    requestKey: { immediate: true, handler() { this.epoch++; this.items = []; this.total = 0; this.page = 1; this.error = ''; this.loading = false; if (this.permitted && this.childId && this.sessionId) this.load(1, true); else this.error = this.permissionMessage || '当前账号无权查看本次对话原文。'; } },
    accessKey() { if (!this.calendarAnchor && this.permitted && this.childId && this.sessionId) this.load(this.page, false); }
  },
  beforeDestroy() { this.disposed = true; this.epoch++; this.items = []; },
  methods: {
    dayOf(value){return new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date(value));},
    selfReport(message){
      if(message.correction)return '';
      const text=String(message.content||'').trim();
      if(/[“”「」"？?]|如果|假如|要是|说[，,:：]|他说|她说/.test(text))return '';
      const clause=text.split(/[，,。！!]/u).filter(Boolean).pop()||'';
      const hit=clause.match(/^(?:我(?:现在|今天|当时|刚才|觉得|感觉)?(?:真的|很|好|有点|有些|特别)?)(开心|高兴|难过|紧张|害怕|生气)[呀啊啦。！!]*$/u);
      if(!hit)return '';return ({开心:'🙂',高兴:'🙂',难过:'😔',紧张:'😟',害怕:'😟',生气:'😠'})[hit[1]]+' 孩子自述「'+hit[1]+'」';
    },
    isTrue(value) { return value === true || value === 1 || value === '1'; },
    date(value) { return value ? new Date(value).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false }) : '—'; },
    async load(page = 1, locate = false) {
      if (this.disposed || !this.permitted || !this.childId || !this.sessionId) return;
      const epoch = ++this.epoch, key = this.requestKey, child = this.childId, session = this.sessionId;
      const current = () => !this.disposed && epoch === this.epoch && key === this.requestKey;
      this.retryPage = page; this.retryLocate = locate; this.loading = true; this.error = '';
      try {
        const anchor = locate ? this.highlightIds[0] : '';
        const path = this.planId ? `/children/${encodeURIComponent(child)}/plans/${encodeURIComponent(this.planId)}/messages?session=${encodeURIComponent(session)}&evidence=${encodeURIComponent(this.highlightIds[0])}&page=${page}&limit=${this.limit}&locate=${locate}` : this.calendarAnchor
          ? `/children/${encodeURIComponent(child)}/workspace/calendar/messages?session=${encodeURIComponent(session)}&evidence=${encodeURIComponent(this.calendarAnchor)}&ageStage=${encodeURIComponent(this.calendarStage || 'current')}&page=${page}&limit=${this.limit}&locate=${locate}`
          : `/children/${encodeURIComponent(child)}/sessions/${encodeURIComponent(session)}/messages?page=${page}&limit=${this.limit}${anchor ? '&anchor=' + encodeURIComponent(anchor) : ''}`;
        const data = await monitorRequest(path);
        if (!current()) return;
        const top = !locate && page === this.page ? this.$refs.messageList?.scrollTop || 0 : 0;
        this.items = data.list || []; this.total = Number(data.total); this.page = Number(data.page);
        this.$nextTick(() => {
          if (!current() || !this.$refs.messageList) return;
          const target = anchor && Array.from(this.$refs.messageList.querySelectorAll('[data-message-id]')).find(el => el.dataset.messageId === anchor);
          const list=this.$refs.messageList;
          if(target){
            const row=target.getBoundingClientRect(), box=list.getBoundingClientRect();
            list.scrollTop+=row.top-box.top-(list.clientHeight-row.height)/2;
          }else list.scrollTop=top;
        });
      } catch (error) { if (current()) { this.items = []; this.total = 0; this.error = error.message || '聊天记录加载失败，请重试。'; } }
      finally { if (current()) this.loading = false; }
    }
  }
};
</script>

<style scoped>
.monitor-conversation{display:flex;flex:1;flex-direction:column;min-height:0;text-align:left;color:#2b3d56;overflow:hidden}
.conversation-heading{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:18px 24px 10px}.conversation-heading h3{font-size:17px;margin:0 0 6px}.conversation-heading p{margin:0;color:#667890;font-size:13px}
.conversation-notice{margin:0 24px 8px;padding:10px 12px;border:1px solid #dce5f5;border-radius:6px;background:#f5f8ff;font-size:13px;line-height:1.7;color:#536a89}.conversation-scope{margin:0 24px 10px;font-size:12px;color:#667890;line-height:1.8}.conversation-scope summary{cursor:pointer}.conversation-scope p{margin:6px 0}
.conversation-messages{flex:1;min-height:0;overflow-y:auto;overscroll-behavior:contain;padding:8px 24px 22px;background:#f7f7f7}
.conversation-message{display:flex;align-items:flex-start;gap:10px;width:100%;margin:16px 0 22px;overflow-wrap:anywhere}.conversation-message.from-child{flex-direction:row-reverse}
.message-avatar{display:flex;align-items:center;justify-content:center;flex:0 0 36px;width:36px;height:36px;border-radius:5px;overflow:hidden;margin-top:21px;box-sizing:border-box}.child-avatar{background:#deeadc;border:1px solid #cfddcd;color:#395d3b;font-size:18px;font-weight:600}.robot-avatar{background:#fff;border:1px solid #e3e5e8}.robot-avatar img{width:100%;height:100%;object-fit:contain}
.message-main{display:flex;flex-direction:column;align-items:flex-start;min-width:0;max-width:72%}.from-child .message-main{align-items:flex-end}
.message-label{display:flex;align-items:center;gap:5px 10px;flex-wrap:wrap;font-size:11px;color:#78808a;margin-bottom:6px;line-height:1.4}.message-label strong{font-weight:400;color:#616a75}.message-label time{font-size:11px}.from-child .message-label{justify-content:flex-end}
.message-bubble{position:relative;display:inline-block;box-sizing:border-box;width:fit-content;max-width:100%;padding:9px 12px;border:1px solid transparent;border-radius:5px;background:#eaeaea;color:#252b32}
.message-bubble::before{content:'';position:absolute;top:12px;left:-5px;width:8px;height:8px;background:inherit;transform:rotate(45deg)}.from-child .message-bubble{background:#95ec69}.from-child .message-bubble::before{left:auto;right:-5px}
.message-text{font-size:14px;line-height:1.7;white-space:pre-wrap;overflow-wrap:anywhere;word-break:break-word;margin:0}.message-bubble>small{display:block;margin-bottom:5px;color:#59646d;font-size:12px}.message-correction{border-top:1px solid #c9c5ae;margin-top:10px;padding-top:8px;color:#655128}.message-correction strong{font-size:12px}.message-excluded{margin:9px 0 0;padding-top:7px;border-top:1px dashed #9db4a1;color:#53605a;font-size:12px}
.message-citation{padding:2px 7px;border:1px solid #d43b3b;border-radius:4px;background:#fff3f2;color:#9f2424;font-weight:600}
.is-cited .message-bubble{border-color:#d43b3b;background:#fff3f2;color:#9f2424}
.is-cited .message-bubble::before{border:solid #d43b3b;border-width:0 0 1px 1px}
.from-child.is-cited .message-bubble::before{border-width:1px 1px 0 0}
.is-cited .message-correction{color:inherit}
.conversation-pagination{padding:12px 24px;border-top:1px solid #e6ebf3;background:#fff}.conversation-pagination>>>.el-pagination{display:flex;flex-wrap:wrap;gap:4px;padding:0;white-space:normal}.conversation-empty{padding:36px 8px;text-align:center;color:#65758e;line-height:1.8;font-size:14px}.conversation-scope summary:focus-visible,.conversation-messages:focus-visible{outline:2px solid #8598ff;outline-offset:2px}
@media(max-width:600px){.conversation-heading{padding:14px 16px 10px;align-items:flex-start}.conversation-heading h3{font-size:16px}.conversation-heading p{font-size:12px}.conversation-notice{margin:0 16px 8px;font-size:12px}.conversation-scope{margin:0 16px 8px}.conversation-messages{padding:6px 16px 16px}.conversation-message{gap:9px}.message-avatar{flex-basis:32px;width:32px;height:32px;font-size:16px}.message-main{max-width:calc(90% - 32px)}.message-bubble{padding:8px 10px}.message-label{gap:3px 7px}.message-text{font-size:13px}.conversation-pagination{padding:10px 12px}.conversation-pagination>>>.el-pagination__total{display:none}}
.utterance-tools{display:flex;align-items:center;gap:10px;justify-content:flex-end;font-size:12px;margin-top:5px}.utterance-tools span{background:#eee9f4;color:#64547a;border-radius:6px;padding:2px 6px}.utterance-tools button{font:inherit;color:#416950;border:0;background:transparent;cursor:pointer}
</style>
