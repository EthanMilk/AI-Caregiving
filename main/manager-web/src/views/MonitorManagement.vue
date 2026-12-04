<template>
  <div class="monitor-page">
    <HeaderBar />
    <DeviceDiagnosticsDialog :visible.sync="diagnosticsVisible" :mac="diagnosticMac" :child-id="childId" />
    <main class="monitor-main" v-loading="loading">
      <div class="monitor-heading"><div><h1>AI 监测</h1><p>和孩子一起，慢慢长大。</p></div><el-button type="text" icon="el-icon-refresh" :disabled="busy || historyLoading" @click="loadFamilies">刷新记录</el-button></div>
      <section class="monitor-context" aria-label="当前设备与观察范围">
        <WorkspaceDevicePicker input-id="monitor-device" :items="workspaceDevices" :device="workspaceDevice"
          :loading="loading || busy" @select="chooseWorkspaceDevice" />
        <div v-if="child" class="context-picker">
          <label>当前孩子</label><strong>{{ child.nickname }}</strong>
        </div>
        <AgeStagePanel v-if="child" inline compact-help :child-id="childId" :child-name="child.nickname" :stages="child.ageStages" :selected="child.selectedAgeStage" :current="child.currentAgeStage" :writable="canWrite" :disabled="busy || historyLoading" @change="selectAgeStage" @saved="refreshChild" />
        <span v-if="child" class="observation-status" :class="{paused:child.state!=='ACTIVE'}"><i :class="child.state==='ACTIVE'?'el-icon-success':'el-icon-video-pause'" /> {{ child.state === 'ACTIVE' ? '观察已开启' : stateLabel(child.state) }}</span>
        <div v-if="child" class="context-actions"><el-button icon="el-icon-setting" @click="settingsVisible=true">设备与隐私</el-button><el-button v-if="canWrite" type="primary" icon="el-icon-plus" @click="openFeedback(null)">记录一次沟通</el-button></div>
      </section>
        <p v-if="associationNotice" class="workspace-notice">{{ associationNotice }}</p>
        <template v-if="child">
          <div class="workspace-toolbar" :class="{'message-workspace-toolbar':workspaceSection==='messages','plan-workspace-toolbar':workspaceSection==='plans'}"><nav class="workspace-navigation" aria-label="AI 监测主要栏目"><button v-for="item in workspaceTabs" :key="item.key" :class="{active:workspaceSection===item.key}" :aria-current="workspaceSection===item.key?'page':null" @click="openWorkspace(item.key)"><i :class="item.icon" aria-hidden="true" /><span>{{ item.label }}</span><small v-if="item.key==='messages' && unreadCount>0" class="nav-count">{{ unreadCount>99?'99+':unreadCount }}</small></button></nav><el-select v-if="['overview','records'].includes(workspaceSection) && tab!=='calendar'" :value="tab==='overview'?overviewDays:historyDays" class="range-picker" aria-label="记录时间范围" title="按北京时间的自然日统计，最近天数包含今天" @change="changeRange"><el-option v-for="n in [7,30,90,0]" :key="n" :value="n" :label="n?'最近 '+n+' 天':'全部时间'" /></el-select></div>
          <p v-if="child.historical" class="historical-stage-note">正在查看 {{ selectedStageLabel }} 的历史资料。设备仍按当前实际年龄陪伴；制定新方案请切回当前年龄段。</p>
          <section v-if="workspaceSection==='records'" :class="tab==='calendar'?'cal-workspace':'companion-card workspace-content'">
            <div class="workspace-section-heading"><div v-if="tab!=='calendar'"><h2>对话与发现</h2><p>从真实的表达开始，慢慢了解当时的情境。</p></div><div class="local-navigation"><button :class="{active:tab==='calendar'}" @click="tab='calendar'">总结报告</button><button :class="{active:tab==='reports'}" @click="tab='reports'">单次报告</button><button :class="{active:tab==='sessions'}" @click="tab='sessions'">对话记录</button></div></div>
            <MonitorCalendarReports v-if="tab==='calendar'" :key="childId+':'+ageStage" :child-id="childId" :child="child" :age-stage="ageStage" :revision="overviewRevision" :initial-period="discoveryPeriod" @period="discoveryPeriod=$event" @feedback="openFeedback" @plan="planFromEvidence" @report="openLinkedReport">
              <MonitorOverview compact :child-id="childId" :child="child" :age-stage="ageStage" :days="overviewDays" :revision="overviewRevision" @feedback="openFeedback" @plans="openPlanWorkspace()" @messages="openMessageWorkspace" @counts="unreadCount=$event.unread" /></MonitorCalendarReports>
            <div v-if="tab==='reports'"><div ref="reportStart" class="section-heading history-navigation" v-if="reportTotal">
                <div class="section-title"><h3>对话报告</h3><span class="muted">共 {{ reportTotal }} 份 · 每页 {{ reportLimit }} 份</span></div>
              </div>
              <div v-if="!child.reports.length" class="empty-card small"><i class="el-icon-chat-line-round" /><h3>还没有可查看的报告</h3><p>完成授权后，唤醒设备。即可自然交流。<br>最后一条消息约一分钟后开始后台分析；没有数据不代表没有困扰。</p></div>
              <div v-if="child.reports.length" class="report-list-wrap">
                <table class="report-list">
                  <thead><tr><th scope="col">报告与观察线索</th><th scope="col" class="report-state">分析状态</th><th scope="col" class="report-time">生成时间</th><th scope="col" class="report-operation">操作</th></tr></thead>
                  <tbody><tr v-for="r in child.reports" :key="r.id" :class="{ 'selected-report': reportDetailVisible && reportDetail && reportDetail.id === r.id }">
                    <td class="report-main"><div class="report-caption"><button class="report-title" :title="reportExcerpt(r)" @click="openReportDetail(r)">{{ reportExcerpt(r) }}</button><el-tag size="mini" type="info">{{ r.body.schemaVersion === 2 ? '详版' : '简版' }}</el-tag><el-tag v-if="r.body.coverage && r.body.coverage.partial" size="mini" type="warning">部分对话</el-tag></div><p class="report-row-meta">{{ reportCoverage(r) }} · AI 整理，需核实</p></td>
                    <td class="report-state"><el-tag size="mini" :type="r.jobState === 'ERROR' ? 'danger' : ['RUNNING','PENDING'].includes(r.jobState) ? 'warning' : 'info'">{{ jobLabel(r.jobState || 'DONE') }}</el-tag></td>
                    <td class="report-time"><time>{{ date(r.createdAt) }}</time></td>
                    <td class="report-operation"><el-button size="small" type="text" @click="openReportDetail(r)">查看报告</el-button></td>
                  </tr></tbody>
                </table>
              </div>
              <div v-if="reportTotal" class="history-navigation report-pagination"><el-pagination aria-label="报告翻页" background :current-page="reportPage" :page-size="reportLimit" :total="reportTotal" :pager-count="5" layout="total, prev, pager, next" :disabled="historyLoading" @current-change="changeReportPage" /></div></div><div v-if="tab==='sessions'"><div class="section-heading"><div class="section-title"><h3>会话与分析状态</h3><span class="muted">全部 {{ sessionAllTotal }} · 待分析与重试 {{ sessionWorkTotal }}</span></div></div>
              <div class="session-filter"><el-radio-group :value="sessionFilter" :disabled="historyLoading" size="small" aria-label="会话筛选" @input="changeSessionFilter"><el-radio-button label="content">有内容的对话</el-radio-button><el-radio-button label="all">全部会话</el-radio-button><el-radio-button label="work">待分析与重试</el-radio-button></el-radio-group><small class="muted">包括等待、分析中及生成失败的会话</small></div>
              <el-table :data="child.sessions" :empty-text="sessionFilter === 'work' ? '没有等待分析或重试的会话' : '暂无会话'">
                <el-table-column label="时间" min-width="150"><template slot-scope="s">{{ date(s.row.createdAt) }}</template></el-table-column>
                <el-table-column label="开始状态" width="100"><template slot-scope="s">{{ isTrue(s.row.assent) ? '已开始' : '待开始' }}</template></el-table-column>
                <el-table-column label="报告状态" min-width="120"><template slot-scope="s"><el-tag size="small" :type="s.row.jobState === 'ERROR' ? 'danger' : ['PENDING','RUNNING'].includes(s.row.jobState) ? 'warning' : 'info'">{{ s.row.jobState === 'IDLE' && Number(s.row.revision) > 0 ? '待生成' : jobLabel(s.row.jobState) }}</el-tag></template></el-table-column>
                <el-table-column label="操作" width="220"><template slot-scope="s"><el-button type="text" :disabled="!canReadChat || busy" :title="chatPermissionMessage" @click="openConversation(s.row.id)">查看聊天</el-button><el-button v-if="s.row.reportId" type="text" @click="openLinkedReport(s.row.reportId)">查看报告</el-button><el-button v-if="canWrite" type="text" :disabled="busy || !s.row.revision || child.state !== 'ACTIVE' || ['RUNNING', 'PENDING'].includes(s.row.jobState)" @click="generate(s.row.id)">{{ s.row.jobState === 'ERROR' ? '重试生成' : s.row.jobState === 'DONE' ? '重新生成' : '生成报告' }}</el-button></template></el-table-column>
              </el-table>
              <div class="history-navigation session-navigation"><el-pagination aria-label="会话翻页" background :current-page="sessionPage" :page-size="sessionLimit" :page-sizes="[5,10,20]" :total="sessionTotal" :pager-count="5" layout="total, sizes, prev, pager, next" :disabled="historyLoading" @current-change="changeSessionPage" @size-change="changeSessionLimit" /></div></div>
          </section>
          <section v-if="workspaceSection==='plans'" class="plan-workspace" aria-label="陪伴计划">
            <header class="plan-hero">
              <div><h2>陪伴计划</h2><p>根据报告与聊天原话，和小智一起制定方案。</p></div>
              <img src="@/assets/monitor-plan-robot.webp" alt="" />
            </header>
            <div class="plan-toolbar">
              <nav class="plan-tabs" aria-label="陪伴计划栏目">
                <button type="button" :aria-pressed="String(tab==='plans')" @click="openPlanWorkspace()">陪伴方案</button>
                <button type="button" :aria-pressed="String(tab==='reviews')" @click="tab='reviews';selectedReviewPlanId='';targetReviewId=''">阶段回顾</button>
                <button type="button" :aria-pressed="String(tab==='feedback')" @click="tab='feedback';refreshChild(false)">家长观察</button>
              </nav>
              <button v-if="tab==='plans' && canManageCurrent" type="button" class="plan-primary" :disabled="busy" @click="openCompanionDraft">
                <i class="el-icon-plus" aria-hidden="true" /> 制定陪伴方案
              </button>
            </div>
            <MonitorSupportPanel v-if="tab==='plans'" :key="childId+':'+ageStage+':plans'" :child-id="childId" :child="child" :age-stage="ageStage" :plan-id="selectedPlanId" :chat-seed="chatSeed" :start-draft="draftRequest"
              @changed="refreshChild(false)" @show-plan="openPlanWorkspace" @review="openPlanReview" @all="openPlanWorkspace()" @draft-opened="supportSourceReport='';draftRequest=0" />
            <MonitorSupportPanel v-if="tab==='reviews'" :key="childId+':'+ageStage+':reviews'" :child-id="childId" :child="child" :age-stage="ageStage" mode="reviews" :plan-id="selectedReviewPlanId" :source-review-id="targetReviewId"
              @changed="refreshChild(false)" @show-plan="openPlanWorkspace" />
            <div v-if="tab==='feedback'" class="plan-history"><p v-if="workspaceHistoryError" class="workspace-error" role="alert">{{ workspaceHistoryError }} <el-button size="small" @click="refreshChild">重试</el-button></p><div class="feedback-layout">
                <section class="feedback-column">
                  <div class="section-heading"><div class="section-title"><h3>家长观察记录</h3><span class="muted">共 {{ feedbackTotal || child.feedback.length }} 条记录</span></div><el-button v-if="canWrite" type="primary" size="small" icon="el-icon-plus" @click="openFeedback(null)">记录实际沟通</el-button></div>
                  <p class="section-note">记录实际发生的对话、尝试和孩子表达的感受，便于后续回看。</p>
                  <div v-if="!child.feedback.length" class="empty-card small"><i class="el-icon-chat-dot-round" /><h3>还没有家长观察记录</h3></div>
                  <article v-for="f in visibleFeedback" :key="f.id" class="record-row feedback-row"><div class="record-meta"><span class="record-label">{{ f.sessionId ? '来自观察报告' : '日常沟通' }}</span><time>{{ date(f.createdAt) }}</time></div><p class="pre-wrap" :class="{ 'feedback-preview': !expandedFeedback[f.id] && (f.content || '').length > 80 }">{{ f.content }}</p><el-button v-if="(f.content || '').length > 80" type="text" size="small" :aria-expanded="!!expandedFeedback[f.id]" @click="$set(expandedFeedback, f.id, !expandedFeedback[f.id])">{{ expandedFeedback[f.id] ? '收起全文' : '展开全文' }}</el-button><el-button v-if="f.reportId" type="text" size="small" :disabled="busy" @click="openLinkedReport(f.reportId)">查看关联报告</el-button><small v-else-if="f.sessionId" class="muted">关联报告暂不可查看</small></article>
                  <div v-if="feedbackTotal > feedbackLimit" class="history-navigation feedback-pagination"><el-pagination aria-label="反馈翻页" background :current-page="feedbackPage" :page-size="feedbackLimit" :total="feedbackTotal" :pager-count="5" layout="total, prev, pager, next" @current-change="changeFeedbackPage" /></div>
                </section>

              </div></div>
          </section>
          <MonitorMessageCenter v-if="workspaceSection==='messages'" :key="childId+':'+ageStage+':messages'" :child-id="childId" :child="child"
            :age-stage="ageStage" :view="tab" :notification-type="messageType" :reminder-kind="messageKind" :revision="overviewRevision"
            @view="tab=$event" @source="openSupportSource" @counts="unreadCount=$event" @settings="openConsent" />
          <footer class="monitor-footnote"><i class="el-icon-lock" /> 仅基于已授权内容 · AI 整理需结合实际核实 · 不用于诊断或性格定型</footer>
        </template>
        <div v-else-if="!loading" class="empty-card companion-card">
          <h2>{{ workspaceDevice ? '等待关联孩子' : '选择设备查看孩子的陪伴记录' }}</h2>
          <router-link v-if="workspaceDevice && workspaceDevice.owner" :to="firstSetupLink">前往设备首次设置</router-link>
          <router-link v-else-if="!workspaceDevices.length" to="/home">前往智能体管理</router-link>
        </div>
    </main>
    <el-drawer title="设备与隐私" :visible.sync="settingsVisible" size="min(500px, 100vw)" append-to-body class="monitor-settings-drawer">
      <div v-if="child" class="monitor-settings-content"><div class="settings-intro"><h3>{{ child.nickname }}的观察设置</h3><p>查看分享范围、暂停观察，或管理已保存的资料。</p></div>
        <el-button v-if="canWrite" type="primary" icon="el-icon-lock" @click="openConsent">管理授权与隐私</el-button>
        <dl class="privacy-summary"><div><dt>陪伴观察</dt><dd>{{ stateLabel(child.state) }}</dd></div><div><dt>当前账号可见</dt><dd>{{ canReadChat ? '摘要与已授权原话' : '观察摘要' }}</dd></div><div><dt>资料保留</dt><dd>{{ child.retentionDays ? child.retentionDays+' 天' : '尚未设置' }}</dd></div><div><dt>站内安全联系人</dt><dd>{{ safetyContactName }}</dd></div></dl>
        <p v-if="workspaceDevice" class="muted">当前设备 {{ workspaceDevice.alias || workspaceDevice.board }}</p>
        <details class="technical-details"><summary>设备诊断</summary><p class="muted">设备 MAC 与运行诊断</p><ul v-if="child.devices.length" class="device-list"><li v-for="(d,i) in child.devices" :key="d.id || i"><code>{{ d.macAddress }}</code><el-button type="text" size="small" @click="diagnosticMac=d.macAddress;diagnosticsVisible=true">运行诊断</el-button></li></ul><p v-else>尚未绑定设备，可前往智能体管理添加。</p></details>
        <details class="technical-details"><summary>授权记录</summary><div v-for="(c,i) in child.consents" :key="i" class="consent-record"><time>{{ date(c.createdAt) }}</time><span>{{ c.action === 'GRANTED' ? '已授权' : '已撤回' }} · {{ c.policyVersion }}</span></div><p v-if="!child.consents.length" class="muted">暂无授权记录</p></details>
        <p class="device-sharing-note">设备多人共用时，请先暂停观察，避免把其他人的表达记到孩子名下。</p>
        <details class="technical-details"><summary>观察与服务状态</summary><p>有内容的会话 {{ child.stats.sessionCount }} · 有效报告 {{ child.stats.reportCount }}</p><p>对话策略{{ applied?'已应用':'等待对话' }} · 版本 {{ child.policyVersion }}</p><p>“已应用”表示对话服务使用了该版本，不能确认设备播放或孩子采纳。</p></details>
        <section v-if="canWrite" class="data-actions"><h3>资料管理</h3><p>这些操作会清除资料，请谨慎选择。</p><el-button :disabled="busy" @click="handleDataAction('clear')">清除观察数据</el-button><el-button :disabled="busy" type="danger" plain @click="handleDataAction('delete')">删除孩子档案</el-button></section>
      </div>
    </el-drawer>

    <el-drawer :title="reportDetailView === 'chat' ? '孩子与机器人的聊天记录' : '观察报告详情'" :visible.sync="reportDetailVisible" size="min(1440px, 100vw)" append-to-body class="monitor-report-drawer" @opened="reportReady = true" @closed="clearReportDetail">
      <template slot="title"><div class="report-reader-toolbar"><span>{{ reportDetailView === 'chat' ? '孩子与机器人的聊天记录' : '观察报告详情' }}</span><el-button v-if="canManageCurrent && reportDetail && !reportDetail.body.restricted && reportDetailView === 'report'" size="small" @click="createSupportFromReport">根据报告制定方案</el-button><el-button v-if="reportDetail && reportDetailView === 'report'" size="small" plain icon="el-icon-chat-line-round" aria-label="查看聊天记录" :disabled="!canReadChat || reportDetail.body.restricted" :title="chatPermissionMessage" @click="openConversation(reportDetail.sessionId, [])">查看聊天记录</el-button></div></template>
      <template v-if="(reportDetail || chatSessionId) && reportDetailChildId === childId && child">
        <div v-if="reportDetail" v-show="reportDetailView === 'report'" ref="reportDetailBody" class="report-detail-body"><MonitorReportCard v-if="reportReady" :key="reportDetail.id" :report="reportDetail" :child-name="child.nickname" :can-write="canWrite" :actions-visible="false" :chat-available="canReadChat && !reportDetail.body.restricted" :chat-unavailable-reason="chatPermissionMessage" @chat="openConversation(reportDetail.sessionId, $event)" /><p v-else class="report-opening" role="status">正在展开报告…</p></div>
        <MonitorConversation v-if="reportDetailView === 'chat'" :child-id="childId" :child-name="child.nickname" :session-id="chatSessionId" :permitted="canReadChat && !(reportDetail && reportDetail.body.restricted)" :permission-message="chatPermissionMessage" :access-key="chatAccessKey" :highlight-ids="chatHighlightIds" :can-plan="canManageCurrent" @plan="planFromEvidence" />
        <div class="report-detail-actions">
          <el-button v-if="reportDetail && reportDetailView === 'chat'" size="small" @click="returnToReport">返回报告</el-button>
          <el-button size="small" @click="reportDetailVisible = false">关闭</el-button>
          <el-button v-if="canWrite" size="small" :disabled="!canReadChat || busy || (reportDetail && reportDetail.body.restricted)" @click="showEvidence(reportDetailView === 'chat' ? chatSessionId : reportDetail.sessionId, 1, chatHighlightIds[0])">依据与纠错</el-button>
          <template v-if="canWrite && reportDetail">
            <el-button size="small" type="primary" :disabled="busy || reportDetail.body.restricted" @click="openFeedback(reportDetail.id)">记录实际沟通</el-button>
            <el-button size="small" :disabled="busy" @click="openCompanionDraft">设置陪伴计划</el-button>
            <el-button v-if="!reportDetail.body.restricted" size="small" type="text" :disabled="busy || child.state !== 'ACTIVE' || ['RUNNING','PENDING'].includes(reportDetail.jobState)" @click="generate(reportDetail.sessionId)">重新生成{{ reportDetail.body.schemaVersion === 2 ? '' : '详版' }}</el-button>
          </template>
        </div>
      </template>
    </el-drawer>

    <el-dialog title="制定陪伴计划" :visible="dialog === 'plan'" width="min(560px, calc(100vw - 32px))" :close-on-click-modal="false" :close-on-press-escape="!busy" :show-close="!busy" @close="closeDialog">
      <el-form label-position="top" class="plan-form" :disabled="busy" @submit.native.prevent="savePlan">
        <el-form-item label="本次希望支持孩子什么"><el-select v-model="planForm.goal"><el-option v-for="(label,key) in goals" :key="key" :value="key" :label="label" /></el-select></el-form-item>
        <el-form-item label="陪伴方式"><el-radio-group v-model="planForm.style"><el-radio-button label="GENTLE">温和倾听</el-radio-button><el-radio-button label="ENCOURAGING">鼓励尝试</el-radio-button></el-radio-group></el-form-item>
        <el-form-item label="计划期限"><el-input-number v-model="planForm.days" :min="1" :max="14" :step-strict="true" /> 天</el-form-item>
        <p class="plan-example"><strong>邀请示例</strong> {{ planExamples[planForm.goal] }}<br>在话题相关时邀请一次，孩子想停下或换话题时就结束练习。</p>
      </el-form>
      <span slot="footer"><el-button :disabled="busy" @click="closeDialog">取消</el-button><el-button type="primary" :loading="busy" @click="savePlan">保存草稿</el-button></span>
    </el-dialog>
    <el-dialog title="授权与隐私" :visible="dialog === 'consent'" @close="closeDialog" width="600px">
      <el-form v-if="child" label-position="top">
        <el-form-item label="陪伴观察"><el-switch v-model="consentForm.enabled" active-text="启用" inactive-text="暂停" /></el-form-item>
        <el-form-item label="家长可见内容"><el-checkbox v-model="consentForm.shareEvidence">除观察摘要外，允许监护成员查看原文并纠错</el-checkbox><p class="muted fine">本模块不保存原始录音；使用云端语音服务时，必要音频或合成文本会发送至对应提供者。</p></el-form-item>
        <el-form-item label="对话、报告、提醒和观察记录保留期限"><el-select v-model="consentForm.retentionDays"><el-option v-for="n in [7,30,90]" :key="n" :value="n" :label="`${n} 天`" /></el-select></el-form-item>
        <el-form-item label="站内安全联系人"><el-select v-model="consentForm.safetyContactId"><el-option v-for="m in guardians" :key="m.userId" :value="m.userId" :label="m.username || `成员 ${m.userId}`" /></el-select><p class="muted fine">请选择孩子能安全求助的人。开启需关注后，也由这个账号接收。</p></el-form-item>
        <el-form-item label="需关注提醒"><el-checkbox v-model="consentForm.growthAttention" :disabled="!consentForm.enabled">从已授权的对话中自动生成站内提醒</el-checkbox><p class="muted fine">提醒仅展示类别、次数和时间。开启前请向孩子说明。</p></el-form-item>
      </el-form>
      <span slot="footer"><el-button @click="closeDialog">取消</el-button><el-button type="primary" :loading="busy" @click="saveConsent">保存设置</el-button></span>
    </el-dialog>
    <el-dialog title="对话依据与纠错" :visible="dialog === 'evidence'" custom-class="monitor-evidence-dialog" width="min(700px, calc(100vw - 24px))" top="4vh" @close="closeDialog">
      <p class="muted evidence-note">只纠正识别错误或排除混入的其他人表达。修订会标注为监护人修订，并使原报告失效后重新分析。</p>
      <p v-if="evidenceError" class="muted" role="status">{{ evidenceError }}</p>
      <p v-else-if="!evidence.length" class="muted" role="status">本次会话暂无可查看的记录。</p>
      <div v-else ref="evidenceList" class="evidence-list" role="region" aria-label="本页对话依据" tabindex="0">
        <article v-for="e in evidence" :key="e.id" class="evidence-row">
          <div class="panel-heading"><strong>{{ e.role === 'CHILD' ? '孩子表达' : 'AI 生成回复' }}</strong><small class="muted">{{ date(e.createdAt) }}</small></div>
          <p class="pre-wrap">{{ e.content }}</p>
          <p v-if="e.correction" class="correction">监护人修订：{{ e.correction }}</p>
          <el-tag v-if="isTrue(e.excluded)" type="info">已排除</el-tag>
          <div v-else><el-button type="text" :disabled="busy" @click="correct(e)">纠正识别文字</el-button><el-button type="text" :disabled="busy" @click="exclude(e)">排除这条</el-button></div>
        </article>
      </div>
      <div v-if="evidenceTotal" slot="footer" class="history-navigation evidence-navigation">
        <small class="muted">每页 {{ evidenceLimit }} 条</small>
        <el-pagination aria-label="纠错记录翻页" small background :current-page="evidencePage" :page-size="evidenceLimit" :total="evidenceTotal" :pager-count="5" layout="total, prev, pager, next" :disabled="busy" @current-change="showEvidence(evidenceSession, $event)" />
      </div>
    </el-dialog>
    <el-dialog title="记录实际沟通" :visible="dialog === 'feedback'" @close="closeDialog" width="520px"><p class="section-note">{{ noteTarget ? '这条记录会关联本次对话报告。' : '这条记录会保存到所选年龄段。' }}可以写下发生了什么、你怎么回应，以及孩子当时怎么说。</p><el-input type="textarea" v-model="note" :rows="5" :maxlength="1000" show-word-limit placeholder="例如：晚饭后我问孩子要不要聊聊，他说想明天再说，我同意了。" /><span slot="footer"><el-button type="primary" :loading="busy" :disabled="!note.trim()" @click="saveNote">保存</el-button></span></el-dialog>
  </div>
</template>

<script>
import HeaderBar from '@/components/HeaderBar.vue';
import WorkspaceDevicePicker from '@/components/WorkspaceDevicePicker.vue';
import { getWorkspaceDevices } from '@/apis/module/childDeviceWorkspace';
import { deviceSetupLocation, deviceWorkspaceQuery, requestedWorkspaceDevice, sameWorkspaceDevice, selectWorkspaceDevice, workspaceDeviceContext } from '@/utils/deviceWorkspace.mjs';
import { rememberContext } from '@/utils/associationContext.mjs';
import AgeStagePanel from '@/components/AgeStagePanel.vue';
import { requestedAgeStage, rememberAgeStage, ageStagePath } from '@/utils/ageStages.mjs';
import { freezeReport, sameReport } from '@/utils/reportPresentation.mjs';
import DeviceDiagnosticsDialog from '@/components/DeviceDiagnosticsDialog.vue';
import MonitorReportCard from '@/components/MonitorReportCard.vue';
import MonitorConversation from '@/components/MonitorConversation.vue';
import { monitorRequest as request } from '@/apis/module/monitor';

export default {
  name: 'MonitorManagement', components: { 'el-drawer':()=>import('@/components/AccessibleDrawer.vue'), MonitorCalendarReports: () => import('@/components/MonitorCalendarReports.vue'), MonitorOverview: () => import('@/components/MonitorOverview.vue'), MonitorMessageCenter: () => import('@/components/MonitorMessageCenter.vue'), HeaderBar, MonitorReportCard, MonitorConversation, DeviceDiagnosticsDialog, AgeStagePanel, WorkspaceDevicePicker, MonitorSupportPanel: () => import('@/components/MonitorSupportPanel.vue') },
  data: () => ({
    workspaceDevices: [], workspaceDevice: null, familyId: '', family: null, childId: '', child: null, loading: false, busy: false, dialog: '', tab: 'calendar', associationNotice: '', disposed: false, supportSourceReport: '',
    draftRequest:0,settingsVisible:false,overviewDays:7,historyDays:0,overviewRevision:0,unreadCount:null,selectedPlanId:'',selectedReviewPlanId:'',targetReviewId:'',messageType:'',messageKind:'',feedbackTotal:0,workspaceHistoryError:'',
    chatSeed:{},discoveryPeriod:null,workspaceTabs:[{key:'records',label:'陪伴与发现',icon:'el-icon-chat-dot-round'},{key:'plans',label:'陪伴计划',icon:'el-icon-date'},{key:'messages',label:'消息中心',icon:'el-icon-bell'}],
    consentForm: {},
    planForm: { goal: 'EXPRESSION', style: 'GENTLE', days: 7 }, goals: { EXPRESSION: '练习表达感受和需要', FRIENDSHIP: '练习同伴沟通与求助', RESILIENCE: '面对挫折并寻找下一小步', ROUTINE: '一起商量生活习惯' },
    planExamples: { EXPRESSION: '愿意用一句「我觉得……」说说刚才的感受吗？', FRIENDSHIP: '愿意一起练一句「我可以加入吗？」吗？', RESILIENCE: '要不要挑一个最小的步骤，看看能不能从那里开始？', ROUTINE: '要不要挑一件明早想先做的小事？' },
    evidence: [], evidenceSession: '', note: '', noteTarget: null,
    refreshEpoch: 0, familyEpoch: 0, timer: null, diagnosticsVisible:false, diagnosticMac:'',
    reportPage: 1, reportLimit: 5, reportTotal: 0, sessionPage: 1, sessionLimit: 5, sessionTotal: 0, historyLoading: false,
    sessionFilter: 'all', sessionAllTotal: 0, sessionWorkTotal: 0,
    ageStage: 'current', reportReady: false, reportDetailVisible: false, reportDetail: null, reportDetailChildId: '', feedbackPage: 1, feedbackLimit: 5, expandedFeedback: {},
    reportDetailView: 'report', reportDetailScroll: 0, chatSessionId: '', chatHighlightIds: [], evidencePage: 1, evidenceLimit: 5, evidenceTotal: 0, evidenceError: '', evidenceEpoch: 0
  }),
  computed: {
    safetyContactName(){if(!this.child?.safetyContactId)return '未指定';const member=this.guardians.find(m=>String(m.userId)===String(this.child.safetyContactId));return member ? member.username || member.nickname || '已指定家庭成员' : '请重新选择联系人';},
    workspaceSection(){return ['calendar','reports','sessions'].includes(this.tab)?'records':['plans','reviews','feedback'].includes(this.tab)?'plans':['inbox','reminders'].includes(this.tab)?'messages':'overview';},
    firstSetupLink() { return deviceSetupLocation(this.workspaceDevice); },
    canWrite() { return this.child && this.child.role !== 'VIEWER'; },
    canManageCurrent() { return this.canWrite && !this.child?.historical; },
    selectedStageLabel() { return this.child?.ageStages?.find(s => s.key === this.child.selectedAgeStage)?.label || ''; },
    canReadChat() { return !!this.canWrite && this.isTrue(this.child.shareEvidence); },
    chatPermissionMessage() { return !this.canWrite ? '仅获授权的监护成员可查看对话原文。' : !this.isTrue(this.child.shareEvidence) ? '尚未授权展示对话原文，请在授权与隐私中调整并向孩子说明。' : this.reportDetail?.body.restricted ? '本次内容仅指定安全联系人可查看。' : ''; },
    chatAccessKey() { return JSON.stringify([this.child?.role, this.child?.shareEvidence, this.child?.policyVersion, this.child?.safetyContactId, this.reportDetail?.body.restricted]); },
    guardians() { return (this.family?.members || []).filter(m => m.role !== 'VIEWER'); },
    applied() { return !!this.child && Number(this.child.stats.appliedVersion) === Number(this.child.policyVersion); },
    currentPlan() { return (this.child?.plans || []).find(p => p.id === this.child.activePlanId && p.status === 'PUBLISHED' && this.planLabel(p) !== '已到期'); },
    planRows() {
      const other = (this.child?.plans || []).filter(p => p !== this.currentPlan);
      return [
        ...(this.currentPlan ? [this.currentPlan] : []),
        ...other.filter(p => p.status === 'DRAFT'),
        ...other.filter(p => p.status !== 'DRAFT')
      ];
    },
    visibleFeedback() { return this.feedbackTotal?(this.child?.feedback||[]):(this.child?.feedback||[]).slice((this.feedbackPage-1)*this.feedbackLimit,this.feedbackPage*this.feedbackLimit); }
  },
  watch: {
    '$route.query'(query) { if(this.disposed)return;if(!sameWorkspaceDevice(this.workspaceDevice, requestedWorkspaceDevice(this.$store, query)))this.loadFamilies(); },
  },
  async mounted() {
    await this.loadFamilies();
    if (this.disposed) return;
    this.timer = setInterval(() => { if (!document.hidden && this.childId && !this.dialog && !this.busy && !this.historyLoading) this.refreshChild(false); }, 8000);
  },
  beforeDestroy() { this.disposed = true; clearInterval(this.timer); this.refreshEpoch++; this.familyEpoch++; this.evidenceEpoch++; },
  methods: {
    openWorkspace(section) {
      if (section === 'messages') this.openMessageWorkspace();
      else {
        if (section === 'plans') this.selectedPlanId='';
        this.tab = {overview:'calendar',records:'calendar',plans:'plans'}[section] || 'calendar';
      }
      this.refreshChild(false);
    },
    openPlanWorkspace(id){this.selectedPlanId=id||'';this.tab='plans';},
    openPlanReview(plan){this.selectedReviewPlanId=plan.id;this.targetReviewId='';this.tab='reviews';},
    openMessageWorkspace(type) {
      this.messageKind = ['alerts','attention'].includes(type) ? type : '';
      this.messageType = ['REPORT','REVIEW'].includes(type) ? type : '';
      this.tab = this.messageKind ? 'reminders' : 'inbox';
    },
    withRange(path){return this.historyDays?path+'&days='+this.historyDays:path;},
    async changeRange(days){if(this.tab==='overview'){this.overviewDays=days;return;}this.historyDays=days;this.reportPage=1;this.sessionPage=1;await this.refreshChild(true,false);},
    async changeFeedbackPage(page){this.feedbackPage=page;await this.refreshChild();},
    planFromEvidence(seed){if(!this.canManageCurrent)return;this.chatSeed=seed;this.selectedPlanId='';this.reportDetailVisible=false;this.draftRequest=Date.now();this.tab='plans';},
    createSupportFromReport() {if(!this.reportDetail||this.reportDetail.body.restricted)return;this.planFromEvidence({reportId:this.reportDetail.id,date:new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date(this.reportDetail.createdAt))});},
    async openSupportSource(n) {
      const child=this.childId;
      if(n.sourceAgeStage && this.child.selectedAgeStage!==n.sourceAgeStage){
        if(!await this.selectAgeStage(n.sourceAgeStage) || child!==this.childId)return;
      }
      if(n.sourceType==='REPORT')this.openLinkedReport(n.sourceId);
      else if(n.sourceType==='REVIEW'){this.targetReviewId=n.sourceId;this.selectedReviewPlanId=n.planId||'';this.tab='reviews';}
    },
    reportTitle(report) { return report.body.restricted ? '需指定联系人查看的报告' : report.body.schemaVersion === 2 ? '儿童成长支持分析' : '一次对话的成长观察'; },
    reportExcerpt(report) { const body = report.body; return body.restricted ? '本账号仅可查看授权范围内的信息。' : body.observations?.[0]?.title || body.observations?.[0]?.text || '本次不足以形成有依据的观察，可先补充情境。'; },
    reportCoverage(report) { return report.body.coverage ? `依据 ${report.body.coverage.childMessages} 条孩子表达` : '本次资料有限'; },
    openReportDetail(report) { if (this.child?.reports?.some(r => r.id === report.id)) this.showReportDetail(report); },
    async openLinkedReport(id) {
      const child = this.childId, stage = this.ageStage;
      await this.run(async () => {
        const { list } = await request(ageStagePath(`/children/${child}/reports?page=1&limit=1&anchor=${encodeURIComponent(id)}`, stage));
        if (child !== this.childId || stage !== this.ageStage || this.disposed) return;
        const report = list.find(item => item.id === id);
        if (report) this.showReportDetail(report);
        else this.$message.error('关联报告暂不可查看');
      }, '');
    },
    showReportDetail(report) { this.reportReady = this.reportDetailVisible; this.reportDetail = freezeReport(report); this.reportDetailChildId = this.childId; this.reportDetailView = 'report'; this.chatSessionId = ''; this.chatHighlightIds = []; this.reportDetailScroll = 0; this.reportDetailVisible = true; this.$nextTick(() => { if (this.reportDetail?.id === report.id && this.$refs.reportDetailBody) this.$refs.reportDetailBody.scrollTop = 0; }); },
    clearReportDetail() { if (!this.reportDetailVisible) { this.reportReady = false; this.reportDetail = null; this.reportDetailChildId = ''; this.chatSessionId = ''; this.chatHighlightIds = []; this.reportDetailView = 'report'; this.reportDetailScroll = 0; } },
    openConversation(sessionId, ids = []) {
      if (!this.canReadChat) return;
      const fromReport = this.reportDetailChildId === this.childId && this.reportDetail?.sessionId === sessionId;
      if (!fromReport && !this.child.sessions.some(s => s.id === sessionId)) return;
      if (fromReport && this.reportDetail.body.restricted) return;
      if (!fromReport) this.reportDetail = null;
      if (this.reportDetailView === 'report') this.reportDetailScroll = this.$refs.reportDetailBody?.scrollTop || 0;
      this.chatSessionId = sessionId; this.chatHighlightIds = Array.isArray(ids) ? ids.filter(id => typeof id === 'string').slice(0, 10) : [];
      this.reportDetailChildId = this.childId; this.reportDetailView = 'chat'; this.reportDetailVisible = true;
    },
    returnToReport() { if (!this.reportDetail || this.reportDetailChildId !== this.childId) return; this.reportDetailView = 'report'; this.$nextTick(() => { if (this.$refs.reportDetailBody && this.reportDetailView === 'report') this.$refs.reportDetailBody.scrollTop = this.reportDetailScroll; }); },
    resetPresentation() { this.draftRequest=0;this.workspaceHistoryError='';this.feedbackTotal=0;this.settingsVisible=false;this.selectedPlanId='';this.selectedReviewPlanId='';this.targetReviewId='';this.unreadCount=null;this.reportDetailVisible = false; this.clearReportDetail(); this.feedbackPage = 1; this.expandedFeedback = {}; this.sessionFilter = 'all'; this.sessionAllTotal = 0; this.sessionWorkTotal = 0; },
    isTrue(v) { return v === true || v === 1 || v === '1'; },
    date(v) { return v ? new Date(v).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false }) : '—'; },
    stateLabel(v) { return { DRAFT: '待绑定', ACTIVE: '已开启', PAUSED: '已暂停' }[v] || v; },
    roleLabel(v) { return { OWNER: '家庭创建者', GUARDIAN: '监护成员', VIEWER: '只读摘要' }[v] || v; },
    jobLabel(v) { return { IDLE: '等待本人开始', PENDING: '等待分析', RUNNING: '分析中', DONE: '已生成', ERROR: '生成失败，可重试' }[v] || v; },
    planLabel(p) {
      if (p.status === 'PUBLISHED' && new Date(p.expiresAt) < new Date()) return '已到期';
      if (p.status === 'PUBLISHED') return Number(this.child.stats.appliedVersion) === Number(p.version) ? '对话服务已应用' : '已发布，等待对话';
      return { DRAFT: '草稿', ARCHIVED: '历史计划', PAUSED: '已暂停' }[p.status] || p.status;
    },
    closeDialog() { this.dialog = ''; this.evidenceEpoch++; this.evidence = []; this.evidenceTotal = 0; this.evidenceError = ''; this.evidenceSession = ''; this.note = ''; },
    handleDataAction(action) {
      if (!this.canWrite || this.busy) return;
      if (action === 'clear') return this.eraseData(false);
      if (action === 'delete') return this.eraseData(true);
    },
    async run(action, message = '已保存') {
      if (this.busy) return;
      this.busy = true;
      try { await action(); if (message) this.$message.success(message); }
      catch (e) { this.$message.error(e.message || '操作失败'); }
      finally { this.busy = false; }
    },
    chooseWorkspaceDevice(id) {
      const device = this.workspaceDevices.find(item => item.id === id);
      if (!device || device.id === this.workspaceDevice?.id) return;
      return this.$router.replace({ query: deviceWorkspaceQuery(this.$route.query, device) }).catch(() => {});
    },
    async loadFamilies() {
      if (this.disposed) return;
      const epoch = ++this.familyEpoch;
      ++this.refreshEpoch;
      this.resetPresentation();
      this.family = this.child = this.workspaceDevice = null;
      this.familyId = this.childId = '';
      this.loading = true;
      this.historyLoading = this.settingsVisible = this.diagnosticsVisible = false;
      this.associationNotice = '';
      this.closeDialog();
      const wanted = requestedWorkspaceDevice(this.$store, this.$route?.query);
      const active = () => !this.disposed && epoch === this.familyEpoch;
      try {
        const devices = await getWorkspaceDevices();
        if (!active()) return;
        this.workspaceDevices = devices;
        const device = selectWorkspaceDevice(devices, wanted);
        this.workspaceDevice = device;
        if (!device) {
          this.associationNotice = devices.length ? '请选择当前使用的硬件设备。' : '请先在智能体管理中绑定设备。';
          return;
        }
        const context = workspaceDeviceContext(device);
        if (!device.childId) {
          rememberContext(this.$store, context);
          this.associationNotice = '这台设备还未关联孩子，可在设备首次设置中完成。';
          return;
        }
        const family = await request('/families/' + encodeURIComponent(device.familyId));
        if (!active()) return;
        if (!family.children.some(child => child.id === device.childId && child.agentId === device.agentId)) {
          throw new Error('设备的主绑定已变化，请刷新后选择设备。');
        }
        this.family = family;
        this.familyId = family.id;
        rememberContext(this.$store, context);
        await this.selectChild(device.childId);
      } catch (error) {
        if (active()) {
          this.associationNotice = error.message || '设备关联暂时不可用，请刷新后重试。';
          this.workspaceDevices = [];
          this.workspaceDevice = null;
        }
      } finally {
        if (active()) this.loading = false;
      }
    },
    async selectChild(id) { this.chatSeed={};this.discoveryPeriod=null;this.supportSourceReport='';this.ageStage = requestedAgeStage(this.$store,id); ++this.refreshEpoch; this.resetPresentation(); this.childId = id; this.child = null; this.associationNotice = ''; rememberContext(this.$store, { familyId: this.familyId, childId: id, agentId: this.family?.children.find(c => c.id === id)?.agentId || '' }); this.reportPage = 1; this.sessionPage = 1; this.reportTotal = 0; this.sessionTotal = 0; this.tab = 'calendar'; this.closeDialog(); await this.refreshChild(); },
    async selectAgeStage(stage) {
      this.chatSeed={};this.discoveryPeriod=null;
      if(this.busy || !this.child)return false;
      this.ageStage=stage===this.child.currentAgeStage?'current':stage;
      rememberAgeStage(this.$store,this.childId,this.ageStage);
      ++this.refreshEpoch;this.resetPresentation();this.closeDialog();this.reportPage=1;this.sessionPage=1;
      return this.refreshChild(true,false);
    },
    async openCompanionDraft() {
      if (!this.canWrite || this.busy) return;
      const child=this.childId;
      if(this.child.historical)await this.selectAgeStage(this.child.currentAgeStage);
      if(child!==this.childId||!this.canManageCurrent)return;
      if(this.reportDetailVisible && this.reportDetail && !this.reportDetail.body.restricted){this.createSupportFromReport();return;}this.planFromEvidence({});
    },
    async openCurrentPlans() {
      if (!this.canWrite || this.busy) return;
      const child = this.childId;
      if (this.child.historical) await this.selectAgeStage(this.child.currentAgeStage);
      if (child !== this.childId || !this.canManageCurrent) return;
      this.tab = 'plans';
      this.reportDetailVisible = false;
      this.openPlanEditor();
    },
    async refreshChild(showError = true, preserveReport = true) {
      if (!this.childId) return;
      const child = this.childId, epoch = ++this.refreshEpoch, stage = this.ageStage;
      const anchor = preserveReport && this.child?.reports?.[0]?.id;
      const reading = this.reportDetailVisible && this.reportDetailChildId === child ? this.reportDetail?.id : '';
      this.historyLoading = true;
      try {
        const [data, reports, sessions, detail] = await Promise.all([
          request(ageStagePath(`/children/${child}?includeHistory=false`, stage)),
          request(this.withRange(ageStagePath(`/children/${child}/reports?page=${this.reportPage}&limit=${this.reportLimit}${anchor ? `&anchor=${encodeURIComponent(anchor)}` : ''}`, stage))),
          request(this.withRange(ageStagePath(`/children/${child}/sessions?page=${this.sessionPage}&limit=${this.sessionLimit}${this.sessionFilter !== 'all' ? '&filter='+this.sessionFilter : ''}`, stage))),
          reading ? request(ageStagePath(`/children/${child}/reports?page=1&limit=1&anchor=${encodeURIComponent(reading)}`, stage)) : null
        ]);
        if (this.childId !== child || epoch !== this.refreshEpoch) return;
        this.child = { ...data, reports: reports.list.map(freezeReport), sessions: sessions.list };
        if(this.tab!=='feedback')this.feedbackPage = Math.min(this.feedbackPage, Math.max(1, Math.ceil((data.feedback || []).length / this.feedbackLimit)));
        if (reading && this.reportDetailVisible && this.reportDetailChildId === child && this.reportDetail?.id === reading) {
          const fresh = detail.list.find(r => r.id === reading);
          if (fresh && !sameReport(this.reportDetail,fresh)) {
            const scrollTop = this.reportDetailView === 'report' ? this.$refs.reportDetailBody?.scrollTop : this.reportDetailScroll;
            this.reportDetail = freezeReport(fresh);
            this.$nextTick(() => { if (this.reportDetailVisible && this.childId === child && this.reportDetail?.id === reading && this.$refs.reportDetailBody && scrollTop != null) this.$refs.reportDetailBody.scrollTop = scrollTop; });
          } else if (!fresh) { this.reportDetailVisible = false; this.clearReportDetail(); }
        }
        rememberContext(this.$store, { familyId: this.familyId, childId: child, agentId: data.agentId || '' });
        // The API's global Long serializer may return counts as decimal strings.
        this.reportPage = Number(reports.page); this.reportTotal = Number(reports.total);
        this.sessionPage = Number(sessions.page); this.sessionTotal = Number(sessions.total);
        this.sessionAllTotal = Number(sessions.allTotal ?? sessions.total); this.sessionWorkTotal = Number(sessions.workTotal ?? 0);
        this.overviewRevision++;
        await this.loadWorkspaceHistory(child,epoch,stage);
        return true;
      } catch (e) { if (this.childId === child && epoch === this.refreshEpoch) { if (this.tab === 'calendar') this.overviewRevision++; if (showError) this.$message.error(e.message); } }
      finally { if (epoch === this.refreshEpoch) this.historyLoading = false; }
    },
    async loadWorkspaceHistory(child, epoch, stage) {
      if (this.tab !== 'feedback') return;
      try {
        const result = await request('/children/' + encodeURIComponent(child) + '/workspace/feedback?page=' + this.feedbackPage + '&limit=5&ageStage=' + encodeURIComponent(stage));
        if (this.disposed || this.childId !== child || this.refreshEpoch !== epoch) return;
        this.$set(this.child, 'feedback', result.list);
        this.feedbackTotal = Number(result.total);
        this.feedbackPage = Number(result.page);
        this.workspaceHistoryError = '';
      } catch (error) {
        if (!this.disposed && this.childId === child && this.refreshEpoch === epoch) {
          this.$set(this.child, 'feedback', []);
          this.workspaceHistoryError = error.message;
        }
      }
    },
    async changeReportPage(page) { const previous = this.reportPage, child = this.childId; this.reportPage = page; if (await this.refreshChild(true, false)) this.$refs.reportStart?.scrollIntoView({ behavior: 'smooth', block: 'start' }); else if (child === this.childId) this.reportPage = previous; },
    async changeSessionPage(page) { const previous = this.sessionPage, child = this.childId; this.sessionPage = page; if (!await this.refreshChild() && child === this.childId) this.sessionPage = previous; },
    async changeSessionLimit(limit) { const previous = this.sessionLimit, page = this.sessionPage, child = this.childId; this.sessionLimit = limit; this.sessionPage = 1; if (!await this.refreshChild() && child === this.childId) { this.sessionLimit = previous; this.sessionPage = page; } },
    async changeSessionFilter(filter) {
      const previous = this.sessionFilter, page = this.sessionPage, child = this.childId, stage = this.ageStage;
      this.sessionFilter = filter; this.sessionPage = 1;
      if (!await this.refreshChild() && child === this.childId && stage === this.ageStage) { this.sessionFilter = previous; this.sessionPage = page; }
    },
    async afterChange() { const f = await request(`/families/${this.familyId}`); this.family = f; await this.refreshChild(); },
    openConsent() { this.consentForm = { enabled:this.child.state==='ACTIVE',shareEvidence:this.isTrue(this.child.shareEvidence),growthAttention:this.isTrue(this.child.consentScope?.growthAttention),retentionDays:this.child.retentionDays,safetyContactId:this.child.safetyContactId||this.guardians[0]?.userId };this.dialog='consent'; },
    async saveConsent() {
      if(this.busy)return;
      const child=this.childId,scope=this.child.consentScope||{},form={...this.consentForm};
      const confirmation=form.enabled&&(this.child.state!=='ACTIVE'||!this.isTrue(this.child.cloudConsent)||!this.isTrue(scope.cloud)||!this.isTrue(scope.childNotice)
        ||(this.child.currentAgeStage==='3-5'&&!this.isTrue(scope.coUse))
        ||(form.shareEvidence&&!this.isTrue(this.child.shareEvidence))
        ||(form.growthAttention&&!this.isTrue(scope.growthAttention))
        ||Number(form.retentionDays)>Number(this.child.retentionDays)||String(form.safetyContactId)!==String(this.child.safetyContactId));
      if(confirmation){
        try{await this.$confirm(`启用后，必要音频和文本将交由已配置的语音、对话及分析服务处理，按所选范围向监护成员展示，并保留${form.retentionDays}天。${form.growthAttention ? '情绪、学习困难或主动求助信号可向指定监护人生成站内提醒。' : ''}请先向孩子说明。3—5岁须由监护人共同使用。孩子仍可暂停记录。`,'确认启用与分享范围',{confirmButtonText:'同意并保存',cancelButtonText:'取消',type:'info'});}
        catch{return;}
        if(child!==this.childId||this.dialog!=='consent')return;form.confirmed=true;
      }
      await this.run(async()=>{await request(`/children/${child}/consent`,'PUT',form);if(child!==this.childId)return;this.closeDialog();await this.afterChange();},'设置已保存');
    },
    openPlanEditor() {
      if (!this.canManageCurrent || this.busy) return;
      this.planForm = { goal: 'EXPRESSION', style: 'GENTLE', days: 7 };
      this.dialog = 'plan';
    },
    savePlan() {
      if (this.dialog !== 'plan' || !this.canManageCurrent) return;
      const child = this.childId;
      return this.run(async () => {
        await request(`/children/${child}/plans`, 'POST', { ...this.planForm });
        if (child !== this.childId || this.dialog !== 'plan') return;
        this.closeDialog();
        await this.refreshChild();
      }, '草稿已保存，发布后生效');
    },
    publish(id) { this.run(async () => { const plan=(this.child.plans||[]).find(p=>p.id===id);await request(`/children/${this.childId}/plans/${id}/publish`,'POST',plan?.revision?{expectedRevision:plan.revision}:{}); await this.refreshChild(); }, '计划已发布，等待下一轮对话应用'); },
    pausePlan() { this.run(async () => { await request(`/children/${this.childId}/plans/pause`,'POST'); await this.refreshChild(); }); },
    generate(id) { this.run(async () => { await request(`/children/${this.childId}/sessions/${id}/report`,'POST'); await this.refreshChild(); }, '已加入分析队列'); },
    async fetchEvidence(id, page = 1, anchor = '') {
      const child = this.childId, epoch = ++this.evidenceEpoch;
      try {
        const data = await request(`/children/${encodeURIComponent(child)}/sessions/${encodeURIComponent(id)}/messages?page=${page}&limit=${this.evidenceLimit}${anchor ? '&anchor=' + encodeURIComponent(anchor) : ''}`);
        if (this.disposed || this.childId !== child || this.evidenceEpoch !== epoch) return false;
        this.evidence = data.list; this.evidenceTotal = Number(data.total); this.evidencePage = Number(data.page); this.evidenceSession = id; this.evidenceError = ''; return true;
      } catch (error) { if (this.childId === child && this.evidenceEpoch === epoch) { this.evidence = []; this.evidenceTotal = 0; this.evidenceError = error.message; } throw error; }
    },
    async showEvidence(id, page = 1, anchor = '') {
      await this.run(async () => {
        if (!await this.fetchEvidence(id, page, anchor)) return;
        this.dialog = 'evidence';
        await this.$nextTick();
        if (this.dialog === 'evidence' && this.$refs.evidenceList) this.$refs.evidenceList.scrollTop = 0;
      }, '');
    },
    async correct(event) { const child = this.childId, session = this.evidenceSession; try { const { value } = await this.$prompt('请填写识别文字的修订内容；这会标注为监护人修订。','纠正识别',{ inputType: 'textarea', inputValue: event.correction || event.content }); if (this.childId !== child || this.evidenceSession !== session) return; await this.run(async () => { await request(`/children/${child}/events/${event.id}`,'PUT',{ correction: value }); if (this.childId !== child || this.evidenceSession !== session) return; await this.fetchEvidence(session, this.evidencePage); await this.refreshChild(); }); } catch (_) { /* cancelled */ } },
    exclude(event) { const child = this.childId, session = this.evidenceSession; this.run(async () => { await request(`/children/${child}/events/${event.id}`,'PUT',{ excluded: true }); if (this.childId !== child || this.evidenceSession !== session) return; await this.fetchEvidence(session, this.evidencePage); await this.refreshChild(); }); },
    openFeedback(id) { this.note = ''; this.noteTarget = id; this.dialog = 'feedback'; },
    saveNote() { this.run(async () => { await request(`/children/${this.childId}/feedback`,'POST',{ reportId: this.noteTarget, content: this.note, ageStage: this.ageStage }); this.closeDialog(); await this.refreshChild(); }); },
    async eraseData(profile) { try { await this.$confirm(profile ? '将删除档案、学习资料、宠物资料和全部观察记录，家庭共享书籍保留。专用智能体会保留保护状态，不能转交其他孩子。此操作无法撤销。' : '将清除观察会话、报告、站内提醒、反馈、观察计划及其回访，并暂停观察。独立的学习资料、成长记忆和宠物提醒保留。此操作无法撤销。','确认清除',{ type: 'warning' }); await this.run(async () => { await request(`/children/${this.childId}${profile ? '' : '/data'}`,'DELETE'); if (profile) await this.loadFamilies(); else await this.afterChange(); }); } catch (_) { /* cancelled */ } },
  }
};
</script>

<style src="@/assets/monitor-companion-plans.css"></style>
<style scoped>
.message-workspace-toolbar .workspace-navigation button.active{background:#28533f;color:#fffef7}
.message-workspace-toolbar .workspace-navigation button.active .nav-count{background:#f8e5c7;color:#694415}
.monitor-page>>>.monitor-evidence-dialog{display:flex;flex-direction:column;max-height:92vh;max-height:92dvh;margin-bottom:0}
.monitor-page>>>.monitor-evidence-dialog .el-dialog__header,.monitor-page>>>.monitor-evidence-dialog .el-dialog__footer{flex:none}
.monitor-page>>>.monitor-evidence-dialog .el-dialog__body{display:flex;flex-direction:column;min-height:0;padding:12px 18px}
.monitor-page>>>.monitor-evidence-dialog .el-dialog__footer{padding:10px 18px}
.evidence-note{margin:0 0 6px}.evidence-list{min-height:0;overflow-y:auto;overscroll-behavior:contain}
.evidence-navigation{display:flex;align-items:center;justify-content:space-between;gap:6px 12px;flex-wrap:wrap}
.evidence-list .evidence-row{padding:8px 0}.evidence-row .pre-wrap{margin:5px 0;line-height:1.65}
.evidence-row .el-button--text{padding:6px 0}
.status-link{border:0;background:transparent;color:inherit;cursor:pointer;font:inherit;padding:0}.status-link:hover,.status-link:focus-visible{color:#4167b2}.attention-group .record-row h4{margin:0}.attention-group>summary{cursor:pointer;font-weight:600}
.session-filter{display:flex;align-items:center;flex-wrap:wrap;gap:8px 12px;margin:12px 0}.plan-example{background:#f5f8ff;border-radius:6px;padding:9px 12px;color:#506786;font-size:13px;line-height:1.8}.plan-example strong{margin-right:5px}
.historical-stage-note{padding:10px 14px;background:#f6f8fe;border:1px solid #e0e7f5;border-radius:7px;font-size:12px;color:#637a9d;line-height:1.8}.report-opening{padding:24px;color:#7a8ca8;font-size:14px}.add-child-entry{font-size:12px;margin:4px 0 8px}

.monitor-page{--monitor-accent:#4f6bff;--monitor-ink:#25354d;--monitor-muted:#718098;--monitor-line:#e6ebf3;min-height:100vh;background:#f5f7fb;color:var(--monitor-ink);font-size:14px}
.monitor-main{box-sizing:border-box;max-width:1600px;width:100%;margin:0 auto;padding:24px 24px 48px;text-align:left}
.monitor-heading{display:flex;align-items:center;gap:22px;flex-wrap:wrap;margin:0 0 24px}
h1{font-size:26px;margin:0;line-height:1.4}h2{font-size:20px;margin:0}h3{font-size:18px;margin:0}h4{font-size:15px;margin:0}
.monitor-heading p{margin:0;color:#68778f;font-size:14px}
.workspace{display:grid;grid-template-columns:240px minmax(0,1fr);gap:20px;align-items:start}
.children-panel,.child-workspace{box-sizing:border-box;min-width:0;border:1px solid var(--monitor-line);border-radius:10px;background:#fff}
.children-panel{padding:18px 16px}.child-workspace{padding:18px 24px;min-height:480px}
.family-block{padding:0 4px 18px;margin-bottom:16px;border-bottom:1px solid var(--monitor-line)}
.sidebar-label{display:block;font-weight:600;margin-bottom:12px}.family-picker{width:100%}
.family-links{display:flex;gap:20px;margin-top:10px}.family-links .el-button{margin:0;padding:8px 0;font-size:13px}
.panel-heading,.section-heading{display:flex;align-items:center;justify-content:space-between;gap:14px;flex-wrap:wrap}
.sidebar-heading{padding:0 6px;margin-bottom:8px}.sidebar-heading strong{font-size:14px}.sidebar-heading .el-button{padding:8px 0;font-size:13px}
.children-list{display:block;padding:0;margin:0}.child-card{display:block;width:100%;box-sizing:border-box;margin:4px 0;padding:12px 12px 12px 14px;border:0;border-left:3px solid transparent;border-radius:4px;background:transparent;color:inherit;text-align:left;font:inherit;cursor:pointer}
.child-card:hover{background:#f7f9fd}.child-card.selected{background:#edf2ff;border-left-color:var(--monitor-accent)}
.child-card strong,.child-card small{display:block;overflow-wrap:anywhere}.child-card strong{font-size:14px;line-height:1.6}.child-card small{margin-top:5px;color:var(--monitor-muted);font-size:12px;line-height:1.6}
.child-card:disabled{cursor:default;opacity:.65}.sidebar-links{display:flex;flex-direction:column;gap:4px;border-top:1px solid var(--monitor-line);margin-top:20px;padding-top:16px}
.side-link{display:flex;align-items:center;gap:12px;width:100%;border:0;border-radius:6px;background:transparent;text-align:left;padding:12px 8px;color:#374863;font:inherit;cursor:pointer}
.side-link:hover{background:#f5f7fc;color:var(--monitor-accent)}.side-link i{font-size:18px}.sidebar-hint{margin:16px 6px 0}
.child-heading{display:flex;align-items:center;justify-content:space-between;gap:16px;flex-wrap:wrap}
.child-identity{display:flex;align-items:center;gap:14px;flex-wrap:wrap;min-width:0}.child-identity h2{overflow-wrap:anywhere;line-height:1.5}.child-age{font-size:13px;color:#63748f}
.child-actions{display:flex;align-items:center;gap:12px;flex-wrap:wrap}.child-actions .el-button{margin:0}.child-actions>.el-button--text,.child-actions .el-dropdown>.el-button--text{color:#60718b}
.status-strip{display:flex;align-items:center;flex-wrap:wrap;gap:10px 0;margin-top:12px;padding:10px 0 0;border-top:1px solid var(--monitor-line);font-size:13px}
.status-item{display:inline-flex;align-items:center;gap:8px;padding:0 18px;border-right:1px solid #dbe3ef;line-height:18px}.status-item:first-child{padding-left:0}.status-item:last-child{border-right:0}.status-item strong{font-weight:600;color:var(--monitor-accent)}
.workspace-note{margin:8px 0 12px;color:#7c899e;font-size:12px;line-height:1.7}
.section-heading{margin:0 0 14px}.section-title{display:flex;align-items:center;gap:12px;flex-wrap:wrap}.section-note{color:#6c7c94;font-size:13px;line-height:1.8;margin:0 0 14px}
.muted{color:var(--monitor-muted);font-size:13px;line-height:1.7}.fine{font-size:12px}.pre-wrap{white-space:pre-wrap;overflow-wrap:anywhere}
.history-navigation{scroll-margin-top:20px}.session-navigation{display:flex;justify-content:flex-end;margin:16px 0 0}
.history-navigation>>>.el-pagination{display:flex;align-items:center;flex-wrap:wrap;gap:4px;padding:0;white-space:normal}.history-navigation>>>.el-pagination__sizes{margin-right:0}
.record-row{padding:14px 0;border-top:1px solid var(--monitor-line);line-height:1.8;overflow-wrap:anywhere}.record-row p{margin:8px 0}.record-row h4{line-height:1.6}.record-meta{display:flex;align-items:center;gap:12px;flex-wrap:wrap;font-size:13px;color:#74829a}.record-label{display:inline-block;padding:2px 8px;background:#f0f4fc;color:#60779c;border-radius:4px;font-size:12px;font-weight:400}
.feedback-layout{display:grid;grid-template-columns:minmax(0,1fr) 286px;gap:24px}.feedback-column{min-width:0}.feedback-row .record-meta{margin-bottom:12px}.feedback-row p{margin:0}.feedback-row:last-child{border-bottom:1px solid var(--monitor-line)}
.device-panel{box-sizing:border-box;min-width:0;align-self:start;border:1px solid var(--monitor-line);border-radius:8px;background:#fff;overflow:hidden}.device-panel>h3{padding:17px 18px;background:#f8faff;font-size:16px;border-bottom:1px solid var(--monitor-line)}
.device-section{padding:18px}.device-section p{margin:10px 0 8px}.device-list{list-style:none;margin:0;padding:0}.device-list li+li{margin-top:10px}.device-list code{font-family:Consolas,monospace;font-size:13px;overflow-wrap:anywhere;color:#2e405c}
.consent-records{border-top:1px solid var(--monitor-line);margin:0 18px;padding-top:16px}.consent-records>summary{font-size:14px}.consent-record{padding:12px 0;border-bottom:1px solid #edf1f7;font-size:12px;color:#74829a}.consent-record time,.consent-record span{display:block;line-height:1.8}.latest-consent{margin:10px 18px 0;font-size:12px}.device-note{margin:38px 18px 18px;line-height:1.8}

summary{display:flex;align-items:center;justify-content:space-between;gap:12px;list-style:none;cursor:pointer;font-size:15px;font-weight:600;color:#344863;line-height:1.6}summary::-webkit-details-marker{display:none}summary small{font-weight:400;margin-left:8px}.disclosure-toggle{display:flex;align-items:center;gap:8px;font-size:12px;font-weight:400;color:#71839d;flex-shrink:0}.when-open{display:none}details[open]>summary .when-open{display:inline}details[open]>summary .when-closed{display:none}details[open]>summary .el-icon-arrow-down{transform:rotate(180deg)}

.plan-form .el-select{width:100%}.plan-form .el-input-number{width:150px;max-width:90%}.plan-form>>>.el-form-item__label{padding-bottom:6px;font-size:13px}
.plan-list th:first-child{width:30%}.plan-list th:last-child:not(:first-child){width:108px}
.plan-list .current-plan{background:#f5f8ff}.plan-list .record-label{margin:0 5px 4px 0}
.plan-list .el-tag{height:auto;white-space:normal;line-height:1.6}.plan-expiry,.plan-row-example{display:block;margin:4px 0 0;color:#637792;font-size:12px}
.plan-row-example span{font-weight:600}.plan-mobile-label{display:none}
.safety-notice{border:1px solid #f2e7d1;border-radius:7px;background:#fffbf3!important;color:#906c29!important;margin-bottom:14px}.alert-row.urgent{padding:18px;border:1px solid #f2d9d5;border-left:3px solid #da7b6e;border-radius:7px;background:#fffafa;margin:16px 0}.alert-row p{font-size:14px}.handling-note{background:#f7f9fc;padding:12px;border-radius:6px}.row-actions{display:flex;gap:10px;flex-wrap:wrap}.row-actions .el-button{margin:0}
.empty-card{padding:60px 24px;text-align:center;border:1px solid var(--monitor-line);border-radius:10px;background:#fff;color:#71839b}.empty-card>i{font-size:28px;color:#9baed8}.empty-card h2,.empty-card h3{margin:12px 0 8px;color:#3a4d6a}.empty-card p{font-size:14px;line-height:1.8}.empty-card.small{border:0;border-radius:7px;background:#f9fafc;padding:32px 16px;margin:12px 0}.empty-card.small p{font-size:13px}.empty-actions{display:flex;gap:12px;justify-content:center;flex-wrap:wrap;margin:24px 0}.empty-actions .el-button{margin:0}
.wide{width:100%;margin:8px 0!important}.consent-checks{display:flex;flex-direction:column;gap:16px;margin:22px 0}.consent-checks .el-checkbox{margin-left:0;white-space:normal}.invite-form{display:grid;gap:14px;margin-top:24px}.evidence-row{border-bottom:1px solid var(--monitor-line);padding:16px 0}.correction{background:#fff8eb;padding:10px;border-radius:6px}.data-menu-note{box-sizing:border-box;width:260px;padding:8px 18px 12px;font-size:12px;color:#7a879d;line-height:1.8;white-space:normal;list-style:none;border-bottom:1px solid var(--monitor-line);margin-bottom:5px}.delete-profile{color:#cf6262}
.side-link:focus-visible,.child-card:focus-visible,summary:focus-visible{outline:2px solid #8598ff;outline-offset:2px}
.monitor-page>>>.el-button{border-radius:11px;font-weight:400}.monitor-page>>>.el-button--primary:not(.is-disabled){background:#6960d8;border-color:#6960d8}.monitor-page>>>.el-button--primary.is-plain:not(.is-disabled){background:#f2f5ff;color:#4f6bff;border-color:#cdd6ff}.monitor-page>>>.el-button--primary:not(.is-disabled):hover{background:#584fc3;border-color:#584fc3;color:#fff}.monitor-page>>>.el-button--text:not(.is-disabled){color:#6255bc}.monitor-page>>>.el-input__inner{border-color:#dce3ed;border-radius:6px}.monitor-page>>>.el-tag{border-radius:4px}.monitor-page>>>.el-tag--success{background:#ecf8f1;border-color:#d9efe3;color:#37886b}
.work-tabs>>>.el-tabs__header{margin-bottom:16px}.work-tabs>>>.el-tabs__item{font-size:14px;padding:0 20px;height:42px;line-height:42px;color:#485b76}.work-tabs>>>.el-tabs__item.is-active{color:#4f6bff;font-weight:600}.work-tabs>>>.el-tabs__active-bar{background:#4f6bff}.work-tabs>>>.el-tabs__nav-wrap::after{height:1px;background:#e6ebf3}.work-tabs>>>.el-tabs__content{overflow:visible}.work-tabs>>>.el-table th{font-size:12px;background:#fafbfd}.work-tabs>>>.el-table td{font-size:13px}.work-tabs>>>.el-pagination.is-background .el-pager li:not(.disabled).active{background:#4f6bff}
.reminder-tabs>>>.el-tabs__item{font-size:13px;height:36px;line-height:36px}
@media(max-width:600px){.report-list.plan-list tr{grid-template-columns:minmax(0,1fr) minmax(0,1fr)}.plan-mobile-label{display:block;margin-bottom:3px;color:#637792;font-size:12px}}
.monitor-page>>>.el-dialog{border-radius:10px;text-align:left}.monitor-page>>>.el-dialog__header{border-bottom:1px solid #e9edf4;padding:20px}.monitor-page>>>.el-dialog__title{font-size:18px;color:#2c3d57}.monitor-page>>>.el-dialog__body{line-height:1.7;overflow-wrap:anywhere}.monitor-page>>>.el-dialog__footer{padding:16px 20px;border-top:1px solid #edf0f6}.monitor-page>>>.el-dialog .el-select{max-width:100%}
.monitor-page>>>.header{min-width:0}
.report-caption{display:flex;align-items:center;gap:8px;min-width:0}.report-caption>.report-title{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:100%}.report-caption>.el-tag{flex-shrink:0}.report-main>.report-row-meta{margin:6px 0 0;line-height:1.7}
@media(max-width:760px){.workspace>.children-panel{grid-template-areas:'family child-heading' 'family children' 'association association' 'links links'}.children-panel>>>.association-panel{grid-area:association;margin-top:8px}}
.report-list-wrap{border:1px solid var(--monitor-line);border-radius:8px;overflow:hidden}.report-list{width:100%;border-collapse:collapse;table-layout:fixed;font-size:13px;line-height:1.6}.report-list th{padding:10px 14px;background:#f8faff;color:#74829a;font-size:12px;font-weight:500;text-align:left}.report-list td{padding:11px 14px;border-top:1px solid #edf0f7;vertical-align:middle}.report-list .report-state{width:105px}.report-list .report-time{width:142px;font-size:12px;color:#74829a}.report-list .report-operation{width:78px}.report-list tr:hover,.report-list .selected-report{background:#fafbff}.report-title{border:0;padding:0;background:transparent;text-align:left;font:inherit;font-size:14px;font-weight:600;color:#2b405f;cursor:pointer}.report-title:hover{color:#4f6bff}.report-excerpt{margin:4px 0;color:#5e718e;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}.report-row-meta{font-size:12px;color:#8492a8;margin-right:8px}.report-main>.el-tag{margin-right:4px}.report-operation .el-button{padding:6px 0;font-size:12px}.report-title:focus-visible{outline:2px solid #8598ff;outline-offset:3px}.report-pagination,.feedback-pagination{display:flex;justify-content:flex-end;margin-top:14px}.history-group{margin:16px 0;border-top:1px solid var(--monitor-line);padding-top:14px}.history-group>summary{margin-bottom:8px;font-size:14px}.feedback-preview{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}.feedback-row>.el-button--text{padding:6px 0}.alert-row .record-meta{font-size:12px}.monitor-report-drawer{text-align:left;color:#25354d}.monitor-report-drawer>>>.el-drawer{max-width:100vw}.monitor-report-drawer>>>.el-drawer__header{padding:20px 24px;margin:0;border-bottom:1px solid #e6ebf3;font-size:18px;font-weight:600;color:#25354d}.monitor-report-drawer>>>.el-drawer__body{display:flex;flex-direction:column;min-height:0;overflow:hidden}.report-detail-body{flex:1;min-height:0;overflow-y:auto;overscroll-behavior:contain;padding:22px 26px}.report-detail-actions{display:flex;justify-content:flex-end;align-items:center;flex-wrap:wrap;gap:10px;padding:14px 24px;border-top:1px solid #e6ebf3;background:#fff}.report-detail-actions .el-button{margin:0;border-radius:6px}.report-detail-actions .el-button--primary{background:#6960d8;border-color:#6960d8}
@media(max-width:1000px){.report-list .report-state{width:88px}.report-list .report-time{width:118px}.report-list th,.report-list td{padding-left:10px;padding-right:10px}}
@media(max-width:600px){.report-list thead{display:none}.report-list,.report-list tbody,.report-list tr,.report-list td{display:block;width:auto}.report-list tr{display:grid;grid-template-columns:minmax(0,1fr) auto;padding:14px;gap:8px 10px}.report-list tr+tr{border-top:1px solid #edf0f7}.report-list td{padding:0;border:0}.report-list .report-main{grid-column:1/-1}.report-list .report-state,.report-list .report-time,.report-list .report-operation{width:auto}.report-list .report-time{text-align:right}.report-list .report-operation{grid-column:1/-1}.report-row-meta{display:block;margin:4px 0}.report-pagination,.feedback-pagination{justify-content:flex-start}.report-detail-body{padding:18px}.report-detail-actions{padding:12px 16px;justify-content:flex-start;gap:8px}.report-detail-actions .el-button{padding:9px 10px;font-size:12px}.monitor-report-drawer>>>.el-drawer__header{padding:18px}}
@media(max-width:1280px){.child-workspace{padding:20px}.feedback-layout{grid-template-columns:minmax(0,1fr) 260px;gap:20px}}
@media(max-width:1100px){.workspace{grid-template-columns:210px minmax(0,1fr);gap:16px}.feedback-layout{grid-template-columns:minmax(0,1fr)}.device-panel{max-width:none}.device-note{margin-top:22px}.monitor-page>>>.header{height:auto!important}.monitor-page>>>.header-container{flex-wrap:wrap;padding:10px 0 6px;row-gap:6px}.monitor-page>>>.header-left{order:1}.monitor-page>>>.header-right{order:2}.monitor-page>>>.header-center{order:3;width:100%;height:46px;overflow-x:auto;box-sizing:border-box;gap:8px}.monitor-page>>>.equipment-management{font-size:13px;padding:8px 12px;min-width:0}}
@media(max-width:760px){.monitor-main{padding:18px 12px 32px}.monitor-heading{gap:8px 16px;margin-bottom:16px}.monitor-heading h1{font-size:23px}.monitor-heading p{font-size:12px}.workspace{grid-template-columns:minmax(0,1fr);gap:14px}.children-panel{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);grid-template-areas:'family child-heading' 'family children' 'links links';gap:4px 14px;padding:14px}.family-block{grid-area:family;margin:0;padding:0;border:0}.sidebar-label{font-size:13px;margin-bottom:8px}.family-links{gap:14px;margin-top:4px}.family-links .el-button{font-size:12px}.sidebar-heading{grid-area:child-heading;padding:0;margin:0}.sidebar-heading strong{font-size:13px}.sidebar-heading .el-button{font-size:12px}.children-list{grid-area:children;max-height:145px;overflow-y:auto}.child-card{margin:0;padding:8px}.child-card strong{font-size:12px}.child-card small{font-size:11px;margin-top:3px}.sidebar-links{grid-area:links;flex-direction:row;gap:14px;flex-wrap:wrap;margin:8px 0 0;padding:8px 0 0}.side-link{width:auto;font-size:12px;padding:5px 0;gap:7px}.side-link i{font-size:15px}.sidebar-hint{grid-column:1/-1;margin:6px 0 0;font-size:11px}.child-workspace{padding:16px;min-height:0}.child-heading{gap:12px}.child-identity{gap:8px 12px}.child-identity h2{font-size:18px}.child-age{font-size:12px}.child-actions{gap:12px}.status-strip{margin-top:14px;padding-top:12px;gap:10px 0;font-size:12px}.status-item{padding:0 12px}.status-item:last-child{border-right:0;padding:0;width:100%;line-height:1.7}.status-item:nth-last-child(2){border-right:0}.workspace-note{font-size:11px;margin:9px 0 14px}.section-heading{gap:12px}.section-title{gap:8px}.section-title h3{font-size:16px}.section-title .muted{font-size:12px}.history-navigation{row-gap:12px}.record-row{padding:16px 0}.record-meta{font-size:12px;gap:8px}.record-row p{font-size:13px}.feedback-layout{gap:20px}.feedback-column>.section-heading{align-items:flex-start}.feedback-column>.section-heading>.el-button{font-size:12px;padding:9px 10px}.device-panel>h3{font-size:15px}.section-note{font-size:12px}.session-navigation{justify-content:flex-start}.work-tabs>>>.el-tabs__item{padding:0 10px;font-size:14px}.work-tabs>>>.el-tabs__header{margin-bottom:18px}.monitor-page>>>.header{padding:0 12px}.monitor-page>>>.header-center{gap:0;justify-content:space-between}.monitor-page>>>.equipment-management{font-size:12px;padding:8px 7px;gap:0}.monitor-page>>>.equipment-management>img,.monitor-page>>>.equipment-management>i{display:none}.monitor-page>>>.el-dialog{width:94%!important}.monitor-page>>>.el-dialog__body{padding:18px}.monitor-page>>>.el-checkbox__label{white-space:normal;vertical-align:top;line-height:1.6}.monitor-page>>>.el-dialog .el-date-editor{max-width:100%}}
.report-reader-toolbar{display:flex;align-items:center;justify-content:space-between;gap:18px;min-width:0;padding-right:12px}.report-reader-toolbar>span{font-size:18px;font-weight:600;color:#24354c}.report-reader-toolbar .el-button{font-size:12px;font-weight:400;color:#4869cd;border-color:#cad5ee;border-radius:4px}.monitor-report-drawer>>>.el-drawer__header{padding:14px 20px}.report-detail-body{overflow:hidden;padding:0}.report-detail-actions{padding:12px 20px;gap:8px}.report-detail-actions .el-button{font-size:12px;border-radius:4px}.report-opening{padding:24px;color:#778396}
@media(max-width:700px){.report-reader-toolbar{gap:8px;padding-right:4px}.report-reader-toolbar>span{font-size:16px}.report-reader-toolbar .el-button{padding:7px 8px;font-size:11px}.monitor-report-drawer>>>.el-drawer__header{padding:12px}.report-detail-body{padding:0}.report-detail-actions{padding:9px 12px;gap:6px}}
</style>

<style src="../assets/monitor-workspace.css"></style>
