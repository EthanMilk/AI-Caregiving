<template>
  <main class="mall-bookshelf" aria-labelledby="mall-shelf-heading">
    <header class="shelf-header">
      <div>
        <router-link class="mall-back" :to="learningHome"><i class="el-icon-arrow-left" aria-hidden="true" /> 今日学习</router-link>
        <h1 id="mall-shelf-heading" ref="shelfHeading" tabindex="-1">我的书架</h1>
      </div>
      <div v-if="families && families.length" class="shelf-context">
        <label v-if="families.length > 1">家庭
          <select :value="familyId" :disabled="loading" @change="selectFamily($event.target.value)">
            <option value="" disabled>选择家庭</option>
            <option v-for="item in families" :key="item.id" :value="item.id">{{ item.name }}</option>
          </select>
        </label>
        <label v-if="children.length">孩子
          <select :value="childId" :disabled="loading" @change="selectChild($event.target.value)">
            <option value="" disabled>选择孩子</option>
            <option v-for="child in children" :key="child.id" :value="child.id">{{ child.nickname }}</option>
          </select>
        </label>
        <label v-if="workspace.ageStages && workspace.ageStages.length">阅读阶段
          <select :value="workspace.selectedAgeStage" :disabled="loading" @change="selectAgeStage($event.target.value)">
            <option v-for="stage in workspace.ageStages" :key="stage.key" :value="stage.key">
              {{ stage.label }}{{ stage.key === workspace.currentAgeStage ? ' · 当前' : '' }}
            </option>
          </select>
        </label>
        <router-link v-if="!workspace.historical" class="mall-back" :to="{path:'/mall',query:{familyId,childId,ageStage,agentId:$route.query.agentId}}">去积分商城</router-link>
        <el-button size="small" icon="el-icon-refresh" aria-label="刷新书架" :loading="loading" @click="refresh" />
      </div>
    </header>

    <p v-if="loading" class="shelf-panel shelf-empty" role="status">正在加载书架…</p>
    <div v-else-if="loadError" class="shelf-panel shelf-empty" role="status">
      <p>{{ loadError }}</p><el-button size="small" @click="loadRoute(true)">重新加载</el-button>
    </div>
    <div v-else-if="!profile" class="shelf-panel shelf-empty">
      <p>{{ emptyMessage }}</p>
      <router-link v-if="childId || !families || !families.length || !children.length" :to="learningHome">前往学习中心</router-link>
    </div>
    <template v-else>
      <p v-if="!canOpenBook" class="shelf-panel shelf-notice" role="status">
        {{ writable ? '这个孩子的学习功能已暂停。开启学习后，可以继续阅读。' : '阅读正文和管理资料需要监护权限。' }}
      </p>
      <article v-if="reading" ref="shelfReader" class="shelf-panel shelf-reader" tabindex="-1" aria-labelledby="mall-reader-heading">
        <header class="shelf-row">
          <div>
            <p class="shelf-eyebrow">{{ reading.historical ? '历史回看 · 只读' : reading.completed ? '已读完' : '正在阅读' }}</p>
            <h2 id="mall-reader-heading">{{ reading.title }}</h2>
            <p class="shelf-fine">{{ [reading.author, reading.source, reading.license].filter(Boolean).join(' · ') }}</p>
          </div>
          <el-button size="small" :disabled="!!readingRequest" @click="closeShelfReader()">返回书架</el-button>
        </header>
        <div class="shelf-text">
          <span class="shelf-tag">第 {{ reading.index + 1 }} / {{ reading.count }} 段</span>
          <p>{{ reading.text }}</p>
        </div>
        <div class="shelf-row">
          <el-button size="small" icon="el-icon-search" @click="lookupWhileReading">阅读查词</el-button>
          <div class="shelf-actions">
            <el-button size="small" :disabled="!!readingRequest || reading.index === 0" @click="readBook(reading.id, reading.index - 1)">上一段</el-button>
            <el-button v-if="reading.index + 1 < reading.count" size="small" type="primary" :disabled="!!readingRequest" @click="readBook(reading.id, reading.index + 1)">下一段</el-button>
            <template v-else>
              <el-button v-if="!reading.historical && !reading.completed" size="small" type="primary" :disabled="!!readingRequest" @click="readBook(reading.id, reading.index, 'completed')">标记读完</el-button>
              <el-button size="small" :disabled="!!readingRequest" @click="readBook(reading.id, 0, 'restart')">从头阅读</el-button>
            </template>
          </div>
        </div>
        <p class="shelf-fine">{{ reading.historical ? '历史回看只读，当前书签会保留在原位置。' : '阅读位置按段落保存，设备上也可以接着读。' }}</p>
        <ReadingExplanation v-if="canStudy && writable" :key="childId + ':' + reading.ageStage + ':' + reading.id + ':' + reading.index" :child-id="childId" :reading="reading" />
      </article>
      <p v-else-if="readingRequest" class="shelf-panel shelf-empty" role="status">正在打开书籍…</p>
      <section v-else-if="recentBook" class="shelf-panel shelf-resume">
        <span class="book-cover" aria-hidden="true"><i class="el-icon-reading" /></span>
        <div class="shelf-resume-copy">
          <p class="shelf-eyebrow">上次阅读</p>
          <h2>{{ recentBook.title }}</h2>
          <p class="shelf-fine">{{ bookPosition(recentBook) }}<template v-if="recentBook.paragraphCount"> · 共 {{ recentBook.paragraphCount }} 段</template></p>
          <progress v-if="recentBook.paragraphCount" :value="recentBook.completed ? recentBook.paragraphCount : Number(recentBook.readingIndex) + 1" :max="recentBook.paragraphCount" aria-label="书签位置" />
        </div>
        <el-button type="primary" size="small" :disabled="!canOpenBook" @click="openBook(recentBook.id)">{{ readLabel(recentBook) }}</el-button>
      </section>

      <section class="shelf-panel shelf-catalog" aria-labelledby="mall-shelf-catalog">
        <div class="shelf-row">
          <h2 id="mall-shelf-catalog">{{ workspace.historical ? '本阶段读过的书' : '书架上的书' }} <span class="shelf-count">{{ books.length }} 本</span></h2>
          <el-button v-if="writable && !workspace.historical" size="small" plain @click="materialsVisible = true">管理阅读资料</el-button>
        </div>
        <form class="shelf-search" @submit.prevent="searchBooks">
          <el-input v-model="bookQuery" aria-label="书名或作者" placeholder="按书名或作者查找本地书架" maxlength="100" clearable @clear="searchBooks" />
          <el-button native-type="submit" size="small" :loading="!!bookSearchRequest">搜索书架</el-button>
          <el-button v-if="!workspace.historical" size="small" :loading="onlineLoading" :disabled="!bookQuery.trim()" @click="searchOnline">在线推荐</el-button>
        </form>
        <section v-if="onlineMessage || onlineBooks.length" class="shelf-online" aria-label="在线书目">
          <h3>在线书目</h3>
          <p v-if="onlineMessage" class="shelf-fine" role="status">{{ onlineMessage }}</p>
          <article v-for="book in onlineBooks" :key="book.id" class="shelf-row">
            <div><strong>{{ book.title }}</strong><p class="shelf-fine">{{ book.author }} · {{ book.source }} · {{ book.reason }}</p></div>
            <a :href="book.url" target="_blank" rel="noopener noreferrer">查看书目详情</a>
          </article>
        </section>
        <p v-if="!workspace.historical" class="shelf-fine shelf-device-tip">网页和设备共用书架。试试对设备说「有什么书」或「继续读」。</p>
        <ul v-if="books.length" class="shelf-grid">
          <li v-for="book in books" :key="book.id" class="shelf-book">
            <div class="book-main">
              <span class="book-cover" aria-hidden="true"><i class="el-icon-reading" /></span>
              <div>
                <h3>{{ book.title }}</h3>
                <p class="book-author">{{ book.author }}</p>
                <p class="shelf-fine">{{ [book.source, book.license].filter(Boolean).join(' · ') }}</p>
              </div>
            </div>
            <div class="shelf-row book-footer">
              <span>{{ bookPosition(book) }}</span>
              <el-button type="text" size="small" :disabled="!canOpenBook" @click="openBook(book.id)">{{ readLabel(book) }}</el-button>
            </div>
          </li>
        </ul>
        <p v-else class="shelf-empty">{{ workspace.historical ? '本阶段没有可回看的阅读记录。' : '当前没有匹配的可读书籍。' }}</p>
      </section>
    </template>

    <AccessibleDrawer title="管理阅读资料" :visible.sync="materialsVisible" direction="rtl" size="min(920px, 100%)" append-to-body destroy-on-close>
      <KnowledgeReadingMaterials v-if="materialsVisible" :key="childId" :context-child="childId" embedded @changed="refreshBooks" />
    </AccessibleDrawer>
    <DictionaryBooks v-if="reading" ref="dictionary" entry-only :active="dictionaryActive" :context-key="childId + ':' + ageStage" :entry="entry"
      :status="dictionaryStatus" :message="dictionaryMessage" :audio-state="audioState" :target="dictionaryTarget" :can-save="canStudy && writable"
      @lookup="lookupBookWord" @clear="closeDictionary" @audio="playPronunciation" @stop-audio="stopAudio" @reading="changeReading"
      @target="dictionaryTarget = $event" @activity="recordDictionaryActivity" @save="saveWord" @practice="studyWord('practiceWord', $event)" @plan="studyWord('planWord', $event)">
      <div slot="audio">
        <audio v-if="audioUrl" ref="audio" :src="audioUrl" controls @timeupdate="updateAudioPosition" @play="updateAudioPosition" @pause="updateAudioPosition" @ended="updateAudioPosition" />
        <p v-if="dictionaryActivityNotice" role="status">{{ dictionaryActivityNotice }}</p>
      </div>
    </DictionaryBooks>
  </main>
</template>

<script>
import AccessibleDrawer from '@/components/AccessibleDrawer.vue';
import DictionaryBooks from '@/components/DictionaryBooks.vue';
import KnowledgeReadingMaterials from '@/components/KnowledgeReadingMaterials.vue';
import ReadingExplanation from '@/components/ReadingExplanation.vue';
import { monitorRequest } from '@/apis/module/monitor';
import { educationRequest as request } from '@/apis/module/education';
import { requestedContext, rememberContext, resolveFamilyContext } from '@/utils/associationContext.mjs';
import { ageStagePath, requestedAgeStage, rememberAgeStage } from '@/utils/ageStages.mjs';
import { dictionaryInteraction } from '@/utils/dictionaryInteraction.mjs';
import { mallShelfLocation, mallShelfSelection } from '@/utils/mallShelfRoute.mjs';

export default {
  name: 'MallBookshelf',
  components: { AccessibleDrawer, DictionaryBooks, KnowledgeReadingMaterials, ReadingExplanation },
  mixins: [dictionaryInteraction(request)],
  data: () => ({
    families: null,
    family: null,
    childId: '',
    ageStage: 'current',
    workspace: {},
    loading: false,
    loadError: '',
    bookQuery: '',
    appliedBookQuery: '',
    books: [],
    bookSearchRequest: null,
    onlineBooks: [],
    onlineMessage: '',
    onlineLoading: false,
    onlineRequest: null,
    reading: null,
    readingRequest: null,
    materialsVisible: false,
    lookupVisible: false,
    disposed: false,
    epoch: 0,
    routeRequest: 0,
    polling: false,
    timer: null
  }),
  computed: {
    selection() { return mallShelfSelection(this.$route.query); },
    familyId() { return this.family?.id || ''; },
    children() { return this.family?.children || []; },
    profile() { return this.workspace.profile; },
    writable() { return ['OWNER', 'GUARDIAN'].includes(this.family?.role) && !!this.childId; },
    canStudy() { return [true, 1, '1'].includes(this.profile?.enabled) && !this.workspace.historical; },
    canOpenBook() { return this.writable && (this.canStudy || this.workspace.historical); },
    dictionaryActive() { return this.lookupVisible && !!this.reading; },
    recentBook() {
      return (this.workspace.books || []).filter(book => book.lastReadAt)
        .sort((a, b) => Date.parse(b.lastReadAt) - Date.parse(a.lastReadAt))[0] || null;
    },
    emptyMessage() {
      if (this.childId) return '先为孩子完成学习设置，就可以打开书架。';
      if (this.children.length) return '选择一个孩子，查看自己的书架。';
      return this.families?.length ? '当前家庭还没有可用的孩子档案。' : '建立孩子的学习档案后，就能在这里阅读。';
    },
    learningHome() { return { path: '/learning', query: { familyId: this.familyId, childId: this.childId } }; }
  },
  watch: {
    selection() { this.loadRoute(); }
  },
  mounted() {
    this.loadRoute();
    this.timer = setInterval(() => this.poll(), 6000);
  },
  beforeDestroy() {
    this.disposed = true;
    this.epoch++;
    clearInterval(this.timer);
    this.dictionaryInputChanged();
  },
  methods: {
    async loadRoute(force = false) {
      const selection = this.selection;
      const call = ++this.routeRequest;
      const active = () => !this.disposed && call === this.routeRequest;
      const { familyId, childId, agentId, ageStage, bookId } = selection;
      const hasScope = familyId || childId || agentId;
      const wanted = hasScope ? { familyId, childId, agentId } : requestedContext(this.$store);
      const selected = this.children.find(child => child.id === this.childId);
      const sameShelf = selected && wanted.childId === this.childId &&
        (!wanted.familyId || wanted.familyId === this.familyId) &&
        (!wanted.agentId || wanted.agentId === selected.agentId) &&
        (ageStage || requestedAgeStage(this.$store, this.childId)) === this.ageStage;
      if (!force && !this.loading && !this.loadError && sameShelf) {
        return this.showSelectedBook(bookId);
      }
      this.resetShelf();
      this.loading = true;
      this.loadError = '';
      try {
        const families = this.families || await monitorRequest('/families');
        if (!active()) return;
        this.families = families;
        const result = await resolveFamilyContext(families, wanted, id => monitorRequest('/families/' + encodeURIComponent(id)));
        if (!active()) return;
        this.family = result.family;
        this.childId = result.childId || (!result.unresolved && this.children.length === 1 ? this.children[0].id : '');
        this.ageStage = ageStage || requestedAgeStage(this.$store, this.childId);
        if (this.childId) {
          const context = this.learningContext();
          const workspace = await this.contextRequest(context, ageStagePath('/children/' + encodeURIComponent(this.childId), this.ageStage));
          if (!active()) return;
          this.workspace = workspace;
          this.books = workspace.books || [];
          const child = this.children.find(item => item.id === this.childId);
          rememberContext(this.$store, { familyId: this.familyId, childId: this.childId, agentId: child?.agentId || '' });
          rememberAgeStage(this.$store, this.childId, this.ageStage);
        }
        if (result.unresolved) this.$message.info('找不到该孩子的可用档案，请重新选择。');
        this.loading = false;
        return this.showSelectedBook(bookId);
      } catch (error) {
        if (active()) this.loadError = error.message || '书架暂时无法加载';
      } finally {
        if (active()) this.loading = false;
      }
    },
    resetShelf() {
      this.epoch++;
      this.family = null;
      this.childId = '';
      this.workspace = {};
      this.books = [];
      this.bookQuery = '';
      this.appliedBookQuery = '';
      this.bookSearchRequest = null;
      this.onlineBooks = [];
      this.onlineMessage = '';
      this.onlineLoading = false;
      this.onlineRequest = null;
      this.materialsVisible = false;
      this.clearReader();
    },
    learningContext() {
      return { epoch: this.epoch, childId: this.childId, familyId: this.familyId, ageStage: this.ageStage };
    },
    isLearningContext(context) {
      return !this.disposed && context.epoch === this.epoch && context.childId === this.childId && context.ageStage === this.ageStage;
    },
    async contextRequest(context, path, method, body) {
      if (!this.isLearningContext(context)) throw new Error('READING_CONTEXT_CHANGED');
      const result = await request(path, method, body);
      if (!this.isLearningContext(context)) throw new Error('READING_CONTEXT_CHANGED');
      return result;
    },
    error(error) {
      if (error !== 'cancel' && error !== 'close') this.$message.error(error?.message || '操作未完成');
    },
    saveRoute(selection, method = 'push') {
      const location = mallShelfLocation(selection);
      if (this.$router.resolve(location).route.fullPath !== this.$route.fullPath) return this.$router[method](location);
    },
    selectFamily(familyId) { return this.saveRoute({ familyId }); },
    selectChild(childId) { return this.saveRoute({ familyId: this.familyId, childId }); },
    selectAgeStage(stage) {
      const ageStage = stage === this.workspace.currentAgeStage ? 'current' : stage;
      return this.saveRoute({ familyId: this.familyId, childId: this.childId, ageStage });
    },
    openBook(bookId) { return this.saveRoute({ ...this.learningContext(), bookId }); },
    showSelectedBook(bookId) {
      if (bookId && bookId === this.reading?.id) return;
      const wasReading = this.reading || this.readingRequest;
      this.clearReader();
      if (bookId && this.canOpenBook) return this.readBook(bookId);
      if (wasReading) this.$nextTick(() => this.$refs.shelfHeading?.focus());
    },
    clearReader() {
      this.readingRequest = null;
      this.closeDictionary();
      this.reading = null;
    },
    closeShelfReader(method = 'push') {
      this.clearReader();
      this.$nextTick(() => this.$refs.shelfHeading?.focus());
      return this.saveRoute(this.learningContext(), method);
    },
    bookPosition(book) {
      return book.completed ? '已读完' : book.readingIndex == null ? '尚未开始' : '读到第 ' + (Number(book.readingIndex) + 1) + ' 段';
    },
    readLabel(book) {
      if (this.workspace.historical) return '回看原文';
      if (book.completed) return '查看';
      return book.readingIndex == null ? '开始阅读' : '继续阅读';
    },
    async refresh() {
      if (this.childId && this.profile) {
        try {
          await this.verifyReaderAccess();
          await this.loadShelf(this.learningContext());
        } catch (error) { this.error(error); }
      } else await this.loadRoute(true);
    },
    async refreshBooks() {
      const context = this.learningContext();
      try { await this.loadShelf(context); }
      catch (error) { if (this.isLearningContext(context)) this.error(error); }
    },
    async poll() {
      if (this.disposed || this.polling || this.loading || this.loadError || !this.profile) return;
      const context = this.learningContext();
      this.polling = true;
      try {
        if (this.reading) await this.verifyReaderAccess();
        if (this.isLearningContext(context) && !this.readingRequest && !this.bookSearchRequest) await this.loadShelf(context);
      } catch { /* A manual refresh reports connection failures. */ }
      finally { this.polling = false; }
    },
    booksPath(context, query) {
      return ageStagePath('/children/' + encodeURIComponent(context.childId) + '/books?query=' + encodeURIComponent(query), context.ageStage);
    },
    async searchBooks() {
      const context = this.learningContext();
      const query = this.bookQuery.trim();
      const pending = {};
      this.bookSearchRequest = pending;
      this.onlineBooks = [];
      this.onlineMessage = '';
      this.onlineLoading = false;
      this.onlineRequest = null;
      const active = () => this.isLearningContext(context) && this.bookSearchRequest === pending && this.bookQuery.trim() === query;
      try {
        const books = await this.contextRequest(context, this.booksPath(context, query));
        if (active()) {
          this.appliedBookQuery = query;
          this.books = books;
          if (!query) this.workspace = { ...this.workspace, books };
        }
      } catch (error) { if (active()) this.error(error); }
      finally { if (this.bookSearchRequest === pending) this.bookSearchRequest = null; }
    },
    async loadShelf(context) {
      const query = this.appliedBookQuery;
      const previous = this.books;
      const workspace = this.workspace;
      const full = await this.contextRequest(context, this.booksPath(context, ''));
      const list = query ? await this.contextRequest(context, this.booksPath(context, query)) : full;
      if (!this.readingRequest && !this.bookSearchRequest && query === this.appliedBookQuery && previous === this.books && workspace === this.workspace) {
        this.books = list;
        this.workspace = { ...workspace, books: full };
      }
    },
    async searchOnline() {
      const context = this.learningContext();
      const query = this.bookQuery.trim();
      if (!query || this.workspace.historical) return;
      const pending = {};
      this.onlineRequest = pending;
      this.onlineLoading = true;
      this.onlineBooks = [];
      this.onlineMessage = '';
      const active = () => this.isLearningContext(context) && this.onlineRequest === pending && this.bookQuery.trim() === query;
      try {
        const path = '/children/' + encodeURIComponent(context.childId) + '/books/online?query=' + encodeURIComponent(query);
        const result = await this.contextRequest(context, path);
        if (active()) {
          this.onlineBooks = result.items || [];
          this.onlineMessage = result.message || (result.available && !this.onlineBooks.length ? '未找到匹配的在线书目，可以换一个书名或主题。' : '');
        }
      } catch (error) { if (active()) this.error(error); }
      finally {
        if (this.onlineRequest === pending) {
          this.onlineRequest = null;
          this.onlineLoading = false;
        }
      }
    },
    async readBook(id, index, action) {
      if (this.disposed || !this.childId) return;
      const context = this.learningContext();
      const pending = { bookId: id };
      this.readingRequest = pending;
      const displayed = this.reading;
      const path = '/children/' + encodeURIComponent(context.childId) + '/books/' + encodeURIComponent(id);
      const readPath = ageStagePath(path + '/read', context.ageStage);
      const active = () => this.isLearningContext(context) && this.readingRequest === pending;
      try {
        let value = await this.contextRequest(context, readPath + (index == null ? '' : '&index=' + index));
        if (!active()) return;
        let savedPosition = false;
        if (index != null && !value.historical && value.revision != null) {
          const revision = displayed?.id === id && displayed.ageStage === value.ageStage ? displayed.revision : displayed?.id === id ? null : value.revision;
          const saved = revision === value.revision ? await this.contextRequest(context, path + '/position', 'POST', {
            index: value.index, ageStage: value.ageStage, revision, completed: action === 'completed', restart: action === 'restart'
          }) : { saved: false };
          if (!active()) return;
          if (saved.saved) {
            value = { ...value, revision: saved.revision, completed: action === 'completed' || (action !== 'restart' && value.completed) };
            savedPosition = true;
          } else {
            value = await this.contextRequest(context, readPath);
            if (!active()) return;
            this.$message.info('阅读位置已在另一端更新，已加载最新位置。');
          }
        }
        const opening = this.reading?.id !== value.id;
        this.reading = value;
        if (savedPosition) {
          const lastReadAt = new Date().toISOString();
          const update = book => book.id === value.id ? { ...book, readingIndex: value.index, lastReadAt, completed: value.completed } : book;
          this.books = this.books.map(update);
          this.workspace = { ...this.workspace, books: (this.workspace.books || []).map(update) };
        }
        if (opening) this.$nextTick(() => {
          if (this.isLearningContext(context) && this.reading === value) this.$refs.shelfReader?.focus();
        });
      } catch (error) {
        if (active()) this.error(error);
      } finally {
        if (this.readingRequest === pending) this.readingRequest = null;
      }
    },
    async verifyReaderAccess() {
      const page = this.reading;
      if (!page?.ageStage || this.readingRequest) return;
      const context = this.learningContext();
      const current = () => this.isLearningContext(context) && this.reading === page && !this.readingRequest;
      const path = '/children/' + encodeURIComponent(context.childId) + '/books/' + encodeURIComponent(page.id) + '/access';
      try {
        const result = await this.contextRequest(context, ageStagePath(path, page.ageStage));
        if (!current() || result.allowed) return;
      } catch {
        if (!current()) return;
        await this.closeShelfReader('replace');
        this.$message.info('阅读服务暂时无法确认权限，请稍后重新打开书籍。');
        return;
      }
      await this.closeShelfReader('replace');
      this.$message.info('这本书已无法阅读，正在刷新书架。');
      await this.refreshBooks();
    },
    async lookupWhileReading() {
      const context = this.learningContext();
      const reading = this.reading;
      try {
        const { value } = await this.$prompt('输入想查的汉字、词语或英文单词', '阅读查词', {
          inputValidator: text => /^.{1,64}$/u.test((text || '').trim()) || '请输入 1–64 个字符'
        });
        if (!this.isLearningContext(context) || this.reading !== reading) return;
        this.lookupVisible = true;
        this.$refs.dictionary.openTarget({ query: value.trim(), goal: 'meaning' });
      } catch (error) { if (this.isLearningContext(context)) this.error(error); }
    },
    closeDictionary() {
      this.lookupVisible = false;
      this.dictionaryInputChanged();
    },
    async saveWord(target) {
      if (!this.canStudy || !this.writable) return;
      const context = this.learningContext();
      try {
        await this.contextRequest(context, '/children/' + encodeURIComponent(context.childId) + '/words', 'POST', { ...target, ageStage: context.ageStage });
        this.$message.success('已加入复习');
      } catch (error) { if (this.isLearningContext(context)) this.error(error); }
    },
    studyWord(action, target) {
      if (!this.canStudy || !this.writable) return;
      const { familyId, childId } = this.learningContext();
      return this.$router.push({
        name: 'LearningManagement',
        query: { familyId, childId, section: action === 'practiceWord' ? 'courses' : 'plans' },
        params: { readingStudy: { familyId, childId, action, target } }
      });
    }
  }
};
</script>

<style scoped>
.mall-bookshelf { width: min(1460px, calc(100% - 80px)); margin: 0 auto; padding: 28px 0 56px; color: #152b49; text-align: left; }
.shelf-header, .shelf-row, .shelf-context, .shelf-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 10px 16px; }
.shelf-header, .shelf-row { justify-content: space-between; }
.shelf-header { align-items: flex-end; margin-bottom: 22px; }
.mall-back { display: inline-flex; align-items: center; gap: 6px; color: #24548a; font-size: 14px; font-weight: 600; text-decoration: none; }
.mall-back:hover { text-decoration: underline; }
h1 { margin: 9px 0 0; font-size: clamp(28px, 4vw, 38px); line-height: 1.25; }
h2 { margin: 0; font-size: 21px; }
h3 { margin: 0; font-size: 16px; }
.shelf-context { gap: 8px; }
.shelf-context label { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; color: #455e7b; font-size: 13px; }
.shelf-context select { max-width: 240px; padding: 7px 10px; border: 1px solid #d8dce3; border-radius: 9px; color: #152b49; background: #fff; }
.shelf-panel { margin-bottom: 16px; padding: 22px; border: 1px solid #e9e0d6; border-radius: 18px; background: #fff; box-shadow: 0 4px 16px #51351608; }
.shelf-fine, .shelf-count { margin: 4px 0 0; color: #52657c; font-size: 13px; line-height: 1.6; overflow-wrap: anywhere; }
.shelf-count { margin-left: 5px; font-weight: 400; }
.shelf-notice { background: #fff1cc; }
.shelf-empty { text-align: center; color: #52657c; }
.shelf-empty a, .shelf-online a { color: #24548a; }
.shelf-resume { display: flex; flex-wrap: wrap; align-items: center; gap: 15px; background: #fff0cc; }
.shelf-resume-copy { flex: 1 1 185px; min-width: 0; }
.shelf-resume h2, .shelf-reader h2 { margin: 4px 0; overflow-wrap: anywhere; }
.shelf-eyebrow { margin: 0; color: #695017; font-size: 13px; font-weight: 700; }
.shelf-resume progress { display: block; width: min(200px, 100%); height: 6px; margin-top: 7px; accent-color: #24548a; }
.shelf-text { margin: 16px 0; padding: clamp(15px, 3vw, 26px); border: 1px solid #efe6d9; border-radius: 14px; background: #fffcf6; }
.shelf-text p { margin: 8px 0 0; font-size: 19px; line-height: 2; white-space: pre-wrap; overflow-wrap: anywhere; }
.shelf-tag { padding: 4px 8px; border-radius: 7px; background: #e5edf8; color: #24548a; font-size: 13px; }
.shelf-search { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin: 14px 0 10px; }
.shelf-search .el-input { flex: 1 1 230px; }
.shelf-search .el-button, .shelf-actions .el-button { margin-left: 0; }
.shelf-device-tip { margin: 0 0 12px; }
.shelf-online { margin: 0 0 14px; padding: 14px; border-radius: 12px; background: #edf4fc; }
.shelf-online article { margin-top: 8px; padding-top: 8px; border-top: 1px solid #d8e4f2; }
.shelf-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; margin: 10px 0 0; padding: 0; list-style: none; }
.shelf-book { display: flex; flex-direction: column; justify-content: space-between; gap: 12px; min-width: 0; padding: 14px; border: 1px solid #e9e0d6; border-radius: 13px; }
.book-main { display: flex; gap: 13px; align-items: flex-start; overflow-wrap: anywhere; }
.book-author { margin: 3px 0 0; color: #455e7b; font-size: 14px; }
.book-cover { position: relative; display: grid; flex: 0 0 auto; place-items: center; width: 46px; height: 62px; border-radius: 5px 8px 8px 5px; background: #ad6c44; color: #fff; font-size: 21px; box-shadow: 2px 3px 0 #f2e0d0; }
.book-cover::before { position: absolute; inset: 0 auto 0 6px; border-left: 1px solid #ffffff7a; content: ''; }
.shelf-book:nth-child(3n+2) .book-cover { background: #397985; box-shadow: 2px 3px 0 #dfedea; }
.shelf-book:nth-child(3n+3) .book-cover { background: #7562a0; box-shadow: 2px 3px 0 #ebe5f1; }
.book-footer { padding-top: 5px; border-top: 1px solid #eee6dd; color: #52657c; font-size: 13px; }
@media (max-width: 900px) {
  .mall-bookshelf { width: calc(100% - 36px); }
  .shelf-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 570px) {
  .mall-bookshelf { width: calc(100% - 24px); padding-top: 18px; }
  .shelf-grid { grid-template-columns: minmax(0, 1fr); }
  .shelf-panel { padding: 14px; }
  .book-main { gap: 9px; }
}
</style>
