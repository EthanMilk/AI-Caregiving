<route lang="jsonc" type="page">
{ "style": { "navigationBarTitleText": "我的专属宠物" } }
</route>
<script setup lang="ts">
import { onLoad } from '@dcloudio/uni-app'
import { computed, ref } from 'vue'
import { petGet, petPost, petSave } from '@/api/pet'

const children = ref<any[]>([])
const child = ref('')
const workspace = ref<any>({})
const form = ref<any>({ traits: [], interests: [], blockedTopics: [], reminders: {} })
const consent = ref(false)
const busy = ref(false)
const message = ref('')
const tab = ref('profile')
const history = ref<any[]>([])
const page = ref(1)
const total = ref(0)
const historyKind = ref('rewards')
const game = ref<any>({})
const answer = ref('')
const lesson = ref('')
const eventId = ref('')
const reviewRow = ref<any>(null)
const reviewScore = ref(100)
const reviewNote = ref('')
const memories = ref<any[]>([])
let epoch = 0
const writable = computed(() => ['OWNER', 'GUARDIAN'].includes(workspace.value.role))
const selectedLabel = computed(() => children.value.find(c => c.id === child.value)?.nickname || '选择孩子')
const tabs = [{ id: 'profile', label: '专属宠物' }, { id: 'controls', label: '家长设置' }, { id: 'foods', label: '食物篮' }, { id: 'game', label: '知识游戏' }, { id: 'history', label: '成长记录' }, { id: 'memory', label: '成长记忆' }]
const kinds = [{ id: 'rewards', label: '学习奖励' }, { id: 'feeds', label: '投喂记录' }, { id: 'challenges', label: '知识互动' }]
const rewardLabels: Record<string, string> = { LEARNING: '参与学习', UNDERSTANDING: '知识核对', REVIEW: '完成复习', GAME_PARTICIPATION: '参与知识互动', GAME_UNDERSTANDING: '互动知识核对' }
const states: Record<string, string> = { RESERVED: '等待设备接收', STARTED: '设备进食中', COMPLETED: '进食完成', NOT_STARTED: '未开始，食物已保留', INTERRUPTED: '已停止', UNKNOWN: '结果待核对', DONE: '已核对', PENDING: '等待核对', RUNNING: '核对中', REVIEW_REQUIRED: '需要家长复核', FAILED: '核对未完成', OPEN: '等待回答', ANSWERED: '已回答', PAUSED: '已暂停', WAITING: '等待回答' }
const id = () => `${Date.now().toString(36)}${Math.random().toString(36).slice(2)}`
const errorText = (e: any) => e?.message || '这次操作未完成，请刷新确认结果'

async function selectChild(index: number) {
  child.value = children.value[index]?.id || ''
  const current = ++epoch
  workspace.value = {}; history.value = []; game.value = {}; message.value = ''; answer.value = ''; lesson.value = ''; eventId.value = ''; consent.value = false; page.value = 1; memories.value = []; reviewRow.value = null
  form.value = { traits: [], interests: [], blockedTopics: [], reminders: {} }
  if (!child.value) return
  try {
    const value = await petGet(`/children/${encodeURIComponent(child.value)}`)
    if (current !== epoch) return
    workspace.value = value
    form.value = JSON.parse(JSON.stringify({ ...value.profile, reminders: value.reminders }))
    for (const key of ['enabled', 'cameraAllowed', 'memoryEnabled', 'childRenameAllowed']) form.value[key] = [true, 1, '1'].includes(form.value[key])
    await loadHistory()
    const growth = await petGet(`/children/${encodeURIComponent(child.value)}/growth`)
    if (current === epoch) memories.value = growth.memory || []
  }
  catch (e) { if (current === epoch) message.value = errorText(e) }
}
async function action(run: () => Promise<any>, done: (v: any) => void) {
  if (busy.value || !writable.value) return
  const current = epoch
  busy.value = true; message.value = ''
  try { const value = await run(); if (current === epoch) done(value) }
  catch (e) { if (current === epoch) message.value = errorText(e) }
  finally { busy.value = false }
}
function toggle(key: string, value: string, maximum: number) {
  if (!writable.value || busy.value) return
  const list = form.value[key]
  form.value[key] = list.includes(value) ? list.filter((v: string) => v !== value) : list.length < maximum ? [...list, value] : list
}
async function save() {
  const target = child.value
  await action(() => petSave(target, { ...form.value, consentConfirmed: consent.value }), (value) => { form.value = { ...form.value, ...value }; message.value = '设置已保存'; consent.value = false })
}
async function refreshFoods() {
  const current = epoch, target = child.value
  const value = await petGet(`/children/${encodeURIComponent(target)}`)
  if (current === epoch) { workspace.value.foods = value.foods; workspace.value.role = value.role }
}
async function feed(food: any) {
  const target = child.value, device = workspace.value.devices?.[0]?.macAddress
  if (!device) { message.value = '请先绑定主要设备'; return }
  await action(async () => { const result = await petPost(`/children/${target}/feeds`, { foodId: food.id, mac: device, eventId: id() }); await refreshFoods(); return result }, () => { message.value = '投喂已提交，可在投喂记录查看设备回执'; void loadHistory() })
}
async function startGame() {
  eventId.value ||= id()
  const target = child.value
  await action(() => petPost(`/children/${target}/games`, { eventId: eventId.value, ...(lesson.value ? { lessonId: lesson.value } : {}) }), (value) => { game.value = value; answer.value = ''; eventId.value = '' })
}
async function turn(content: string) {
  const target = child.value, gameId = game.value.challengeId
  if (!gameId || !content.trim()) return
  await action(() => petPost(`/children/${target}/games/${gameId}/turn`, { content }), (value) => { message.value = value.reply; if (content === '退出游戏') game.value = {}; void refreshFoods().catch(e => { message.value = errorText(e) }); void loadHistory() })
}
async function loadHistory() {
  if (!child.value) return
  const current = epoch, kind = historyKind.value, selectedPage = page.value
  try {
    const value = await petGet(`/children/${child.value}/history?kind=${kind}&page=${selectedPage}`)
    if (current === epoch && kind === historyKind.value && selectedPage === page.value) { history.value = value.items; total.value = Number(value.total) }
  }
  catch (e) { if (current === epoch) message.value = errorText(e) }
}
async function reviewAnswer() {
  if (!reviewRow.value || !reviewNote.value.trim()) return
  const target = child.value, row = reviewRow.value
  await action(() => petPost(`/children/${target}/challenges/${row.id}/review`, { score: Number(reviewScore.value), feedback: reviewNote.value, expectedContent: row.content, confirmed: true }), () => { reviewRow.value = null; message.value = '核对结果已保存，原模型结果仍保留'; void loadHistory() })
}
async function approveMemory(row: any) {
  const target = child.value
  await action(async () => {
    const { http } = await import('@/http/request/alova')
    await http.Put(`/pet/children/${target}/growth/memory/${row.id}`, { category: row.category, content: row.content, status: 'APPROVED', revision: row.revision }, { meta: { ignoreAuth: false, toast: false } })
    return petGet(`/children/${target}/growth`)
  }, value => { memories.value = value.memory || []; message.value = '成长事实已确认' })
}
function chooseKind(kind: string) { historyKind.value = kind; page.value = 1; void loadHistory() }
onLoad(async (options) => {
  try {
    const agentId = String(options?.agentId || '')
    const rows = await petGet('/children')
    children.value = agentId ? rows.filter((row: any) => row.agentId === agentId) : []
    if (children.value.length) await selectChild(0)
  } catch (e) { message.value = errorText(e) }
})
</script>
<template>
  <view class="pet-page">
    <picker :range="children" range-key="nickname" :disabled="busy" @change="selectChild(Number($event.detail.value))"><view class="child-picker">{{ selectedLabel }} ▾</view></picker>
    <view v-if="!children.length" class="card">请先在家庭管理中将孩子绑定到这个智能体。</view>
    <template v-if="workspace.profile">
      <scroll-view scroll-x class="tab-strip"><view class="tabs"><button v-for="item in tabs" :key="item.id" :class="{ active: tab === item.id }" @click="tab = item.id">{{ item.label }}</button></view></scroll-view>
      <view v-if="tab === 'profile'" class="card">
        <text class="label">宠物名字（最多16字）</text><input v-model="form.petName" maxlength="16" :disabled="!writable || busy" />
        <text class="label">性格（最多3项）</text><view class="choices"><button v-for="(label, key) in workspace.traitOptions" :key="key" :class="{ active: form.traits.includes(key) }" @click="toggle('traits', String(key), 3)">{{ label }}</button></view>
        <text class="label">兴趣（最多4项）</text><view class="choices"><button v-for="(label, key) in workspace.interestOptions" :key="key" :class="{ active: form.interests.includes(key) }" @click="toggle('interests', String(key), 4)">{{ label }}</button></view>
        <text class="label">表达方式</text><picker :range="['随话题自然展开', '偏简洁', '偏详细']" :disabled="!writable || busy" @change="form.verbosity = ['NATURAL', 'BRIEF', 'DETAILED'][Number($event.detail.value)]"><view class="field">{{ { NATURAL: '随话题自然展开', BRIEF: '偏简洁', DETAILED: '偏详细' }[form.verbosity] }}</view></picker>
        <view class="row">跨会话兴趣与已确认记忆<switch :checked="form.memoryEnabled" :disabled="!writable || busy" @change="form.memoryEnabled = $event.detail.value" /></view>
        <view class="row">允许孩子语音改名<switch :checked="form.childRenameAllowed" :disabled="!writable || busy" @change="form.childRenameAllowed = $event.detail.value" /></view>
        <text class="note">名字与唤醒词分别设置。成长事实需家长确认，不使用心理报告作为聊天记忆。</text>
      </view>
      <view v-if="tab === 'controls'" class="card">
        <view class="row">陪伴与游戏<switch :checked="form.enabled" :disabled="!writable || busy" @change="form.enabled = $event.detail.value" /></view>
        <view class="row">允许摄像头识别<switch :checked="form.cameraAllowed" :disabled="!writable || busy" @change="form.cameraAllowed = $event.detail.value" /></view>
        <text class="label">每日分钟数（5—120）</text><input v-model.number="form.dailyMinutes" type="number" :disabled="!writable || busy" />
        <view class="row">安静时段开始<picker mode="time" :value="form.quietStart" :disabled="!writable || busy" @change="form.quietStart = $event.detail.value"><view class="field">{{ form.quietStart }}</view></picker></view>
        <view class="row">安静时段结束<picker mode="time" :value="form.quietEnd" :disabled="!writable || busy" @change="form.quietEnd = $event.detail.value"><view class="field">{{ form.quietEnd }}</view></picker></view>
        <text class="note">开始和结束相同表示关闭安静时段。</text>
        <text class="label">额外限制的主题</text><view class="choices"><button v-for="(label, key) in workspace.topicOptions" :key="key" :class="{ active: form.blockedTopics.includes(key) }" @click="toggle('blockedTopics', String(key), 4)">{{ label }}</button></view>
        <text class="note">平台基础保护始终开启，正常求助和身体安全教育仍可使用。</text>
      </view>
      <view v-if="['profile', 'controls'].includes(tab) && writable" class="card">
        <label class="note"><checkbox :checked="consent" @click="consent = !consent" />已向孩子说明个性化、学习奖励和模型处理范围</label>
        <button class="primary" :disabled="busy" @click="save">保存设置</button>
      </view>
      <view v-if="tab === 'foods'" class="card">
        <text class="note">有效参与1份，知识核对通过可再得1份，符合条件的复习1份。每日最多10份，同一知识活动去重。没有食物也能学习和聊天。</text>
        <view class="food-grid"><view v-for="food in workspace.foods" :key="food.id" class="food"><image :src="`/static/pet/${food.id}.png`" mode="aspectFit" /><text>{{ food.name }} · {{ food.quantity }}份</text><button :disabled="busy || !writable || !food.quantity" @click="feed(food)">投喂</button></view></view>
        <text class="label">奖励偏好的食物</text><picker :range="workspace.foods" range-key="name" :disabled="!writable || busy" @change="form.favoriteFood = workspace.foods[Number($event.detail.value)].id"><view class="field">{{ workspace.foods.find((f: any) => f.id === form.favoriteFood)?.name }}</view></picker>
        <button v-if="writable" :disabled="busy || !consent" @click="save">保存食物偏好（先在宠物设置确认说明）</button>
        <text class="note">这是屏幕里的虚拟食物，请勿将真实食物或液体放进设备。</text>
      </view>
      <view v-if="tab === 'game'" class="card">
        <text class="note">零食物也可开始。设备上说“围绕刚才来个知识游戏”，可以继续本次对话的知识。</text>
        <picker :range="workspace.lessons" range-key="title" :disabled="busy" @change="lesson = workspace.lessons[Number($event.detail.value)].id; eventId = ''"><view class="field">{{ workspace.lessons.find((l: any) => l.id === lesson)?.title || '选择适龄知识' }}</view></picker>
        <button class="primary" :disabled="busy || !writable" @click="startGame">开始小挑战</button>
        <template v-if="game.challengeId"><text class="label">{{ game.title }}</text><text class="paragraph">{{ game.text }}</text><text class="note">来源：{{ game.source }}</text><input v-model="answer" maxlength="1000" placeholder="说说你的想法" :disabled="busy || !writable" /><button :disabled="busy || !writable || !answer.trim()" @click="turn(answer)">提交回答</button><view class="choices"><button :disabled="busy || !writable" @click="turn('给个提示')">给个提示</button><button :disabled="busy || !writable" @click="turn('讲解这题')">一起看讲解</button><button :disabled="busy || !writable" @click="turn('退出游戏')">先休息</button></view></template>
      </view>
      <view v-if="tab === 'history'" class="card">
        <view class="choices"><button v-for="kind in kinds" :key="kind.id" :class="{ active: historyKind === kind.id }" @click="chooseKind(kind.id)">{{ kind.label }}</button></view>
        <view v-for="row in history" :key="row.id" class="record"><text v-if="historyKind === 'rewards'">{{ row.knowledgeLabel || '学习活动' }} · {{ rewardLabels[row.sourceKind] }} · 获得{{ row.quantity }}份</text><text v-else-if="historyKind === 'feeds'">{{ row.foodId }} · {{ states[row.status] || row.status }}</text><template v-else><text>{{ row.content || '尚未作答' }}</text><text class="note">{{ states[row.aiStatus] || row.aiStatus }} · {{ row.feedback }}</text><text v-if="row.humanScore != null" class="note">家长复核{{ row.humanScore }}分：{{ row.humanFeedback }}</text><button v-if="writable && row.aiStatus === 'REVIEW_REQUIRED'" @click="reviewRow = row; reviewNote = ''">核对本题结果</button></template><text class="note">{{ row.createdAt }}</text></view>
        <view v-if="reviewRow"><text class="label">核对孩子的实际回答</text><input v-model.number="reviewScore" type="number" placeholder="0—100分" /><input v-model="reviewNote" maxlength="600" placeholder="填写核对依据，原模型结果会保留" /><button :disabled="busy || !reviewNote.trim()" @click="reviewAnswer">确认核对结果</button><button @click="reviewRow = null">取消</button></view>
        <view class="row"><button :disabled="page <= 1" @click="page--; loadHistory()">上一页</button><text>{{ page }}</text><button :disabled="page * 10 >= total" @click="page++; loadHistory()">下一页</button></view>
      </view>
      <view v-if="tab === 'memory'" class="card"><text class="note">孩子提出的成长事实需家长确认后，才会在相关话题中使用。</text><view v-for="row in memories" :key="row.id" class="record"><text>{{ row.content }}</text><text class="note">{{ row.status === 'APPROVED' ? '已确认' : '等待确认' }}</text><button v-if="writable && row.status === 'PENDING'" :disabled="busy" @click="approveMemory(row)">确认这条成长事实</button></view><text v-if="!memories.length" class="note">还没有成长事实。</text></view>
      <text v-if="!writable" class="note">当前家庭角色可查看资料；修改由监护成员操作。</text>
    </template>
    <view v-if="message" class="message" role="status">{{ message }}</view>
  </view>
</template>
<style scoped>
.pet-page{padding:28rpx;color:#23395d;background:#f4f7fc;min-height:100vh}.child-picker{padding:24rpx;font-size:36rpx;font-weight:600}.card{padding:28rpx;background:white;border-radius:22rpx;margin:20rpx 0}.label,.paragraph,.note{display:block;line-height:1.7}.label{margin:22rpx 0 10rpx;font-weight:600}.note{font-size:24rpx;color:#66758b;margin:12rpx 0}.paragraph{margin:20rpx 0}.tabs{display:flex;gap:12rpx;white-space:nowrap}.tabs button{flex-shrink:0}.choices{display:flex;gap:12rpx;flex-wrap:wrap;margin:16rpx 0}button{font-size:26rpx;margin:8rpx 0;line-height:2.5;border-radius:16rpx;padding:0 20rpx;background:#edf2f9;color:#33496a}.active,.primary{background:#336cff;color:white}.row{display:flex;justify-content:space-between;align-items:center;gap:16rpx;margin:20rpx 0}input,.field{padding:18rpx;border:1px solid #dce4f0;border-radius:12rpx;background:#f8faff;font-size:28rpx}.food-grid{display:grid;grid-template-columns:1fr 1fr;gap:20rpx;margin:24rpx 0}.food{padding:16rpx;background:#f5f8fd;border-radius:16rpx;text-align:center}.food image{display:block;margin:auto;width:88rpx;height:88rpx}.food text{display:block;font-size:26rpx}.record{padding:22rpx 0;border-bottom:1px solid #e7edf5}.message{padding:24rpx;border-radius:16rpx;background:#eaf1ff;line-height:1.8;margin:24rpx 0;white-space:pre-wrap}
</style>
