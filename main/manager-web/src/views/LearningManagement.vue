<template>
  <div class="learning-page"><HeaderBar />
    <main class="learning-main">
      <aside class="learning-sidebar" aria-label="学习中心导航">
        <h1>学习中心</h1>
        <div class="learner-selector">
          <div class="learner-device">
            <WorkspaceDevicePicker input-id="learning-device" :items="workspaceDevices" :device="workspaceDevice"
              :loading="loading || busy" @select="chooseWorkspaceDevice" />
            <strong v-if="selectedChild">{{ selectedChild.nickname }}</strong>
            <small v-if="profile">{{ gradeLabel(profile.grade) }} · {{ profile.semester }}学期</small>
          </div>
        </div>
        <nav class="learning-navigation"><button v-for="item in learningNavigation" :key="item.id" type="button" :class="{selected:tab===item.id}" :aria-current="tab===item.id?'page':null" @click="navigate(item.id)"><span :class="'nav-icon nav-'+item.id" aria-hidden="true"><i :class="item.icon" /></span>{{ item.label }}</button></nav>
        <div class="parent-navigation"><p>家长管理</p><button type="button" :class="{selected:tab==='plans'}" :aria-current="tab==='plans'?'page':null" @click="navigate('plans')"><i class="el-icon-date" /> 学习计划</button><button type="button" :class="{selected:tab==='manage'}" :aria-current="tab==='manage'?'page':null" @click="navigate('manage')"><i class="el-icon-setting" /> 内容与设置</button></div>
        <details v-if="childId" class="sidebar-stage"><summary>成长档案 <span>{{ workspace.historical ? '历史回看' : '当前阶段' }}</span></summary><AgeStagePanel :child-id="childId" :child-name="selectedChild ? selectedChild.nickname : ''" :stages="workspace.ageStages" :selected="workspace.selectedAgeStage" :current="workspace.currentAgeStage" :writable="writableFamily" :disabled="busy || loading" compact-help @change="selectAgeStage" @saved="refresh" /></details>
        <button class="sidebar-device" type="button" @click="openManagement('settings')"><i class="el-icon-connection" /> 设备与绑定 <i class="el-icon-arrow-right" /></button>
      </aside>
      <div class="learning-content">
        <header class="learning-page-heading"><div><p class="learning-date">{{ learningDate }}</p><div class="learning-title"><span v-if="tab==='home'" class="greeting-sun" aria-hidden="true">☀</span><h2>{{ pageTitle }}</h2></div><p>{{ pageDescription }}</p></div><div class="heading-actions"><el-button v-if="childId && writable" size="small" icon="el-icon-setting" @click="openProfile">学习设置</el-button><el-button size="small" icon="el-icon-refresh" circle aria-label="刷新学习中心" :loading="loading" @click="initialize" /></div></header>
        <p v-if="associationNotice" class="section-note" role="status">{{ associationNotice }}</p>
        <section class="learning-workspace" :class="{'is-home':tab==='home'}" v-loading="loading">
          <p class="setup-note" v-if="childId && !enabled">请在学习设置中选择年级、教材信息和记录保留期限后开启学习。</p>
          <p v-if="workspace.historical" class="historical-stage-note">正在查看 {{ selectedStageLabel }} 的已保存资料。新课程、计划和复习请切回当前年龄段；历史作答仍可核对。</p>
          <div v-if="!childId" class="empty-state">
            <i class="el-icon-connection" aria-hidden="true" />
            <p>{{ workspaceDevice ? '完成设备首次设置后，即可查看这个孩子的学习内容。' : '选择设备后查看它关联的孩子。' }}</p>
            <router-link v-if="workspaceDevice && workspaceDevice.owner" :to="firstSetupLink">前往设备首次设置</router-link>
            <router-link v-else-if="!workspaceDevices.length" to="/home">前往智能体管理</router-link>
          </div>
          <div v-else class="learning-sections">
            <LearningHome v-if="tab==='home'" :workspace="workspace" :recent-book="recentBook" :can-study="canStudy" :can-open-book="canOpenBook" :writable="writable" :can-configure="writableFamily" :historical="!!workspace.historical" :busy="busy" @start="startToday" @rebuild="rebuildToday" @navigate="navigate" @settings="childId ? openProfile() : openManagement('settings')" @shelf="openMallShelf()" @read="openMallShelf" @review="openReview" @lookup="quickLookup" />
            <section v-show="tab==='dictionary'" class="learning-section section-dictionary" aria-label="字词探索">
              <DictionaryBooks ref="dictionaryBooks" :entry="entry" :target="dictionaryTarget" :status="dictionaryStatus" :message="dictionaryMessage" :audio-state="audioState" :active="tab==='dictionary'" :context-key="childId+':'+ageStage" :can-save="canStudy && writable" @lookup="lookupBookWord" @clear="dictionaryClosed" @save="saveWord" @practice="practiceWord" @plan="planWord" @target="dictionaryTarget=$event" @activity="recordDictionaryActivity" @audio="playPronunciation" @reading="changeReading" @stop-audio="stopAudio">
                <template #audio><audio v-if="audioUrl" ref="audio" :src="audioUrl" controls class="audio-player" @timeupdate="updateAudioPosition" @seeked="updateAudioPosition" @play="updateAudioPosition" @pause="updateAudioPosition" @ended="updateAudioPosition" /></template>
              </DictionaryBooks>
              <p v-if="dictionaryActivityNotice" class="fine" role="status">{{ dictionaryActivityNotice }}</p>
            </section>
            <section v-show="tab==='courses'" class="learning-section section-courses" aria-label="课程乐园">
              <template v-if="profile">
                <p v-if="workspace.historical" class="section-note course-history-note">正在查看历史年龄段。可查看该阶段的计划记录，开始练习前请切回当前年龄段。</p>
                <section v-else class="course-overview" aria-labelledby="course-focus-title">
                  <div class="course-focus">
                    <p class="course-eyebrow">{{ currentPlan ? (currentPlan.nextLessonId ? '下一节课' : '当前计划') : (focusLessonId ? '继续练习' : '课程安排') }}</p>
                    <h3 id="course-focus-title">{{ focusLessonId ? lessonTitle(focusLessonId) : (currentPlan ? '本计划课程已完成' : '选择一节课开始') }}</h3>
                    <p v-if="!canStudy" class="muted">请在学习设置中开启学习后再练习。</p>
                    <p v-else-if="!focusLessonId" class="muted">{{ currentPlan ? '可以从课程列表选择一节课继续练习。' : '可以先体验下方课程，也可以在计划管理中制定计划。' }}</p>
                    <el-button v-if="focusLessonId && canStudy && writable" type="primary" size="medium" :disabled="busy" @click="startLesson(focusLessonId)">{{ practiceLabel(focusLessonId) }}</el-button>
                    <p v-if="currentPlan && currentPlan.nextLessonId && canStudy" class="fine course-device-tip">在设备上说「开始今天的课程」，即可按计划继续。</p>
                  </div>
                  <div v-if="currentPlan" class="course-progress">
                    <div class="course-progress-label">
                      <span>计划进度</span>
                      <el-tag size="mini" type="success">已发布</el-tag>
                    </div>
                    <strong>{{ currentPlan.title }}</strong>
                    <progress :value="currentPlan.completedCount" :max="currentPlan.lessonCount || 1" aria-label="计划课程完成进度"></progress>
                    <span class="course-progress-count">已完成 {{ currentPlan.completedCount }} / {{ currentPlan.lessonCount }} 节</span>
                    <p v-if="currentPlan.weeklyLessons" class="muted">本周已完成 {{ currentPlan.weeklyCompletedCount }} / {{ currentPlan.weeklyLessons }} 节</p>
                    <p class="muted">每日目标 {{ currentPlan.minutes }} 分钟<template v-if="currentPlan.endsAt"> · 截止 <time :datetime="currentPlan.endsAt" :title="date(currentPlan.endsAt)">{{ planEndDate(currentPlan.endsAt) }}</time></template></p>
                  </div>
                </section>

                <section class="course-list" aria-labelledby="available-lessons-title">
                  <div class="section-heading"><h3 id="available-lessons-title">课程列表</h3><span class="muted">共 {{ lessons.length }} 节<template v-if="!workspace.historical"> · 当前年级</template></span></div>
                  <div class="search-row"><el-select v-model="courseSubject" size="small" aria-label="筛选课程学科"><el-option value="" label="全部学科" /><el-option v-for="subject in ['语文','数学','英语','字词练习']" :key="subject" :value="subject" :label="subject" /></el-select><el-select v-model="courseSemester" size="small" aria-label="筛选课程学期"><el-option value="" label="全部学期" /><el-option value="上" label="上学期" /><el-option value="下" label="下学期" /></el-select></div>
                  <ul v-if="filteredLessons.length" class="study-lesson-list">
                    <li v-for="lesson in pagedLessons" :key="lesson.id" class="study-lesson" :class="{ 'study-lesson-next': currentPlan && currentPlan.nextLessonId === lesson.id }">
                      <span class="subject">{{ lesson.subject }}</span>
                      <div>
                        <div class="course-list-title">
                          <strong>{{ lesson.title }}</strong>
                          <span v-if="currentPlan && currentPlan.nextLessonId === lesson.id" class="course-next-tag">计划下一课</span>
                        </div>
                        <p class="fine">{{ lesson.unit || '字词练习' }} · 约 {{ lesson.minutes }} 分钟 · {{ lesson.steps }} 个步骤</p>
                        <details v-if="lesson.source && !sharedLessonSource" class="course-source"><summary>课程说明</summary><p>{{ lesson.source }}</p></details>
                      </div>
                      <el-button size="small" type="text" :disabled="!canStudy || !writable || busy" @click="startLesson(lesson.id)">{{ practiceLabel(lesson.id) }}</el-button>
                    </li>
                  </ul>
                  <p v-else class="section-note">当前没有可展示的课程。</p>
                  <p v-if="sharedLessonSource" class="fine course-list-note">{{ sharedLessonSource }}</p>
                  <el-pagination v-if="filteredLessons.length>8" small background :current-page="coursePage" :page-size="8" :total="filteredLessons.length" :pager-count="5" layout="total, prev, pager, next" @current-change="coursePage=$event" />
                </section>

                <div class="course-plan-link"><span>想按自己的节奏安排课程？</span><el-button type="text" @click="navigate('plans')">管理学习计划 <i class="el-icon-right" /></el-button></div>
              </template><div v-else class="empty-state">选择孩子并完成学习设置后，可查看分龄课程与计划。</div>
            </section>
            <section v-show="tab==='records'" class="learning-section section-records" aria-label="成长记录">
              <LearningJourney v-if="childId && tab==='records'" :key="childId+':'+ageStage+':records'" :child-id="childId" :age-stage="ageStage" :historical="!!workspace.historical" :writable="writable" section="records" />
              <FamilyMallPoints v-if="tab==='records'" />
              <details v-if="records.offlineViews && records.offlineViews.length" class="section-note">
                <summary>离线浏览记录 · 最近 {{ records.offlineViews.length }} 条</summary>
                <p v-for="row in records.offlineViews" :key="row.eventId" class="fine">{{ date(row.receivedAt) }} · {{ lessonTitle(row.itemId) || row.itemId }} · 第 {{ row.itemIndex+1 }} 段 · 浏览记录，不计AI评分</p>
              </details>
              <div v-if="workspace.weeklyLearning && !workspace.historical" class="section-note">
                <strong>本周学习</strong>
                · 完成 {{ workspace.weeklyLearning.completedLessons }} 节
                · 已作答 {{ workspace.weeklyLearning.answeredQuestions }} 题
                · 当前有 {{ workspace.weeklyLearning.reviewsDue }} 项待复习
              </div>
              <div class="records-layout">
                <section class="records-panel" aria-labelledby="records-heading">
                  <div class="records-heading"><h3 id="records-heading">学习记录</h3><el-radio-group v-model="recordMode" size="small" @change="changeRecordMode"><el-radio-button label="answers">作答与评分</el-radio-button><el-radio-button label="activity">字词学习轨迹</el-radio-button></el-radio-group></div>
                  <template v-if="recordMode==='answers'"><p class="fine">课程与字词练习的内容评分可复核，语音转写可纠正。</p>
                  <div v-if="records.length" class="records-table-wrap">
                    <table class="records-table">
                      <colgroup><col /><col class="score-column" /><col class="time-column" /><col class="actions-column" /></colgroup>
                      <thead><tr><th scope="col">课程与作答</th><th scope="col">评分／状态</th><th scope="col">作答时间</th><th scope="col">操作</th></tr></thead>
                      <tbody>
                        <tr v-for="answer in records" :key="answer.id" :class="{ 'record-selected': recordDetailVisible && recordDetail && recordDetail.id === answer.id }">
                          <td class="record-main">
                            <div class="record-caption"><button type="button" class="record-title" @click="openRecordDetail(answer)">{{ answer.lessonTitle || lessonTitle(answer.lessonId) }}</button><span class="record-meta">第 {{ answer.stepIndex + 1 }} 题 · {{ sourceLabel(answer.source) }}</span></div>
                            <p v-if="answer.wordTarget" class="fine">字词练习 · {{ answer.wordTarget.goalLabel }}<template v-if="answer.wordTarget.readingLabel"> · {{ answer.wordTarget.readingLabel }}</template></p><p class="record-preview">{{ answer.content || '—' }}</p>
                          </td>
                          <td class="record-score" data-label="评分／状态"><el-tag size="small" :type="recordScoreType(answer)">{{ recordScoreLabel(answer) }}</el-tag><small v-if="recordScoreHint(answer)" class="muted">{{ recordScoreHint(answer) }}</small></td>
                          <td class="record-time" data-label="作答时间"><time :datetime="answer.createdAt">{{ date(answer.createdAt) }}</time></td>
                          <td class="record-row-actions"><el-button type="text" size="small" @click="openRecordDetail(answer)">查看详情</el-button><el-button v-if="writable" type="text" size="small" @click="openCorrection(answer)">纠正／复核</el-button></td>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                  <p v-else class="empty-state">还没有作答记录。设备对话中的普通聊天不会自动计入课程评分。</p>
                  <p v-if="records.length" class="records-note muted">评分针对作答内容，不含发音准确度。完整回答和评语可在详情中查看。</p>
                  <el-pagination v-if="recordTotal" background :current-page="recordPage" :page-size="10" :total="recordTotal" layout="total, prev, pager, next" @current-change="changeRecordPage" />
                  </template><DictionaryActivity v-else ref="dictionaryActivity" :child-id="childId" :age-stage="ageStage" :active="tab==='records'" @open="openDictionaryTarget" />
                </section>
                <aside ref="reviewsPanel" class="reviews-panel" tabindex="-1" aria-labelledby="reviews-heading">
                  <div class="records-heading"><h3 id="reviews-heading">复习清单</h3><p class="muted">复习间隔可根据这次掌握情况调整。</p></div>
                  <div v-if="reviews.length" class="review-list" tabindex="0" aria-label="复习清单">
                    <article v-for="review in pagedReviews" :key="review.id" class="review-row"><div><strong>{{ review.title }}</strong><p class="muted">{{ review.itemType === 'WORD' ? '字词' : '课程' }} · 下次 {{ date(review.dueAt) }}</p><p v-if="review.itemType==='WORD'" class="fine">{{ review.practiceStatus==='DONE'?'最近练习：'+review.practiceScore+'分':review.practiceStatus==='NOT_STARTED'?'先完成字词练习，再记录掌握情况':'练习评分待完成或复核' }}</p></div><div class="review-actions"><el-button size="small" @click="openReview(review)">复习</el-button><el-button v-if="writable" size="small" :disabled="busy || !canStudy || review.itemType==='WORD' && !review.canMarkMastered" @click="markReviewed(review,true)">已掌握</el-button><el-button v-if="writable" size="small" :disabled="busy || !canStudy" @click="markReviewed(review,false)">还需练习</el-button></div></article>
                  </div>
                  <p v-else class="muted review-empty">查词后可加入复习；课程作答也会生成复习项目。</p>
                  <el-pagination v-if="reviews.length>5" small :current-page="reviewPage" :page-size="5" :total="reviews.length" :pager-count="5" layout="prev, pager, next" @current-change="reviewPage=$event" />
                </aside>
              </div>
            </section>
            <section v-if="tab==='plans'" class="learning-section section-plans"><LearningPlans ref="planLibrary" v-if="profile" :key="childId+':'+ageStage" :child-id="childId" :age-stage="ageStage" :historical="!!workspace.historical" :writable="writable && canStudy" :busy="busy" :current-plan="currentPlan" :lessons="lessons" :revision="workspaceRevision" @create="openPlan" @publish="publishPlan" @pause="pausePlan" /><div v-else class="empty-state"><i class="el-icon-date" /><p>先选择孩子并完成学习设置，再安排学习计划。</p></div></section>
            <section v-if="tab==='manage'" class="learning-section section-manage" aria-label="内容与设置">
              <el-radio-group v-model="managementSection" class="management-tabs" size="medium"><el-radio-button label="reading">阅读资料</el-radio-button><el-radio-button label="courses">自编课程</el-radio-button><el-radio-button label="settings">学习与设备</el-radio-button></el-radio-group>
              <template v-if="managementSection==='reading'"><KnowledgeReadingMaterials v-if="childId && writable && !workspace.historical" :key="childId" :context-child="childId" embedded @changed="refresh" @shelf="openMallShelf()" /><p v-else class="empty-state">{{ workspace.historical ? '历史档案仅供回看。管理资料请切回当前年龄段。' : '请使用有管理权限的孩子档案添加阅读资料。' }}</p></template>
              <template v-else-if="managementSection==='courses'"><EducationCourseEditor v-if="childId && writable && canStudy" :key="childId+':'+ageStage" :child-id="childId" expanded @published="refresh" /><p v-else class="empty-state">请在当前年龄段开启学习后编写课程。</p></template>
              <div v-else class="learning-settings-grid"><section class="settings-panel"><h3>孩子与学习</h3><p>{{ selectedChild && selectedChild.nickname }}</p><p v-if="profile" class="muted">{{ gradeLabel(profile.grade) }} · {{ profile.semester }}学期 · {{ enabled ? '学习已开启' : '学习已暂停' }}</p><div class="record-actions"><el-button v-if="childId && writable" type="primary" plain @click="openProfile">管理学习设置</el-button></div><AgeStagePanel v-if="childId" :child-id="childId" :child-name="selectedChild ? selectedChild.nickname : ''" :stages="workspace.ageStages" :selected="workspace.selectedAgeStage" :current="workspace.currentAgeStage" :writable="writableFamily" :disabled="busy || loading" @change="selectAgeStage" @saved="refresh" /></section><section class="settings-panel"><h3>陪伴设备</h3><p>{{ workspaceDevice && (workspaceDevice.alias || workspaceDevice.board) }}</p><router-link v-if="workspaceDevice && workspaceDevice.owner" :to="firstSetupLink">设备首次设置</router-link></section><section class="settings-panel settings-offline"><h3>离线学习</h3><p class="muted">提前保存学习包，离线时也能浏览；联网后可同步浏览记录。</p><OfflineLearningPanel v-if="childId && writable && canStudy && !workspace.historical" :key="childId" :child-id="childId" /><p v-else class="muted">请在当前年龄段开启学习后管理离线包。</p><p class="fine">词典文字释义的离线保存，可在字词探索中按目录范围管理。</p><el-button type="text" @click="navigate('dictionary')">前往词典 <i class="el-icon-right" /></el-button></section><p class="settings-note">学习记录独立于 AI 监测保存。课程为通用示范，可按实际年级与教材安排。记录保留期限可在学习设置中调整。</p></div>
            </section>
          </div>
        </section>
      </div>
    </main>
    <el-dialog class="study-practice-dialog" :title="lessonRun ? lessonRun.title : '文字练习'" :visible="!!lessonRun" width="min(660px, 94vw)" @close="closePractice">
      <template v-if="lessonRun">
        <div class="study-plan-summary">
          <el-tag size="mini">{{ runLabel(lessonRun.status) }}</el-tag>
          <span v-if="lessonRun.step">第 {{ Number(lessonRun.cursorIndex) + 1 }} / {{ lessonRun.stepCount }} 题</span>
        </div>
        <template v-if="lessonRun.step">
          <p v-if="lessonRun.supportLevel" class="fine">根据最近同一知识点的作答，先用更小的步骤练习。</p><p>{{ lessonRun.step.text }}</p>
          <p class="question">{{ lessonRun.step.question }}</p>
          <div class="search-row"><el-button v-for="help in ['简单一点','给个提示','举个例子','分步骤讲']" :key="help" size="small" :disabled="teachingBusy || busy" @click="askTeaching(help)">{{ help }}</el-button></div>
          <p v-if="teachingHelp && teachingHelp.runId===lessonRun.id && teachingHelp.stepIndex===lessonRun.cursorIndex" class="section-note" aria-live="polite">{{ teachingHelp.text }}</p>
          <form class="search-row" @submit.prevent="submitAnswer">
            <el-input v-model="studentAnswer" maxlength="1000" placeholder="写下你的回答" :disabled="!!lessonRun.answer" />
            <el-button native-type="submit" type="primary" :disabled="!!lessonRun.answer || !studentAnswer.trim()" :loading="busy">保存回答</el-button>
          </form>
          <div v-if="lessonRun.answer" class="answer-result">
            <p>已保存：{{ lessonRun.answer.content }}</p><p>{{ scoreText(lessonRun.answer) }}</p>
            <p v-if="lessonRun.answer.aiFeedback">{{ lessonRun.answer.aiFeedback }}</p>
            <el-button size="small" type="primary" :disabled="busy" @click="nextStep">下一题</el-button>
          </div>
        </template>
        <p v-else>本节作答已保存。评分更新后可在学习记录中查看。</p>
      </template>
      <span slot="footer"><el-button size="small" @click="closePractice">返回学习中心</el-button></span>
    </el-dialog>
    <el-dialog title="学习设置" :visible.sync="profileVisible" width="520px"><el-form label-position="top"><el-form-item label="年级"><el-select v-model="profileForm.grade"><el-option :value="0" label="学前启蒙（3—6岁）" /><el-option v-for="g in 12" :key="g" :value="g" :label="gradeLabel(g)" /></el-select></el-form-item><el-form-item label="学期"><el-radio-group v-model="profileForm.semester"><el-radio-button label="上">上学期</el-radio-button><el-radio-button label="下">下学期</el-radio-button></el-radio-group></el-form-item><el-form-item label="教材信息"><el-input v-model="profileForm.textbook" maxlength="100" placeholder="例如人教版语文；示范课程不会自动等同教材同步" /></el-form-item><el-form-item label="学习记录保留"><el-select v-model="profileForm.retentionDays"><el-option v-for="n in [7,30,90,365]" :key="n" :value="n" :label="n+'天'" /></el-select></el-form-item><el-form-item><el-checkbox v-model="profileForm.cloudConsent">同意保存学习记录，并由已配置的模型处理作答与评分；已向孩子说明</el-checkbox></el-form-item><el-switch v-model="profileForm.enabled" active-text="开启学习" /></el-form><span slot="footer"><el-button v-if="profile" type="danger" plain size="small" @click="eraseLearning">清除学习数据</el-button><el-button @click="profileVisible=false">取消</el-button><el-button type="primary" :loading="busy" @click="saveProfile">保存</el-button></span></el-dialog>
    <el-dialog title="制定学习计划" :visible="dialog==='plan'" @close="dialog=''" width="min(580px, 94vw)">
      <el-form label-position="top">
        <el-form-item label="计划名称"><el-input v-model="planForm.title" maxlength="80" /></el-form-item>
        <el-form-item label="选择课程（最多 20 节）">
          <el-checkbox-group v-model="planForm.lessonIds" :max="20">
            <div v-for="lesson in lessons" :key="lesson.id" class="plan-option"><el-checkbox :label="lesson.id">{{ lesson.title }}</el-checkbox></div>
          </el-checkbox-group>
        </el-form-item>
        <el-form-item v-if="planForm.lessonIds.length" label="学习顺序">
          <ol class="plan-order">
            <li v-for="(id,index) in planForm.lessonIds" :key="id">
              <span>{{ index+1 }}. {{ lessonTitle(id) }}</span>
              <el-button type="text" size="mini" :disabled="index===0" @click="movePlanLesson(index,-1)">上移</el-button>
              <el-button type="text" size="mini" :disabled="index===planForm.lessonIds.length-1" @click="movePlanLesson(index,1)">下移</el-button>
            </li>
          </ol>
        </el-form-item>
        <el-form-item label="每日目标"><el-input-number v-model="planForm.minutes" :min="3" :max="30" /> 分钟</el-form-item>
        <el-form-item v-if="planForm.lessonIds.length" label="每周课程目标">
          <el-input-number v-model="planForm.weeklyLessons" :min="0" :max="planForm.lessonIds.length" /> 节
          <span class="muted">0 表示不单独设周目标</span>
        </el-form-item>
        <el-form-item label="每日安排上限"><span>新课 </span><el-input-number v-model="planForm.dailyNewLimit" :min="1" :max="5" size="small" /><span> 复习 </span><el-input-number v-model="planForm.dailyReviewLimit" :min="0" :max="5" size="small" /><p class="muted">按每日预计时长安排，未开始的旧任务不会逐日堆积。</p><el-checkbox v-model="planForm.includeReviews">把到期复习加入今日任务</el-checkbox></el-form-item>
        <el-form-item label="计划期限"><el-input-number v-model="planForm.days" :min="1" :max="30" /> 天</el-form-item>
      </el-form>
      <span slot="footer"><el-button @click="dialog=''">取消</el-button><el-button type="primary" :disabled="!planForm.title.trim() || !planForm.lessonIds.length" :loading="busy" @click="savePlan">保存草稿</el-button></span>
    </el-dialog>
    <el-dialog title="纠正作答与复核" :visible="dialog==='correct'" @close="dialog=''" width="540px" class="learning-correction-dialog"><p class="muted">修正后会重新进行AI建议评分，并保留监护成员修改标记。</p><el-input v-model="correction.content" type="textarea" :rows="5" maxlength="1000" /><p>监护成员复核分数（可选）</p><el-input v-model="correction.humanScore" placeholder="留空保留自动评估，或填写0—100" /><span slot="footer"><el-button @click="dialog=''">取消</el-button><el-button type="primary" :loading="busy" @click="correctAnswer">保存并重评</el-button></span></el-dialog>
    <el-drawer title="作答详情" :visible.sync="recordDetailVisible" size="560px" append-to-body class="learning-record-drawer" @closed="clearRecordDetail">
      <template v-if="recordDetail">
        <div class="record-detail-body">
          <h3>{{ recordDetail.lessonTitle || lessonTitle(recordDetail.lessonId) }}</h3>
          <p class="record-detail-meta">第 {{ recordDetail.stepIndex + 1 }} 题 · {{ sourceLabel(recordDetail.source) }}</p>
          <p class="muted">{{ date(recordDetail.createdAt) }}</p>
          <p v-if="recordDetail.question" class="question">{{ recordDetail.question }}</p>
          <section v-if="recordDetail.teaching && recordDetail.teaching.length" class="record-detail-section"><h4>教学帮助</h4><p v-for="help in recordDetail.teaching" :key="help.createdAt">{{ help.requestText }}：{{ help.replyText }}</p></section>
          <details v-if="recordDetail.history && recordDetail.history.length"><summary>查看纠错历史</summary><section v-for="entry in recordDetail.history" :key="entry.revision"><p>版本 {{ entry.revision }} · {{ date(entry.createdAt) }}</p><p>{{ entry.snapshot.content }}</p></section></details>
          <section class="record-detail-section"><h4>孩子的作答</h4><p class="answer-text">{{ recordDetail.content }}</p></section>
          <section class="record-detail-section"><h4>评分与反馈</h4><p>{{ scoreText(recordDetail) }}</p><p v-if="recordDetail.aiFeedback" class="record-feedback">{{ recordDetail.aiFeedback }}</p><small v-if="recordDetail.aiModel" class="muted">评分模型：{{ recordDetail.aiModel }}</small></section>
        </div>
        <div class="record-detail-actions"><el-button size="small" @click="closeRecordDetail">关闭</el-button><el-button v-if="writable" size="small" type="primary" plain @click="openCorrection(recordDetail)">纠正识别／复核评分</el-button></div>
      </template>
    </el-drawer>
  </div>
</template>
<script>
import HeaderBar from '@/components/HeaderBar.vue';
import AccessibleDrawer from '@/components/AccessibleDrawer.vue';
import { dictionaryExamples } from '@/utils/dictionaryPresentation.mjs';
import { dictionaryInteraction } from '@/utils/dictionaryInteraction.mjs';
import { mallShelfLocation } from '@/utils/mallShelfRoute.mjs';
import WorkspaceDevicePicker from '@/components/WorkspaceDevicePicker.vue';
import { getWorkspaceDevices } from '@/apis/module/childDeviceWorkspace';
import { deviceSetupLocation, deviceWorkspaceQuery, requestedWorkspaceDevice, sameWorkspaceDevice, selectWorkspaceDevice, workspaceDeviceContext } from '@/utils/deviceWorkspace.mjs';
import { requestedContext, rememberContext } from '@/utils/associationContext.mjs';
import LearningWordCard from '@/components/DictionaryEntry.vue';
import DictionaryBooks from '@/components/DictionaryBooks.vue';
import DictionaryActivity from '@/components/DictionaryActivity.vue';
import OfflineLearningPanel from '@/components/OfflineLearningPanel.vue';
import LearningJourney from '@/components/LearningJourney.vue';
import LearningHome from '@/components/learning/LearningHome.vue';
import FamilyMallPoints from '@/components/learning/FamilyMallPoints.vue';
import LearningPlans from '@/components/learning/LearningPlans.vue';
import KnowledgeReadingMaterials from '@/components/KnowledgeReadingMaterials.vue';
import EducationCourseEditor from '@/components/EducationCourseEditor.vue';
import AgeStagePanel from '@/components/AgeStagePanel.vue';
import { requestedAgeStage, rememberAgeStage, ageStagePath } from '@/utils/ageStages.mjs';
import { monitorRequest } from '@/apis/module/monitor';
import { educationRequest as request } from '@/apis/module/education';
export default {
  components: { FamilyMallPoints, LearningHome, LearningPlans, KnowledgeReadingMaterials, EducationCourseEditor, HeaderBar, 'el-drawer': AccessibleDrawer, LearningWordCard, DictionaryBooks, DictionaryActivity, AgeStagePanel, WorkspaceDevicePicker, OfflineLearningPanel, LearningJourney },
  mixins: [dictionaryInteraction(request)],
  data: () => ({ workspaceDevices:[], workspaceDevice:null, familyId:'', family:null, children:[], childId:'', ageStage:'current', workspace:{}, associationNotice:'', loading:false, busy:false, busyOwner:null, polling:false, disposed:false, epoch:0,
    tab:'home', managementSection:'reading', workspaceRevision:0,
    learningNavigation:[{id:'home',label:'今日学习',icon:'el-icon-date'},{id:'courses',label:'课程乐园',icon:'el-icon-collection'},{id:'dictionary',label:'字词探索',icon:'el-icon-search'},{id:'records',label:'成长记录',icon:'el-icon-cherry'}], recordMode:'answers', dictionaryInfo:null, dictionaryInfoError:'', dictionaryInfoLoading:false, profileVisible:false, profileForm:{}, dialog:'',
    courseSubject:'',courseSemester:'',coursePage:1,reviewPage:1,teachingHelp:null,teachingBusy:false,
    planForm:{title:'我的学习计划',lessonIds:[],minutes:10,days:7,weeklyLessons:0,dailyNewLimit:2,dailyReviewLimit:3,includeReviews:true}, lessonRun:null, studentAnswer:'', records:[], recordTotal:0, recordPage:1, recordsRequestSequence:0, recordDetailVisible:false, recordDetail:null,
    correction:{},
    timer:null }),
  computed: {
    learningDate(){const day=this.workspace.today?.day;return new Date(day?day+'T12:00:00+08:00':Date.now()).toLocaleDateString('zh-CN',{timeZone:'Asia/Shanghai',month:'long',day:'numeric',weekday:'long'});},
    pageTitle(){if(this.tab==='home')return this.selectedChild ? this.selectedChild.nickname+'，今天也一起探索吧！' : '一起探索新的知识吧！';return {courses:'课程乐园',dictionary:'字词探索',records:'成长记录',plans:'学习计划',manage:'内容与设置'}[this.tab] || '学习中心';},
    pageDescription(){return {home:'每天学一点，慢慢发现更多。',courses:'选一节喜欢的课，跟着自己的节奏学。',dictionary:'查一查、听一听，让每个字词都熟悉起来。',records:'每一次尝试，都有值得被看见的进步。',plans:'把学习安排成刚刚好的小目标。',manage:'为孩子准备内容，也照顾每一个学习细节。'}[this.tab];},
    examples(){return dictionaryExamples;},
    dictionaryActive(){return this.tab==='dictionary';},
    firstSetupLink(){ return deviceSetupLocation(this.workspaceDevice); },
    profile(){return this.workspace.profile;}, enabled(){return !!this.profile && [true,1,'1'].includes(this.profile.enabled);},
    canStudy(){return this.enabled && !this.workspace.historical;},
    canOpenBook(){return this.writable && (this.canStudy || this.workspace.historical);},
    selectedStageLabel(){return this.workspace.ageStages?.find(stage=>stage.key===this.workspace.selectedAgeStage)?.label||'';},
    writableFamily(){return ['OWNER','GUARDIAN'].includes(this.family?.role);}, writable(){return this.writableFamily && !!this.childId;},
    selectedChild(){return this.children.find(c=>c.id===this.childId);}, lessons(){return this.workspace.lessons || [];}, plans(){return this.workspace.plans || [];}, reviews(){return this.workspace.reviews || [];},
    currentPlan(){return this.workspace.currentPlan;},
    filteredLessons(){return this.lessons.filter(l=>(!this.courseSubject||l.subject===this.courseSubject)&&(!this.courseSemester||!l.semester||l.semester==='全年'||l.semester===this.courseSemester));},
    pagedLessons(){return this.filteredLessons.slice((this.coursePage-1)*8,this.coursePage*8);},
    pagedReviews(){return this.reviews.slice((this.reviewPage-1)*5,this.reviewPage*5);},
    recentBook(){return (this.workspace.books || []).filter(book=>book.lastReadAt)
      .sort((a,b)=>Date.parse(b.lastReadAt)-Date.parse(a.lastReadAt))[0] || null;},
    draftPlans(){return this.plans.filter(plan=>plan.status==='DRAFT');},
    historyPlans(){return this.plans.filter(plan=>plan.status!=='DRAFT' && plan.id!==this.currentPlan?.id);},
    activeWebRun(){return (this.workspace.runs || []).find(run=>run.status==='ACTIVE' && !run.deviceMac);},
    activeWebLessonId(){return this.activeWebRun?.lessonId;},
    focusLessonId(){
      if(this.currentPlan)return this.currentPlan.nextLessonId;
      return this.lessons.find(lesson=>lesson.id===this.activeWebLessonId)?.id;
    },
    sharedLessonSource(){
      const source=this.lessons[0]?.source;
      return this.lessons.length>1 && source && this.lessons.every(lesson=>lesson.source===source) ? source : '';
    }
  },
  watch: {courseSubject(){this.coursePage=1;},courseSemester(){this.coursePage=1;},childId(){this.coursePage=1;this.reviewPage=1;},ageStage(){this.coursePage=1;this.reviewPage=1;},tab(){this.tabChanged();}, '$route.query'(query){if(!this.$store||this.disposed)return;if(!sameWorkspaceDevice(this.workspaceDevice, requestedWorkspaceDevice(this.$store, query)))this.initialize();if(['home','courses','dictionary','records','plans','manage'].includes(query.section)&&query.section!==this.tab)this.tab=query.section;}},
  async mounted(){
    const readingStudy = this.$route?.params?.readingStudy;
    if(['home','courses','dictionary','records','plans','manage'].includes(this.$route?.query?.section)) this.tab=this.$route.query.section;
    await this.initialize();
    if(this.disposed) return;
    this.ensureDictionaryExample();
    this.timer=setInterval(()=>this.poll(),6000);
    if(readingStudy && this.writable && this.canStudy &&
        readingStudy.childId===this.childId && readingStudy.familyId===this.familyId &&
        ['practiceWord','planWord'].includes(readingStudy.action)) {
      await this[readingStudy.action](readingStudy.target);
    }
  },
  beforeDestroy(){this.disposed=true;this.epoch++;clearInterval(this.timer);this.dictionaryInputChanged();},
  methods: {
    async syncLearningRoute(section=this.tab,push=false){
      if(!this.$router||!this.$route||!this.$store)return;
      const query={...this.$route.query,...requestedContext(this.$store),section};
      if(Object.keys(query).every(key=>String(query[key]||'')===String(this.$route.query[key]||'')))return;
      try{await this.$router[push?'push':'replace']({path:'/learning',query});}catch(error){if(error?.name!=='NavigationDuplicated')throw error;}
    },
    async navigate(section){const reviews=section==='reviews';const next=reviews?'records':section;if(!['home','courses','dictionary','records','plans','manage'].includes(next))return;this.tab=next;await this.syncLearningRoute(next,true);await this.$nextTick();if(reviews&&this.$refs.reviewsPanel){this.$refs.reviewsPanel.scrollIntoView({behavior:'smooth',block:'start'});this.$refs.reviewsPanel.focus({preventScroll:true});}},
    openManagement(section){this.managementSection=section;this.navigate('manage');},
    openMallShelf(bookId){
      return this.$router.push(mallShelfLocation({
        familyId:this.familyId, childId:this.childId, ageStage:this.childId ? this.ageStage : '', bookId
      }));
    },
    quickLookup(word){return this.openDictionaryTarget({query:word,goal:'meaning'});},
    async startToday(taskId){if(!this.canStudy||!this.writable||this.workspace.historical)return;await this.perform(async context=>{const run=await this.contextRequest(context,`/children/${context.childId}/today/start`,'POST',taskId?{taskId}:{});if(run){this.teachingHelp=null;this.lessonRun=run;this.studentAnswer='';}else this.$message.info('今日任务已完成或正在等待评估。');await this.refresh();});},
    async rebuildToday(){if(!this.canStudy||!this.writable||this.workspace.historical)return;await this.perform(async context=>{await this.contextRequest(context,`/children/${context.childId}/today/rebuild`,'POST');await this.refresh();});},
    error(e){if(e!=='cancel' && e!=='close')this.$message.error(e?.message || '操作未完成');},
    learningContext(){return {epoch:this.epoch,childId:this.childId,familyId:this.familyId,ageStage:this.ageStage};},
    isLearningContext(context){return !this.disposed&&context.epoch===this.epoch&&context.childId===this.childId&&context.familyId===this.familyId;},
    async inLearningContext(context,operation){
      if(!this.isLearningContext(context))throw new Error('LEARNING_CONTEXT_CHANGED');
      const value=await operation();
      if(!this.isLearningContext(context))throw new Error('LEARNING_CONTEXT_CHANGED');
      return value;
    },
    contextRequest(context,path,method='GET',data={}){
      const payload=JSON.parse(JSON.stringify(data));
      return this.inLearningContext(context,()=>request(path,method,payload));
    },
    async perform(fn){if(this.busy||this.disposed)return;const context=this.learningContext(),owner={};this.busyOwner=owner;this.busy=true;try{await fn(context);}catch(e){if(this.isLearningContext(context))this.error(e);}finally{if(this.busyOwner===owner){this.busy=false;this.busyOwner=null;}}},
    gradeLabel(g){return Number(g)===0?'学前启蒙':g<=6?'小学'+g+'年级':g<=9?'初中'+(g-6)+'年级':'高中'+(g-9)+'年级';},
    date(value){return value?new Date(value).toLocaleString('zh-CN',{hour12:false}):'—';},
    planEndDate(value){return new Date(value).toLocaleDateString('zh-CN',{month:'long',day:'numeric',timeZone:'Asia/Shanghai'});},
    runLabel(value){return {ACTIVE:'进行中',PAUSED:'已暂停',COMPLETED:'已完成作答'}[value] || value;},
    planLabel(value){return {DRAFT:'草稿',PUBLISHED:'已发布',PAUSED:'已暂停',EXPIRED:'已到期'}[value] || value;},
    sourceLabel(value){return {AUDIO:'语音转写，待核对',AUDIO_REVISED:'本人已修正',TEXT:'文字作答',CORRECTED:'监护成员已修正'}[value] || value;},
    recordScoreLabel(answer){if(answer.humanScore!=null)return '复核 '+answer.humanScore+' 分';if(answer.aiStatus==='DONE'&&answer.aiScore!=null)return 'AI '+answer.aiScore+' 分';return {PENDING:'排队中',RUNNING:'评估中',ERROR:'评分未完成',REVIEW_REQUIRED:'待复核'}[answer.aiStatus] || '待评估';},
    recordScoreType(answer){if(answer.humanScore!=null)return 'success';return {ERROR:'danger',REVIEW_REQUIRED:'warning',PENDING:'info',RUNNING:'info'}[answer.aiStatus] || '';},
    recordScoreHint(answer){if(answer.humanScore!=null&&answer.aiStatus==='DONE'&&answer.aiScore!=null)return 'AI建议 '+answer.aiScore+' 分';return answer.ruleScore!=null?'参考 '+answer.ruleScore+' 分':'';},
    openRecordDetail(answer){this.recordDetail={...answer};this.recordDetailVisible=true;this.loadRecordDetail(answer.id);},
    async loadRecordDetail(id){const context=this.learningContext();try{const detail=await this.contextRequest(context,`/children/${context.childId}/answers/${id}`);if(this.recordDetailVisible&&this.recordDetail?.id===id)this.recordDetail={...detail};}catch(e){if(this.isLearningContext(context)&&this.recordDetailVisible)this.error(e);}},
    openDailyRun(run){this.teachingHelp=null;this.navigate('courses');this.lessonRun=run;this.studentAnswer='';},
    async askTeaching(question){if(!this.lessonRun||this.teachingBusy)return;const context=this.learningContext(),runId=this.lessonRun.id,stepIndex=this.lessonRun.cursorIndex;this.teachingBusy=true;
      try{const reply=await this.contextRequest(context,`/children/${context.childId}/runs/${runId}/teaching`,'POST',{question,eventId:window.crypto?.randomUUID?.()||Date.now().toString(36)+Math.random().toString(36).slice(2)});if(this.lessonRun?.id===runId&&this.lessonRun.cursorIndex===stepIndex)this.teachingHelp={...reply,runId,stepIndex};}catch(e){if(this.isLearningContext(context))this.error(e);}finally{if(this.isLearningContext(context))this.teachingBusy=false;}
    },
    closeRecordDetail(){this.recordDetailVisible=false;this.recordDetail=null;},
    clearRecordDetail(){if(!this.recordDetailVisible)this.recordDetail=null;},
    lessonTitle(id){return this.lessons.find(l=>l.id===id)?.title || id;},
    practiceLabel(id){return id===this.activeWebLessonId ? '继续网页练习' : '开始网页练习';},
    planLessons(plan){try{return JSON.parse(plan.lessonIds).map(id=>this.lessonTitle(id)).join(' → ');}catch{return '';}},
    scoreText(answer){if(answer.humanScore!=null)return '监护成员复核：'+answer.humanScore+'分';const parts=[];if(answer.ruleScore!=null)parts.push('参考答案核对：'+answer.ruleScore+'分');if(answer.aiStatus==='DONE')parts.push('AI建议：'+answer.aiScore+'分');else parts.push({PENDING:'AI建议评分排队中',RUNNING:'AI正在评估',ERROR:'AI评分未完成，可修正或稍后重评',REVIEW_REQUIRED:'AI与参考答案不一致，待监护成员复核'}[answer.aiStatus] || '待评估');return '作答内容评估（不含发音准确度）：'+parts.join(' · ');},
    chooseWorkspaceDevice(id) {
      const device = this.workspaceDevices.find(item => item.id === id);
      if (!device || device.id === this.workspaceDevice?.id) return;
      return this.$router.replace({ query: deviceWorkspaceQuery(this.$route.query, device) }).catch(() => {});
    },
    async initialize(){
      const epoch = ++this.epoch;
      const wanted = requestedWorkspaceDevice(this.$store, this.$route?.query);
      this.loading = true;
      this.familyId = this.childId = '';
      this.family = this.workspaceDevice = null;
      this.children = [];
      this.workspace = {};
      this.closeRecordDetail();
      this.profileVisible = false;
      this.dialog = '';
      this.lessonRun = this.teachingHelp = null;
      this.busyOwner = null;
      this.busy = this.teachingBusy = false;
      this.records = [];
      this.recordTotal = 0;
      this.associationNotice = '';
      this.dictionaryInputChanged();
      const active = () => !this.disposed && epoch === this.epoch;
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
        const family = await monitorRequest('/families/' + encodeURIComponent(device.familyId));
        if (!active()) return;
        const child = family.children.find(item => item.id === device.childId && item.agentId === device.agentId);
        if (!child) throw new Error('设备的主绑定已变化，请刷新后选择设备。');
        this.family = family;
        this.familyId = family.id;
        this.children = [child];
        rememberContext(this.$store, context);
        await this.selectChild(child.id);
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
    async selectChild(id){this.teachingBusy=false;this.teachingHelp=null;this.ageStage=requestedAgeStage(this.$store,id);this.closeRecordDetail();this.childId=id;this.epoch++;this.busy=false;this.dictionaryInputChanged();this.query='';this.workspace={};this.lessonRun=null;this.records=[];this.recordTotal=0;this.recordPage=1;this.associationNotice='';if(this.$store)rememberContext(this.$store,{familyId:this.familyId,childId:id,agentId:this.children.find(c=>c.id===id)?.agentId||''});await this.syncLearningRoute();await this.refresh();if(!this.disposed&&this.childId===id)this.ensureDictionaryExample();},
    async selectAgeStage(stage){
      if(this.busy)return;
      this.teachingBusy=false;this.teachingHelp=null;this.ageStage=stage===this.workspace.currentAgeStage?'current':stage;
      rememberAgeStage(this.$store,this.childId,this.ageStage);
      this.epoch++;this.closeRecordDetail();this.stopAudio();this.lessonRun=null;this.records=[];this.recordPage=1;this.recordTotal=0;this.dialog='';
      await this.refresh();
    },
    async changeRecordMode(value){this.closeRecordDetail();if(value==='answers')try{await this.loadRecords();}catch(e){this.error(e);}},
    async loadStudyRecords(){if(this.recordMode==='activity'&&this.$refs.dictionaryActivity)return this.$refs.dictionaryActivity.load();return this.loadRecords();},
    async refresh(){if(!this.childId||this.disposed)return;const context=this.learningContext();this.loading=true;try{const value=await this.contextRequest(context,ageStagePath('/children/'+context.childId,this.ageStage));this.workspace=value;this.workspaceRevision++;if(this.tab==='records')await this.loadStudyRecords();}catch(e){if(this.isLearningContext(context))this.error(e);}finally{if(context.epoch===this.epoch)this.loading=false;}},
    async poll(){
      if(this.disposed||this.polling||this.busy||this.loading||!this.childId)return;
      this.polling=true;
      const epoch=this.epoch;
      try{
        if(this.tab==='home'){const c=this.learningContext();const value=await this.contextRequest(c,ageStagePath('/children/'+c.childId,c.ageStage));if(this.isLearningContext(c))this.workspace=value;}
        if(this.tab==='records')await this.loadStudyRecords();
        if(epoch!==this.epoch||this.disposed)return;
        if(this.lessonRun?.status==='ACTIVE'){
          const run=await request(`/children/${this.childId}/runs/${this.lessonRun.id}`);
          if(epoch===this.epoch&&!this.disposed&&this.lessonRun?.id===run.id)this.lessonRun=run;
        }
      }catch{/* A visible refresh reports errors; background polling stays quiet. */}
      finally{this.polling=false;}
    },
    async tabChanged(){if(this.tab==='dictionary')this.ensureDictionaryExample();if(this.tab!=='dictionary')this.stopAudio();if(this.tab!=='records')this.closeRecordDetail();if(this.tab==='records')try{await this.loadStudyRecords();}catch(e){this.error(e);}},
    ensureDictionaryExample(){/* The dictionary opens at search; it never silently queries a sample. */},
    async loadDictionaryInfo(event){if(!event?.target?.open||this.dictionaryInfo||this.dictionaryInfoLoading||this.disposed)return;this.dictionaryInfoLoading=true;try{const value=await request('/dictionary/info');if(!this.disposed){this.dictionaryInfo=value;this.dictionaryInfoError='';}}catch{if(!this.disposed)this.dictionaryInfoError='词库信息暂未取得，重新展开可重试。';}finally{this.dictionaryInfoLoading=false;}},
    chooseDictionaryCandidate(word){this.dictionaryInputChanged();this.query=word;return this.lookup(true);},
    showDictionaryExample(query){if(this.disposed)return;this.query=query;return this.lookup(true);},
    retryDictionary(){return this.lookup(this.dictionaryIsExample);},
    async openDictionaryTarget(target){if(!target?.query||String(target.query).startsWith('word:')){this.error(new Error('复习目标资料不完整，请重新收藏该词条'));return;}await this.navigate('dictionary');if(this.$refs.dictionaryBooks)this.$refs.dictionaryBooks.openTarget(target);},
    dictionaryClosed(){this.dictionaryInputChanged();},
    async practiceWord(target){await this.perform(async context=>{const created=await this.contextRequest(context,`/children/${context.childId}/word-lessons`,'POST',{...target,ageStage:context.ageStage});await this.inLearningContext(context,()=>this.refresh());const run=await this.contextRequest(context,`/children/${context.childId}/runs`,'POST',{lessonId:created.lessonId});if(this.$refs.dictionaryBooks)this.$refs.dictionaryBooks.closeDetail();this.navigate('courses');this.lessonRun=run;this.studentAnswer='';});},
    async planWord(target){await this.perform(async context=>{const created=await this.contextRequest(context,`/children/${context.childId}/word-lessons`,'POST',{...target,ageStage:context.ageStage});await this.inLearningContext(context,()=>this.refresh());if(this.$refs.dictionaryBooks)this.$refs.dictionaryBooks.closeDetail();this.navigate('plans');this.planForm={title:target.query+'的学习计划',lessonIds:[created.lessonId],minutes:10,days:7,dailyNewLimit:1,dailyReviewLimit:3,includeReviews:true};this.dialog='plan';});},
    async saveWord(value){const target=typeof value==='string'?{query:value,goal:'meaning'}:value;await this.perform(async context=>{await this.contextRequest(context,`/children/${context.childId}/words`,'POST',{...target,ageStage:context.ageStage});this.$message.success('已加入复习');await this.refresh();});},
    openProfile(){this.profileForm={grade:this.workspace.suggestedGrade??3,semester:'上',textbook:'通用知识示范',retentionDays:90,cloudConsent:false,enabled:false,...this.profile};this.profileForm.enabled=[true,1,'1'].includes(this.profileForm.enabled);this.profileForm.cloudConsent=[true,1,'1'].includes(this.profileForm.cloudConsent);this.profileVisible=true;},
    async saveProfile(){await this.perform(async context=>{await this.contextRequest(context,`/children/${context.childId}/profile`,'PUT',this.profileForm);this.profileVisible=false;await this.refresh();});},
    async eraseLearning(){await this.perform(async context=>{
      if(!context.childId)return;
      await this.inLearningContext(context,()=>this.$confirm('清除当前孩子的学习设置、计划、作答、评分、复习与书签。家庭导入书籍可单独删除。','清除学习数据',{type:'warning'}));
      await this.contextRequest(context,`/children/${context.childId}/data`,'DELETE');
      this.closeRecordDetail();this.profileVisible=false;this.lessonRun=null;this.dictionaryInputChanged();
      await this.refresh();
    });},
    openPlan(){this.planForm={title:'我的学习计划',lessonIds:[],minutes:10,days:7,weeklyLessons:0,dailyNewLimit:2,dailyReviewLimit:3,includeReviews:true};this.dialog='plan';},
    movePlanLesson(index,change){
      const ids=this.planForm.lessonIds.slice(), destination=index+change;
      if(destination<0 || destination>=ids.length)return;
      [ids[index],ids[destination]]=[ids[destination],ids[index]];
      this.planForm.lessonIds=ids;
    },
    async savePlan(){await this.perform(async context=>{
      const target = Math.min(this.planForm.weeklyLessons || 0, this.planForm.lessonIds.length);
      await this.contextRequest(context,`/children/${context.childId}/plans`,'POST',{...this.planForm,weeklyLessons:target || null});
      this.dialog='';await this.refresh();if(this.$refs.planLibrary)this.$refs.planLibrary.reset();this.$message.success('计划草稿已保存，可以预览后发布。');
    });},
    async publishPlan(plan){
      await this.perform(async context=>{
        const replacement=this.currentPlan ? `发布后将替换「${this.currentPlan.title}」。` : '';
        await this.$confirm(`课程顺序：${this.planLessons(plan)}。${replacement}设备下一次开始课程时按此计划执行。`,
          `发布「${plan.title}」`, {confirmButtonText:'确认发布',cancelButtonText:'返回',type:'info'});
        await this.contextRequest(context,`/children/${context.childId}/plans/${plan.id}/publish`,'POST');
        await this.inLearningContext(context,()=>this.refresh());
        this.$message.success('计划已发布');
      });
    },
    async pausePlan(){await this.perform(async context=>{await this.contextRequest(context,`/children/${context.childId}/plans/pause`,'POST');await this.refresh();});},
    async startLesson(lessonId){
      await this.perform(async context=>{
        const runs=`/children/${context.childId}/runs`;
        const existing=this.activeWebLessonId===lessonId && this.activeWebRun;
        const run=existing ? await this.contextRequest(context,`${runs}/${existing.id}`) :
          await this.contextRequest(context,runs,'POST',{lessonId});
        this.lessonRun=run.status==='ACTIVE' ? run : await this.contextRequest(context,runs,'POST',{lessonId});
        this.studentAnswer='';
      });
    },
    closePractice(){
      if(!this.lessonRun)return;
      this.lessonRun=null;
      this.studentAnswer='';
      this.refresh();
    },
    async submitAnswer(){await this.perform(async context=>{
      if(!this.lessonRun)return;const runId=this.lessonRun.id,stepIndex=this.lessonRun.cursorIndex;
      const eventId=window.crypto?.randomUUID?.() || Date.now().toString(36)+Math.random().toString(36).slice(2);
      await this.contextRequest(context,`/children/${context.childId}/runs/${runId}/answers`,'POST',{content:this.studentAnswer,eventId,stepIndex});
      if(this.lessonRun?.id!==runId||this.lessonRun.cursorIndex!==stepIndex)return;
      const run=await this.contextRequest(context,`/children/${context.childId}/runs/${runId}`);
      if(this.lessonRun?.id===runId&&this.lessonRun.cursorIndex===stepIndex)this.lessonRun=run;
    });},
    async nextStep(){await this.perform(async context=>{
      if(!this.lessonRun)return;const runId=this.lessonRun.id,draft=this.studentAnswer;
      const run=await this.contextRequest(context,`/children/${context.childId}/runs/${runId}/next`,'POST');
      if(this.lessonRun?.id!==runId||this.lessonRun.cursorIndex>run.cursorIndex)return;
      this.lessonRun=run;if(this.studentAnswer===draft)this.studentAnswer='';await this.refresh();
    });},
    async loadRecords(){
      if(!this.childId||this.disposed)return;
      const context=this.learningContext(),page=this.recordPage,sequence=++this.recordsRequestSequence;
      const result=await request(ageStagePath(`/children/${context.childId}/records?page=${page}`,this.ageStage));
      if(this.isLearningContext(context)&&page===this.recordPage&&sequence===this.recordsRequestSequence){
        this.records=result.items;this.recordTotal=result.total;
        if(this.recordDetailVisible&&this.recordDetail){
          const latest=this.records.find(answer=>answer.id===this.recordDetail.id);
          if(latest)this.recordDetail={...this.recordDetail,...latest};
        }
      }
    },
    async changeRecordPage(page){this.closeRecordDetail();this.recordPage=page;try{await this.loadStudyRecords();}catch(e){this.error(e);}},
    openCorrection(answer){this.correction={id:answer.id,content:answer.content,humanScore:answer.humanScore==null?'':String(answer.humanScore)};this.dialog='correct';},
    async correctAnswer(){await this.perform(async context=>{const score=this.correction.humanScore.trim();if(score && (!/^\d{1,3}$/.test(score)||Number(score)>100))throw new Error('请填写0—100的整数');await this.contextRequest(context,`/children/${context.childId}/answers/${this.correction.id}`,'PUT',{content:this.correction.content,humanScore:score?Number(score):null});this.dialog='';await this.loadStudyRecords();});},
    async openReview(review){if(review.itemType==='WORD'){let target;try{target=review.targetJson?JSON.parse(review.targetJson):{query:review.itemKey,goal:'meaning'};}catch{this.error(new Error('复习目标资料无效，请刷新后重试'));return;}await this.openDictionaryTarget(target);}else{if(!this.canStudy){this.error(new Error('历史年龄段仅供查看，请切回当前年龄段练习'));return;}this.navigate('courses');await this.startLesson(review.itemKey);}},
    async markReviewed(review,mastered){await this.perform(async context=>{await this.contextRequest(context,`/children/${context.childId}/reviews/${review.id}`,'POST',{mastered});await this.refresh();});},

  }
};
</script>
<style scoped>
.dictionary-toolbar{display:flex;align-items:flex-start;justify-content:space-between;gap:16px;margin:6px 0 18px}.dictionary-library-info{font-size:12px;color:#8591a7;text-align:right;max-width:430px;line-height:1.8}.dictionary-library-info summary{cursor:pointer;color:#6d85b1}.dictionary-library-info p{margin:6px 0}.dictionary-search-hint{font-size:12px;color:#8a98af;margin:10px 0 20px}.dictionary-welcome{display:flex;flex-direction:column;align-items:center;justify-content:center;min-height:260px;text-align:center;gap:14px;color:#5f789f}.dictionary-welcome>i{font-size:38px;color:#a0b5ef}.dictionary-welcome strong{font-size:16px;color:#48658c}.dictionary-welcome p{font-size:13px;margin:0;line-height:1.9}.dictionary-welcome>span{font-size:12px;color:#93a0b6}.dictionary-candidates>div{display:grid;grid-template-columns:repeat(auto-fill,minmax(125px,1fr));gap:10px;margin:15px 0}.dictionary-candidates button{border:1px solid #e0e7f5;background:#fbfcff;border-radius:8px;text-align:left;padding:12px;color:#345180;cursor:pointer;overflow-wrap:anywhere}.dictionary-candidates button:hover{border-color:#7e9bff;background:#f0f5ff}.dictionary-candidates strong{display:block;font-size:18px;margin-bottom:5px}.dictionary-candidates small{color:#8c9bb1}@media(max-width:700px){.dictionary-toolbar{flex-direction:column}.dictionary-library-info{text-align:left}.dictionary-welcome{padding:15px;min-height:200px}}
.dictionary-examples{margin:18px 0 20px}.example-heading{display:flex;gap:12px;align-items:center;margin-bottom:10px;font-size:13px;color:#385276}.example-heading>span{font-size:12px;color:#8492a8}.example-list{display:flex;flex-wrap:wrap;gap:8px}.example-card{display:flex;align-items:center;gap:10px;min-width:126px;flex:1;border:1px solid #e0e7f5;border-radius:8px;padding:10px 12px;background:#fbfcff;color:#2c4569;text-align:left;font:inherit;cursor:pointer}.example-card:hover,.example-card.selected{border-color:#9aacff;background:#f0f4ff}.example-card:focus-visible{outline:2px solid #8296ff;outline-offset:2px}.example-card img,.example-glyph{width:36px;height:36px;object-fit:contain;flex-shrink:0}.example-glyph{font-size:28px;line-height:36px;text-align:center;color:#466fd0}.example-card strong,.example-card small{display:block}.example-card strong{font-size:14px;line-height:1.5}.example-card small{font-size:11px;line-height:1.5;color:#7c8da7;margin-top:3px;white-space:nowrap}.dictionary-state{display:flex;align-items:flex-start;gap:14px;border:1px solid #e0e7f4;border-radius:10px;padding:22px;background:#f8faff;min-height:100px;box-sizing:border-box;color:#546e93}.dictionary-state>i{font-size:25px;margin-top:2px;color:#849cff}.dictionary-state strong{font-size:14px;font-weight:500}.dictionary-state p{font-size:13px;line-height:1.8;margin:8px 0;color:#7a8ca7;overflow-wrap:anywhere}.dictionary-error{border-color:#ecd7d1;background:#fffaf8}.dictionary-error>i{color:#bb7b69}.dictionary-example-caption{font-size:12px;color:#788ca9;margin:0 0 12px}@media(max-width:600px){.example-card{min-width:108px;padding:9px 10px}.example-list{gap:7px}.dictionary-state{padding:18px}.dictionary-examples{margin:15px 0}.example-card img,.example-glyph{width:30px;height:30px}.example-glyph{font-size:25px;line-height:30px}}

.historical-stage-note{padding:10px 14px;background:#f6f8fe;border:1px solid #e0e7f5;border-radius:7px;font-size:12px;color:#637a9d;line-height:1.8}

.learning-page{text-align:left}
.records-layout{display:grid;grid-template-columns:minmax(0,1fr) 264px;align-items:start;gap:22px;margin-top:22px}
.records-panel{min-width:0}
.records-heading{margin-bottom:16px}
.records-heading h3{margin:0;font-size:16px;line-height:1.5}
.records-heading p{margin:7px 0 0;line-height:1.7}
.records-panel>.records-heading{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px 12px}
.records-panel>.records-heading p{margin:0;font-size:12px}
.records-table-wrap{border:1px solid #e1e8f6;border-radius:12px;overflow:hidden}
.records-table{width:100%;table-layout:fixed;border-collapse:collapse;font-size:13px;line-height:1.6;text-align:left}
.records-table .score-column{width:108px}
.records-table .time-column{width:112px}
.records-table .actions-column{width:92px}
.records-table th{padding:11px 14px;background:#f5f7fd;color:#7c8ba4;font-size:12px;font-weight:500}
.records-table td{padding:12px 14px;vertical-align:middle;border-top:1px solid #edf0f7}
.records-table tbody tr:hover,.records-table .record-selected{background:#f8faff}
.record-caption{display:flex;align-items:baseline;flex-wrap:wrap;gap:4px 12px}
.record-title{display:block;max-width:100%;padding:0;border:0;background:none;text-align:left;font:inherit;font-size:14px;font-weight:600;color:#23395d;cursor:pointer;overflow-wrap:anywhere}
.record-title:hover{color:#386bff}
.record-title:focus-visible,.review-list:focus-visible{outline:2px solid #7088ff;outline-offset:3px;border-radius:4px}
.record-meta{font-size:12px;color:#8391aa;overflow-wrap:anywhere}
.record-preview{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;overflow:hidden;margin:5px 0 0;white-space:pre-wrap;overflow-wrap:anywhere;color:#596d8d}
.record-score small{display:block;margin-top:5px;font-size:11px;overflow-wrap:anywhere}
.record-score .el-tag{max-width:100%;font-size:12px}
.record-time{color:#8391aa;font-size:12px;overflow-wrap:anywhere}
.record-row-actions .el-button{display:block;padding:5px 0;font-weight:400}
.record-row-actions .el-button+.el-button{margin-left:0}
.records-note{margin:12px 0 0;line-height:1.7;font-size:12px}
.learning-workspace .records-panel ::v-deep .el-pagination{display:flex;justify-content:flex-end;flex-wrap:wrap;gap:6px;margin:18px 0 0;padding:0;white-space:normal}
.reviews-panel{min-width:0;padding:18px 16px;background:#f8faff;border:1px solid #e1e8f6;border-radius:14px}
.review-list{max-height:500px;overflow-y:auto;overscroll-behavior:contain;scrollbar-width:thin;padding-right:3px}
.reviews-panel .review-row{display:block;padding:16px 0;overflow-wrap:anywhere}
.reviews-panel .review-row:first-child{padding-top:0}
.reviews-panel .review-row:last-child{padding-bottom:0;border-bottom:0}
.reviews-panel .review-row strong{font-size:14px;line-height:1.7}
.reviews-panel .review-row p{margin:5px 0 12px;font-size:12px;line-height:1.8}
.reviews-panel .review-actions{gap:7px}
.reviews-panel .review-actions .el-button{padding:8px 10px;margin:0;font-weight:400}
.review-empty{margin:0;font-size:13px;line-height:1.8}
.learning-record-drawer{color:#23395d;text-align:left}
.learning-record-drawer ::v-deep .el-drawer{max-width:100vw}
.learning-record-drawer ::v-deep .el-drawer__header{margin:0;padding:22px;border-bottom:1px solid #e9edf5;color:#23395d;font-size:18px;font-weight:600}
.learning-record-drawer ::v-deep .el-drawer__body{display:flex;flex-direction:column;min-height:0;overflow:hidden}
.record-detail-body{flex:1;min-height:0;overflow-y:auto;padding:22px;line-height:1.8;overflow-wrap:anywhere}
.record-detail-body h3{margin:0 0 8px;font-size:18px;line-height:1.6}
.record-detail-meta{margin:0;color:#596d8d;font-size:13px}
.record-detail-section{margin-top:24px}
.record-detail-section h4{margin:0 0 10px;font-size:14px}
.record-detail-section .answer-text{margin:0}
.record-feedback{white-space:pre-wrap}
.record-detail-actions{display:flex;justify-content:flex-end;flex-wrap:wrap;gap:10px;padding:16px 22px;background:white;border-top:1px solid #e9edf5}
.record-detail-actions .el-button+.el-button{margin-left:0}
.learning-correction-dialog ::v-deep .el-dialog{max-width:calc(100vw - 32px)}
.learning-page .learning-workspace ::v-deep .el-tabs__item{padding:0 12px;font-size:14px}
@media(max-width:600px){.learning-page .profile-bar{flex-direction:column;align-items:stretch;gap:12px}.profile-bar>div:last-child{display:flex;align-items:center;flex-wrap:wrap;gap:8px}.profile-bar>div:last-child>.el-button{margin-left:0}}
@media(max-width:1250px){.records-layout{grid-template-columns:minmax(0,1fr)}.review-list{max-height:320px}.reviews-panel .review-row{display:flex;align-items:center;gap:18px}.reviews-panel .review-row>div:first-child{min-width:0}.reviews-panel .review-row p{margin-bottom:0}.reviews-panel .review-actions{flex-shrink:0}}
@media(max-width:600px){.records-layout{gap:20px}.records-table colgroup,.records-table thead{display:none}.records-table,.records-table tbody,.records-table tr{display:block}.records-table tr{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:10px 14px;padding:16px}.records-table tr+tr{border-top:1px solid #e9edf5}.records-table td{display:block;padding:0;border:0}.records-table .record-main{grid-column:1/-1}.record-score,.record-time{font-size:12px}.records-table .record-row-actions{grid-column:1/-1;display:flex;gap:18px}.record-time{text-align:right}.record-title{font-size:14px}.record-score small{margin-top:4px}.reviews-panel .review-row{display:block}.reviews-panel .review-row p{margin-bottom:12px}.record-detail-body{padding:18px}.record-detail-actions{padding:14px 18px}.learning-page ::v-deep .header{min-width:0;height:auto!important;padding:0 12px}.learning-page ::v-deep .header-container{flex-wrap:wrap;gap:10px;padding:12px 0}.learning-page ::v-deep .header-left{min-width:0}.learning-page ::v-deep .header-right{margin-left:auto}.learning-page ::v-deep .header-center{order:3;flex-basis:100%;min-width:0;flex-wrap:wrap;gap:4px;border-radius:16px}.learning-page ::v-deep .equipment-management{flex:1 0 calc(33.333% - 8px);min-width:0;box-sizing:border-box;padding:8px 6px;font-size:13px}.learning-page ::v-deep .header-center .nav-text{white-space:nowrap}}
.learning-page{min-height:100vh;background:#eff3ff;color:#23395d}.learning-main{max-width:1450px;margin:auto;padding:32px 28px 60px}.heading,.profile-bar,.section-heading{display:flex;justify-content:space-between;align-items:center;gap:16px}.heading{margin-bottom:24px}.heading h1{font-size:30px;margin:0 0 8px}.heading p,.muted{color:#8391aa;font-size:13px}.learning-layout{display:grid;grid-template-columns:230px minmax(0,1fr);gap:24px}.family-panel,.learning-workspace{background:white;border:1px solid #e1e8f6;border-radius:20px;padding:22px}.family-panel{align-self:start}.family-panel label{font-size:12px;color:#8391aa}.full{width:100%;margin:10px 0}.side-heading{display:flex;justify-content:space-between;align-items:center;margin-top:12px}.child-item{display:block;width:100%;text-align:left;background:#fff;border:1px solid transparent;border-radius:12px;padding:14px;margin:8px 0;color:#23395d;cursor:pointer}.child-item small{display:block;margin-top:7px;color:#8491a8}.child-item.selected{border-color:#7088ff;background:#f0f4ff}.side-note,.fine{font-size:12px;color:#8b98ae;line-height:1.8}.side-note{border-top:1px solid #e6ebf5;padding-top:16px;margin-top:20px}.profile-bar{margin-bottom:18px}.profile-bar h2{font-size:20px;margin:0 0 8px}.setup-note,.section-note{padding:10px 14px;background:#f5f7fd;border-radius:8px;font-size:12px;line-height:1.8;color:#7e8da8}.search-row{display:flex;gap:10px;margin:16px 0}.search-row .el-input{flex:1;min-width:100px}.section-heading{margin:22px 0 16px}.section-heading h3{font-size:16px;margin:0}.subject{display:inline-block;font-size:12px;color:#4d70e5;background:#edf2ff;padding:4px 9px;border-radius:7px}.practice-card{border:1px solid #cfdcff;border-radius:14px;background:#fbfcff;padding:22px;margin:20px 0;line-height:1.9}.question{font-weight:600;color:#386bff}.answer-result{background:white;padding:14px;border-radius:8px}.record-card{border:1px solid #e1e8f6;border-radius:14px;padding:18px 22px;margin:14px 0;line-height:1.8}.record-card .section-heading{margin:0 0 10px}.answer-text{background:#f5f7fd;padding:12px;border-radius:8px;white-space:pre-wrap}.record-actions,.review-actions{display:flex;align-items:center;flex-wrap:wrap;gap:10px}.review-row{display:flex;justify-content:space-between;align-items:center;gap:15px;border-bottom:1px solid #e9edf5;padding:16px 0}.empty-state{text-align:center;padding:50px 20px;color:#8b98ae;line-height:1.9}.empty-state i{font-size:36px;color:#9fb2ec}.audio-player{display:block;margin:16px 0;width:100%}.plan-option{margin:12px 0}.learning-workspace{min-width:0}.learning-workspace ::v-deep .el-tabs__item{padding:0 24px}.learning-workspace ::v-deep .el-tabs__active-bar{background:#386bff}.learning-workspace ::v-deep .el-pagination{margin:24px 0;text-align:right}.el-checkbox{white-space:normal;line-height:1.8}@media(max-width:900px){.learning-layout{grid-template-columns:1fr}.family-panel{display:block}.child-item{display:inline-block;width:auto;min-width:120px}.learning-main{padding:20px 12px}.search-row,.review-row{flex-wrap:wrap}.heading{align-items:flex-start}}
.course-overview { display: grid; grid-template-columns: minmax(0,1fr) minmax(210px,0.62fr); gap: 20px; align-items: center; padding: 20px; margin-top: 12px; background: #f3f6ff; border: 1px solid #dce6fa; border-radius: 14px; }
.course-focus:only-child { grid-column: 1 / -1; }
.course-focus h3 { margin: 5px 0 13px; font-size: 22px; line-height: 1.45; overflow-wrap: anywhere; }
.course-eyebrow { margin: 0; color: #4165b8; font-size: 13px; font-weight: 600; }
.course-device-tip { margin: 9px 0 0; color: #597192; }
.course-progress { min-width: 0; padding: 13px 15px; border: 1px solid #e0e9f9; border-radius: 10px; background: #fff; }
.course-progress-label { display: flex; justify-content: space-between; align-items: center; gap: 8px; color: #597192; font-size: 12px; }
.course-progress strong { display: block; margin-top: 6px; overflow-wrap: anywhere; }
.course-progress progress { display: block; width: 100%; height: 6px; margin: 10px 0 6px; appearance: none; border: 0; border-radius: 6px; background: #e9efff; accent-color: #4c77ef; }
.course-progress progress::-webkit-progress-bar { border-radius: 6px; background: #e9efff; }
.course-progress progress::-webkit-progress-value { border-radius: 6px; background: #4c77ef; }
.course-progress progress::-moz-progress-bar { border-radius: 6px; background: #4c77ef; }
.course-progress-count { font-size: 13px; color: #45619d; }
.course-progress p { margin: 6px 0 0; font-size: 12px; color: #597192; line-height: 1.6; }
.study-plan-summary { display: flex; align-items: center; flex-wrap: wrap; gap: 8px 12px; }
.study-plan-summary strong { font-size: 17px; }
.course-list .section-heading { margin-bottom: 10px; }
.study-lesson-list { list-style: none; margin: 0; padding: 0; border: 1px solid #e3eaf7; border-radius: 12px; overflow: hidden; }
.study-lesson { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; align-items: center; gap: 10px; padding: 9px 14px; }
.study-lesson + .study-lesson { border-top: 1px solid #e3eaf7; }
.study-lesson-next { background: #f7f9ff; }
.course-list-title { display: flex; align-items: baseline; flex-wrap: wrap; gap: 3px 8px; overflow-wrap: anywhere; }
.course-next-tag { color: #4165b8; font-size: 12px; }
.study-lesson p, .study-plan-row p { margin: 2px 0 0; overflow-wrap: anywhere; }
.course-list-note { margin: 6px 2px 0; }
.study-plan-row { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; padding: 10px 0; }
.study-plan-row + .study-plan-row { border-top: 1px solid #e3eaf7; }
.study-plan-row > div { flex: 1; min-width: 145px; }
.course-management { margin-top: 16px; border: 1px solid #e3eaf7; border-radius: 10px; }
.course-management summary { display: flex; align-items: center; gap: 10px; padding: 11px 14px; cursor: pointer; list-style: none; }
.course-management summary::-webkit-details-marker { display: none; }
.course-management summary::after { content: ''; width: 6px; height: 6px; margin-left: auto; flex-shrink: 0; border: solid #5a719a; border-width: 0 1px 1px 0; transform: rotate(45deg); }
.course-management[open] summary::after { transform: rotate(225deg); }
.course-management-content { padding: 0 14px 12px; }
.course-management-content > * { border-top: 1px solid #e3eaf7; padding-top: 11px; }
.course-management-content > * + * { margin-top: 11px; }
.course-management-content h4 { margin: 0; font-size: 14px; }
.course-management-content h4 .muted { margin-left: 5px; font-weight: 400; }
.course-history-note { margin-top: 12px; }
.study-practice-dialog ::v-deep .el-dialog__body { line-height: 1.8; }
.plan-order { margin: 0; padding: 0; list-style: none; }
.plan-order li { display: flex; gap: 8px; align-items: center; border-top: 1px solid #e3eaf7; }
.plan-order span { flex: 1; line-height: 1.6; }
@media (max-width:680px) {
  .course-overview { grid-template-columns: minmax(0,1fr); padding: 14px; gap: 12px; }
  .course-focus h3 { font-size: 19px; }
}
@media (max-width:600px) {
  .study-lesson { grid-template-columns: auto minmax(0, 1fr); padding: 10px; }
  .study-lesson .el-button { grid-column: 2; justify-self: start; padding-top: 0; padding-bottom: 0; }
}
</style>

<style src="@/styles/learning-center.css"></style>
<style scoped>
.learner-device { width: 100%; min-width: 0; display: grid; gap: 5px; }
.learner-device strong { overflow-wrap: anywhere; }
</style>
