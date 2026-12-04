<template>
  <el-dialog :visible="true" :title="title" append-to-body width="min(620px, calc(100vw - 24px))"
    custom-class="message-follow-up-dialog" :close-on-click-modal="false" @close="$emit('close')">
    <p v-if="loading && !record" class="follow-detail-note" role="status">正在读取事项…</p>
    <p v-if="error" class="follow-detail-error" role="alert">{{ error }} <button v-if="!record" type="button" @click="load(true)">重新读取</button></p>
    <template v-if="record">
      <div class="follow-detail-heading">
        <span class="message-icon" :class="{urgent: info.urgent}" aria-hidden="true"><i :class="info.icon" /></span>
        <div><h3>{{ info.title }}</h3><p>{{ statusLabel }} <span v-if="ageLabel"> · {{ ageLabel }}</span></p></div>
      </div>
      <dl class="follow-detail-meta">
        <div><dt>{{ isSafety ? '提醒时间' : '最近记录' }}</dt><dd>{{ messageTime(record.createdAt || record.lastSeenAt, true) }}</dd></div>
        <div v-if="!isSafety"><dt>出现次数</dt><dd>{{ record.seenCount }} 次</dd></div>
        <div v-if="record.acknowledgedAt || record.handledAt"><dt>状态更新时间</dt><dd>{{ messageTime(record.acknowledgedAt || record.handledAt, true) }}</dd></div>
      </dl>
      <p class="follow-detail-guidance">{{ info.guidance }}</p>
      <p v-if="isSafety" class="follow-detail-note">如涉及家庭伤害，帮助孩子联系可信任且与事件无关的大人。紧急时请寻求现场帮助。安全提醒通过站内送达。</p>
      <div v-if="record.note" class="follow-detail-history"><strong>处理记录</strong><p>{{ record.note }}</p></div>
      <form v-if="isSafety && editing" class="follow-detail-form" @submit.prevent="saveNote">
        <label for="follow-up-note">处理记录</label>
        <textarea id="follow-up-note" ref="note" v-model="note" rows="4" maxlength="500" placeholder="写下你了解的情况和已采取的行动"></textarea>
        <div class="follow-detail-actions">
          <button type="button" class="message-action" :disabled="saving" @click="editing=false">取消</button>
          <button type="submit" class="message-action filled" :disabled="saving || !note.trim()">保存并标为已处理</button>
        </div>
      </form>
      <div v-else-if="writable" class="follow-detail-actions">
        <button v-if="isSafety && !info.handled" type="button" class="message-action filled" :disabled="saving" @click="editNote">记录处理情况</button>
        <template v-if="!isSafety">
          <button v-if="record.status!=='OPEN'" type="button" class="message-action" :disabled="saving" @click="setAttention('OPEN')">设为待核实</button>
          <button v-if="record.status!=='OBSERVING'" type="button" class="message-action" :disabled="saving" @click="setAttention('OBSERVING')">继续观察</button>
          <button v-if="record.status!=='RESOLVED'" type="button" class="message-action filled" :disabled="saving" @click="setAttention('RESOLVED')">标为已处理</button>
        </template>
      </div>
    </template>
  </el-dialog>
</template>

<script>
import { monitorRequest } from '@/apis/module/monitor';
import { presentReminder, reminderStatus, messageTime } from '@/utils/monitorMessages.mjs';

export default {
  name: 'MonitorFollowUpDetail',
  props: {
    childId: { type: String, required: true },
    child: { type: Object, required: true },
    selected: { type: Object, required: true },
    ageScope: { type: String, required: true },
    revision: Number,
  },
  data: () => ({ record: null, error: '', loading: false, saving: false, editing: false, note: '', requestId: 0, disposed: false }),
  computed: {
    isSafety() { return this.selected.kind === 'alerts'; },
    title() { return this.isSafety ? '安全提醒详情' : '成长关注详情'; },
    base() { return '/children/' + encodeURIComponent(this.childId); },
    info() { return presentReminder(this.selected.kind, this.record); },
    writable() { return ['OWNER', 'GUARDIAN'].includes(this.child.role); },
    statusLabel() { return reminderStatus(this.selected.kind, this.record); },
    ageLabel() { return this.child.ageStages?.find(stage => stage.key === this.record.ageStage)?.label; },
  },
  watch: {
    revision() { if (!this.loading && !this.saving) this.load(false); },
  },
  mounted() { this.load(true); },
  beforeDestroy() { this.disposed = true; this.requestId++; },
  methods: {
    messageTime,
    pathFor(kind, id) { return this.base + '/' + kind + '/' + encodeURIComponent(id); },
    async load(markRead) {
      const token = ++this.requestId;
      this.loading = true;
      this.error = '';
      const { kind, id } = this.selected;
      const params = new URLSearchParams({ ageStage: this.ageScope, anchor: id, limit: '1' });
      try {
        const data = await monitorRequest(this.base + '/workspace/' + kind + '?' + params);
        if (this.disposed || token !== this.requestId) return;
        const record = data.list.find(item => item.id === id);
        if (!record) throw new Error('这条事项已不在当前可查看范围。');
        if (markRead && !presentReminder(kind, record).handled) {
          if (record.notificationId && record.notificationState === 'UNREAD') {
            await monitorRequest(this.pathFor('inbox', record.notificationId), 'PUT', { state: 'READ' });
            record.notificationState = 'READ';
          } else if (this.isSafety && !record.notificationId && record.status === 'UNREAD') {
            await monitorRequest(this.pathFor('alerts', record.id), 'PUT', { acknowledged: false });
            record.status = 'READ';
          }
          if (this.disposed || token !== this.requestId) return;
        }
        this.record = record;
        if (markRead) this.$emit('changed');
      } catch (error) {
        if (!this.disposed && token === this.requestId) { this.record = null; this.error = error.message; }
      } finally {
        if (!this.disposed && token === this.requestId) this.loading = false;
      }
    },
    editNote() { this.editing = true; this.$nextTick(() => this.$refs.note?.focus()); },
    saveNote() {
      if (this.note.trim()) this.update({ acknowledged: true, note: this.note.trim() });
    },
    setAttention(status) { this.update({ status, expectedStatus: this.record.status }); },
    async update(change) {
      if (!this.record || this.saving || !this.writable) return;
      this.saving = true;
      this.error = '';
      try {
        await monitorRequest(this.pathFor(this.selected.kind, this.selected.id), 'PUT', change);
        if (this.disposed) return;
        this.editing = false;
        this.$emit('changed');
        await this.load(false);
      } catch (error) {
        if (!this.disposed) this.error = error.message;
      } finally {
        if (!this.disposed) this.saving = false;
      }
    },
  },
};
</script>
