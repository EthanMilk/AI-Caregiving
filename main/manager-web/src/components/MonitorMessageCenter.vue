<template>
  <section class="message-center" aria-label="消息中心">
    <header class="message-hero">
      <div>
        <h2>消息中心</h2>
        <p v-if="inbox.data">有 <strong>{{ unread }}</strong> 条未读消息</p>
        <p v-else-if="!permitted">消息仅向有权限的监护成员开放。</p>
      </div>
      <img src="@/assets/monitor-inbox-robot.webp" alt="" />
    </header>

    <div class="message-toolbar">
      <div class="message-tabs" aria-label="消息中心视图">
        <button type="button" :aria-pressed="String(!reminders)" @click="$emit('view', 'inbox')">全部动态</button>
        <button type="button" :aria-pressed="String(reminders)" @click="$emit('view', 'reminders')">
          待核实事项 <span v-if="pendingTotal" class="message-count">{{ pendingTotal }}</span>
        </button>
      </div>
      <div class="message-filters">
        <template v-if="!reminders">
          <label class="message-select">
            <select v-model="type" aria-label="消息类型" @change="inboxPage=1">
              <option value="">全部类型</option>
              <option v-for="(item, key) in messageTypes" :key="key" :value="key">{{ item.label }}</option>
            </select>
            <i class="el-icon-arrow-down" aria-hidden="true" />
          </label>
          <label class="message-select">
            <select v-model="state" aria-label="消息状态" @change="inboxPage=1">
              <option value="">全部状态</option>
              <option v-for="(label, key) in messageStates" :key="key" :value="key">{{ label }}</option>
            </select>
            <i class="el-icon-arrow-down" aria-hidden="true" />
          </label>
        </template>
        <button type="button" role="switch" class="message-scope" :aria-checked="String(allStages)" :title="allStages ? '显示各年龄段的记录' : '仅显示上方所选年龄段的记录'" @click="toggleScope">
          <span class="message-track" aria-hidden="true" /> 全部年龄段
        </button>
      </div>
    </div>
    <p v-if="actionError" class="message-error" role="alert">{{ actionError }}</p>
    <div class="message-columns">
      <section v-if="!reminders" class="message-list" aria-label="陪伴动态" :aria-busy="String(inbox.loading)">
        <p v-if="inbox.error" class="message-empty" role="alert">{{ inbox.error }} <button type="button" class="message-link" @click="loadInbox">重新读取</button></p>
        <p v-else-if="!permitted" class="message-empty">当前账号没有消息可查看。</p>
        <p v-else-if="!inbox.data" class="message-empty" role="status">正在读取消息…</p>
        <p v-else-if="!groups.length" class="message-empty">这个筛选范围内还没有消息。</p>
        <template v-else>
          <section v-for="group in groups" :key="group.day" class="message-day">
            <h3>{{ group.label }}</h3>
            <ul>
              <li v-for="item in group.rows" :key="item.id" class="message-row" :class="{unread:item.state==='UNREAD'}">
                <span class="message-icon" :class="[messageClass(item.sourceType), {urgent:item.level==='URGENT' && item.state!=='HANDLED'}]" aria-hidden="true">
                  <i :class="messageInfo(item).icon" />
                </span>
                <div class="message-text">
                  <p><span>{{ messageInfo(item).label }}</span><time v-if="item.createdAt" :datetime="item.createdAt"> · {{ messageTime(item.createdAt) }}</time></p>
                  <h4>{{ messageTitle(item) }}</h4>
                </div>
                <span class="message-status" :class="item.state.toLowerCase()">{{ messageStates[item.state] }}</span>
                <button v-if="messageTypes[item.sourceType]" type="button" class="message-action" :class="{filled:item.state==='UNREAD' && !messageInfo(item).kind}"
                  :disabled="!!writing" @click="openMessage(item)">{{ messageAction(item) }}</button>
                <el-dropdown v-if="menuAvailable(item)" trigger="click" placement="bottom-end" @command="mark(item, $event)">
                  <button type="button" class="message-more" :aria-label="'操作：'+messageTitle(item)" :disabled="!!writing"><i class="el-icon-more" aria-hidden="true" /></button>
                  <el-dropdown-menu slot="dropdown">
                    <el-dropdown-item v-if="item.state==='UNREAD'" command="READ">标为已读</el-dropdown-item>
                    <el-dropdown-item v-if="canHandleMessage(item)" command="HANDLED">标为已处理</el-dropdown-item>
                  </el-dropdown-menu>
                </el-dropdown>
              </li>
            </ul>
          </section>
          <el-pagination v-if="Number(inbox.data.total)>limit" class="message-pagination" aria-label="消息翻页" small
            :current-page="inboxPage" :page-size="limit" :total="Number(inbox.data.total)" :pager-count="5" layout="prev, pager, next" @current-change="inboxPage=$event" />
        </template>
      </section>

      <section v-else class="message-list reminder-list" aria-label="待核实事项及处理记录" :aria-busy="String(reminderRows.loading)">
        <div class="reminder-filters">
          <div class="message-tabs compact" aria-label="事项类型">
            <button v-for="(label, kind) in reminderKinds" :key="kind" type="button" :aria-pressed="String(activeKind===kind)" @click="chooseKind(kind)">{{ label }}
              <span v-if="pending.data && Number(pending.data[kind].pending)" class="message-count">{{ pending.data[kind].pending }}</span>
            </button>
          </div>
          <label class="message-select">
            <select v-model="handledHistory" aria-label="事项处理状态" @change="reminderPage=1">
              <option :value="false">待核实</option><option :value="true">已处理</option>
            </select>
            <i class="el-icon-arrow-down" aria-hidden="true" />
          </label>
        </div>
        <p v-if="permitted && activeKind==='attention' && !growthEnabled" class="reminder-consent">
          成长关注的自动提醒尚未开启。<button type="button" class="message-link" @click="$emit('settings')">授权与隐私</button>
        </p>
        <p v-if="reminderRows.error" class="message-empty" role="alert">{{ reminderRows.error }} <button type="button" class="message-link" @click="loadReminderPage">重新读取</button></p>
        <p v-else-if="!permitted" class="message-empty">当前账号没有待核实事项可查看。</p>
        <p v-else-if="!reminderRows.data" class="message-empty" role="status">正在读取事项…</p>
        <p v-else-if="!reminderRows.data.list.length" class="message-empty">当前范围没有{{ handledHistory ? '已处理记录' : '需要跟进的事项' }}。</p>
        <ul v-else class="reminder-rows">
          <li v-for="item in reminderRows.data.list" :key="item.id" class="reminder-row">
            <span class="message-icon" :class="{urgent: reminderInfo(activeKind, item).urgent}" aria-hidden="true"><i :class="reminderInfo(activeKind, item).icon" /></span>
            <div class="message-text">
              <p>{{ reminderLabel(activeKind, item) }} · {{ messageTime(item.createdAt || item.lastSeenAt, true) }}</p>
              <h4>{{ reminderInfo(activeKind, item).title }}</h4>
            </div>
            <button type="button" class="message-action" @click="openReminder(activeKind, item.id)">{{ handledHistory ? '查看详情' : '去核实' }}</button>
          </li>
        </ul>
        <el-pagination v-if="Number(reminderRows.data && reminderRows.data.total)>limit" class="message-pagination" aria-label="事项翻页" small
          :current-page="reminderPage" :page-size="limit" :total="Number(reminderRows.data.total)" :pager-count="5" layout="prev, pager, next" @current-change="reminderPage=$event" />
      </section>

      <aside class="message-follow" aria-labelledby="message-follow-title" :aria-busy="String(pending.loading)">
        <header><span class="message-icon" aria-hidden="true"><i class="el-icon-guide" /></span><h3 id="message-follow-title">需要跟进</h3></header>
        <div class="message-follow-body">
          <p v-if="pending.error" class="message-empty" role="alert">{{ pending.error }} <button type="button" class="message-link" @click="loadPending">重新读取</button></p>
          <p v-else-if="permitted && !pending.data" class="message-empty" role="status">正在读取待核实事项…</p>
          <p v-else-if="!followItems.length" class="message-empty">当前没有待核实事项。</p>
          <ul v-else>
            <li v-for="item in followItems" :key="item.kind+':'+item.id">
              <span class="follow-type" :class="{urgent:item.info.urgent}">{{ item.info.label }}</span>
              <h4>{{ item.info.title }}</h4>
              <p>{{ item.info.guidance }}</p>
              <button type="button" class="message-link" @click="openReminder(item.kind, item.id)" :aria-label="'去核实：'+item.info.title">去核实 <i class="el-icon-right" aria-hidden="true" /></button>
            </li>
          </ul>
          <button v-if="pendingTotal>followItems.length && !reminders" type="button" class="message-link overview-link" @click="$emit('view', 'reminders')">查看全部待核实事项 <i class="el-icon-arrow-right" aria-hidden="true" /></button>
          <p v-if="followItems.length" class="message-follow-caption">已读表示看过，核实后可记录处理情况。</p>
        </div>
      </aside>
    </div>

    <MonitorFollowUpDetail v-if="selected" :key="scopeKey+'|'+selected.kind+'|'+selected.id" :selected="selected" :child="child" :child-id="childId"
      :age-scope="ageScope" :revision="revision" @close="selected=null" @changed="refresh(true)" />
  </section>
</template>

<script>
import { monitorRequest } from '@/apis/module/monitor';
import { todayInBeijing } from '@/utils/monitorCalendar.mjs';
import { messageTypes, messageStates, groupMessages, messageTime, presentReminder, reminderStatus } from '@/utils/monitorMessages.mjs';
import MonitorFollowUpDetail from './MonitorFollowUpDetail.vue';

const emptyRead = () => ({ data: null, error: '', loading: false, sequence: 0 });
const kinds = { alerts: '安全提醒', attention: '成长关注' };
const fallbackType = { label: '陪伴提醒', title: '有一条新消息', icon: 'el-icon-bell' };

export default {
  name: 'MonitorMessageCenter',
  components: { MonitorFollowUpDetail },
  props: {
    childId: { type: String, required: true },
    child: { type: Object, required: true },
    ageStage: { type: String, default: 'current' },
    view: { type: String, default: 'inbox' },
    notificationType: { type: String, default: '' },
    reminderKind: { type: String, default: '' },
    revision: Number,
  },
  data() {
    return {
      messageTypes, messageStates, reminderKinds: kinds, today: todayInBeijing(),
      type: this.notificationType, state: '', allStages: true, inboxPage: 1, reminderPage: 1, limit: 6,
      selectedKind: this.reminderKind, handledHistory: false, selected: null, writing: null, actionError: '', disposed: false,
      inbox: emptyRead(), pending: emptyRead(), reminderRows: emptyRead(),
    };
  },
  computed: {
    permitted() { return ['OWNER', 'GUARDIAN'].includes(this.child.role); },
    growthEnabled() { return [true, 1, '1'].includes(this.child.consentScope?.growthAttention); },
    reminders() { return this.view === 'reminders'; },
    base() { return '/children/' + encodeURIComponent(this.childId); },
    ageScope() { return this.allStages ? 'all' : this.ageStage; },
    scopeKey() {
      const actor = this.$store?.state?.userInfo;
      return JSON.stringify([this.childId, this.ageScope, actor?.id ?? actor?.username, this.child.role,
        this.child.policyVersion, this.child.safetyContactId, this.child.state, this.child.cloudConsent, this.child.shareEvidence]);
    },
    inboxKey() { return JSON.stringify([this.scopeKey, this.type, this.state, this.inboxPage]); },
    reminderKey() { return JSON.stringify([this.scopeKey, this.reminders, this.activeKind, this.handledHistory, this.reminderPage]); },
    activeKind() { return this.selectedKind || (Number(this.pending.data?.alerts.pending) ? 'alerts' : 'attention'); },
    pendingTotal() {
      return this.pending.data ? Number(this.pending.data.alerts.pending || 0) + Number(this.pending.data.attention.pending || 0) : 0;
    },
    followItems() {
      if (!this.pending.data) return [];
      return Object.keys(kinds).flatMap(kind => this.pending.data[kind].list.map(record => ({
        kind, id: record.id, info: presentReminder(kind, record),
      }))).slice(0, 3);
    },
    unread() { return Number(this.inbox.data?.scopeUnread ?? this.inbox.data?.unread ?? 0); },
    groups() { return groupMessages(this.inbox.data?.list || [], this.today); },
  },
  watch: {
    notificationType(value) { this.type=value; this.state=''; this.inboxPage=1; },
    reminderKind(value) { this.selectedKind=value; this.handledHistory=false; this.reminderPage=1; },
    scopeKey: { immediate: true, handler() {
      this.selected=null;
      this.actionError='';
      this.$emit('counts', null);
      this.resetRead(this.pending);
      this.loadPending();
    } },
    inboxKey: { immediate: true, handler() { this.resetRead(this.inbox); this.loadInbox(); } },
    reminderKey: { immediate: true, handler() { this.resetRead(this.reminderRows); this.loadReminderPage(); } },
    revision() { this.refresh(); },
  },
  beforeDestroy() { this.disposed=true; },
  methods: {
    messageTime,
    reminderInfo: presentReminder,
    reminderLabel: reminderStatus,
    messageInfo(item) { return messageTypes[item.sourceType] || fallbackType; },
    messageClass(type) { return type?.toLowerCase(); },
    messageTitle(item) {
      const type=this.messageInfo(item);
      if (item.sourceTitle) return item.sourceTitle;
      return type.kind ? presentReminder(type.kind, { category: item.sourceCategory, level: item.level }).title : type.title;
    },
    messageAction(item) {
      const type=this.messageInfo(item);
      return type.kind && item.state==='HANDLED' ? '查看详情' : type.action;
    },
    chooseKind(kind) { this.selectedKind=kind; this.reminderPage=1; },
    toggleScope() { this.allStages=!this.allStages; this.inboxPage=1; this.reminderPage=1; },
    workspacePath(kind, filters = {}) {
      return this.base + '/workspace/' + kind + '?' + new URLSearchParams({ ageStage: this.ageScope, ...filters });
    },
    resetRead(resource) { resource.sequence++; resource.data=null; resource.error=''; resource.loading=false; },
    async read(resource, keyName, fetchData) {
      if (!this.permitted || this.disposed) return;
      const sequence=++resource.sequence, key=this[keyName];
      const current=() => !this.disposed && sequence===resource.sequence && key===this[keyName];
      resource.loading=true;
      try {
        const data=await fetchData();
        if (!current()) return;
        resource.data=data;
        resource.error='';
        return data;
      } catch (error) {
        if (current()) { resource.data=null; resource.error=error.message; }
      } finally {
        if (current()) resource.loading=false;
      }
    },
    async loadInbox() {
      const filters = { order: 'recent', page: this.inboxPage, limit: this.limit };
      if (this.type) filters.type=this.type;
      if (this.state) filters.state=this.state;
      const key=this.inboxKey;
      const data=await this.read(this.inbox, 'inboxKey', () => monitorRequest(this.workspacePath('inbox', filters)));
      if (this.disposed || key!==this.inboxKey) return;
      if (data) {
        this.$emit('counts', Number(data.unread || 0));
        this.inboxPage=Number(data.page || 1);
      }
    },
    loadPending() {
      const filters = { state: 'pending', limit: 3 };
      return this.read(this.pending, 'scopeKey', async () => {
        const [alerts, attention] = await Promise.all([
          monitorRequest(this.workspacePath('alerts', filters)),
          monitorRequest(this.workspacePath('attention', filters)),
        ]);
        return { alerts, attention };
      });
    },
    async loadReminderPage() {
      if (!this.reminders) return;
      const kind=this.activeKind, key=this.reminderKey;
      const state=this.handledHistory ? (kind==='alerts' ? 'handled' : 'RESOLVED') : 'pending';
      const data=await this.read(this.reminderRows, 'reminderKey', () => monitorRequest(this.workspacePath(kind, {state,page:this.reminderPage,limit:this.limit})));
      if (!this.disposed && key===this.reminderKey && data) this.reminderPage=Number(data.page || 1);
    },
    refresh(force = false) {
      this.today=todayInBeijing();
      if (force || !this.inbox.loading) this.loadInbox();
      if (force || !this.pending.loading) this.loadPending();
      if (force || !this.reminderRows.loading) this.loadReminderPage();
    },
    canHandleMessage(item) {
      return item.state!=='HANDLED' && ['REPORT', 'REVIEW'].includes(item.sourceType);
    },
    menuAvailable(item) { return item.state==='UNREAD' || this.canHandleMessage(item); },
    async mark(item, state) {
      if (!this.permitted || this.writing || (state==='HANDLED' && !this.canHandleMessage(item))) return false;
      this.actionError='';
      const key=this.scopeKey, action={};
      this.writing=action;
      try {
        const body=state==='HANDLED' ? { state, note: '已查看相关内容' } : { state };
        await monitorRequest(this.base + '/inbox/' + encodeURIComponent(item.id), 'PUT', body);
        const current=!this.disposed && key===this.scopeKey;
        if (current) this.refresh(true);
        return current;
      } catch (error) {
        if (!this.disposed && key===this.scopeKey) this.actionError=error.message;
        return false;
      } finally {
        if (this.writing===action) this.writing=null;
      }
    },
    async openMessage(item) {
      if (!this.permitted || this.writing || !item.sourceId) return;
      const { kind }=this.messageInfo(item);
      if (kind) return this.openReminder(kind, item.sourceId);
      if (item.state==='UNREAD' && !await this.mark(item, 'READ')) return;
      this.$emit('source', item);
    },
    openReminder(kind, id) { if (this.permitted && id) this.selected={kind,id}; },
  },
};
</script>

<style src="@/assets/monitor-message-center.css"></style>
