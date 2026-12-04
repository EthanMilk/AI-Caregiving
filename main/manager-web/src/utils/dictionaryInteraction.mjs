import { dictionaryFailure } from './dictionaryPresentation.mjs';

const activityGoal = kind => ['spell', 'phonics', 'pinyin'].includes(kind) ? kind : 'meaning';

// The learning dictionary and the reader's lookup drawer use the same entry,
// pronunciation and activity tracking. The host supplies the child scope.
export function dictionaryInteraction(request) {
  return {
    data: () => ({
      query: '',
      entry: null,
      dictionaryTarget: null,
      dictionaryActivityNotice: '',
      dictionaryLanguage: 'auto',
      dictionaryCandidates: [],
      candidatePage: 1,
      candidateHasMore: false,
      dictionaryLoading: false,
      dictionaryStatus: 'idle',
      dictionaryMessage: '',
      dictionarySubmittedQuery: '',
      dictionaryIsExample: false,
      dictionaryEpoch: 0,
      dictionaryQueued: null,
      dictionaryTask: null,
      audioUrl: '',
      audioEpoch: 0,
      audioState: null
    }),
    methods: {
      dictionaryInputChanged() {
        this.dictionaryEpoch++;
        this.dictionaryQueued = null;
        this.stopAudio();
        this.entry = null;
        this.dictionaryCandidates = [];
        this.candidatePage = 1;
        this.candidateHasMore = false;
        this.dictionaryLoading = false;
        this.dictionaryStatus = 'idle';
        this.dictionaryMessage = '';
        this.dictionarySubmittedQuery = '';
        this.dictionaryIsExample = false;
        this.dictionaryTarget = null;
      },
      lookupBookWord(word) {
        const target = typeof word === 'string' ? { query: word, goal: 'meaning' } : { ...word };
        this.dictionaryInputChanged();
        this.dictionaryTarget = target;
        this.dictionaryLanguage = 'auto';
        this.query = target.query;
        return this.lookup(true);
      },
      async lookup(exact = false, page = 1) {
        const query = this.query.trim();
        if (this.disposed) return;
        if (!query) {
          this.dictionaryInputChanged();
          return;
        }
        this.stopAudio();
        this.entry = null;
        this.dictionaryLoading = true;
        this.dictionaryStatus = 'loading';
        this.dictionaryMessage = '';
        this.dictionarySubmittedQuery = query;
        this.dictionaryIsExample = false;
        this.dictionaryCandidates = [];
        const chineseSearch = this.dictionaryLanguage === 'zh' && /^(?:[a-züv:1-5\u00c0-\u024f]+|部首[:：].)$/i.test(query);
        const prefixSearch = /^[a-z][a-z '-]*\*$/i.test(query);
        this.dictionaryQueued = {
          query,
          epoch: ++this.dictionaryEpoch,
          search: exact !== true && (chineseSearch || prefixSearch),
          language: chineseSearch ? 'zh' : 'en',
          page
        };
        if (!this.dictionaryTask) this.dictionaryTask = this.drainDictionary();
        return this.dictionaryTask;
      },
      async drainDictionary() {
        await Promise.resolve();
        try {
          while (this.dictionaryQueued && !this.disposed) {
            const { query, epoch, search, language, page } = this.dictionaryQueued;
            this.dictionaryQueued = null;
            const target = this.dictionaryTarget;
            const current = () => !this.disposed && epoch === this.dictionaryEpoch && this.query.trim() === query;
            const exactPath = '/dictionary?query=' + encodeURIComponent(query);
            try {
              let entry = await request(search
                ? '/dictionary/search?query=' + encodeURIComponent(query.replace(/\*$/, '')) + '&language=' + language + '&page=' + page
                : exactPath + (target?.reading ? '&reading=' + encodeURIComponent(target.reading) : ''));
              if (!search && target?.readingLabel && entry?.language === 'zh' && entry.pinyin !== target.readingLabel && current()) {
                const index = (entry.readings || []).indexOf(target.readingLabel);
                if (index < 0) throw new Error('原收藏读音“' + target.readingLabel + '”暂未在当前来源中取得，请重新查词并选择读音。');
                entry = await request(exactPath + '&reading=' + index);
              }
              if (!current()) continue;
              if (search && entry?.items?.length) {
                this.dictionaryCandidates = entry.items;
                this.candidatePage = entry.page || page;
                this.candidateHasMore = entry.hasMore === true;
                this.dictionaryStatus = 'candidates';
              } else if (!search && typeof entry?.query === 'string' && !['NOT_FOUND', 'UNAVAILABLE'].includes(entry.dictionaryStatus)) {
                this.entry = entry;
                this.dictionaryStatus = 'success';
                this.recordDictionaryActivity({ kind: 'LOOKUP' });
                if (this.dictionaryLanguage !== 'auto' && ['zh', 'en'].includes(entry.language)) this.dictionaryLanguage = entry.language;
              } else {
                this.entry = null;
                this.dictionaryStatus = entry?.dictionaryStatus === 'UNAVAILABLE' ? 'error' : 'empty';
                this.dictionaryMessage = entry?.dictionaryNotice || '未找到“' + query + '”的可用词条，请核对输入或换一个字词。';
              }
            } catch (error) {
              if (current()) {
                const failure = dictionaryFailure(error);
                this.dictionaryStatus = failure.status;
                this.dictionaryMessage = failure.message;
              }
            }
          }
        } finally {
          this.dictionaryTask = null;
          this.dictionaryLoading = false;
        }
      },
      stopAudio() {
        this.audioEpoch++;
        if (this.$refs.audio) this.$refs.audio.pause();
        this.audioUrl = '';
        this.audioState = null;
      },
      updateAudioPosition(event) {
        const audio = this.$refs.audio;
        if ((event && event.target !== audio) || !audio || !this.audioState || this.audioState.word !== this.entry?.query) return;
        const ended = audio.ended && !this.audioState.completedLogged;
        this.audioState = {
          ...this.audioState,
          completedLogged: this.audioState.completedLogged || audio.ended,
          positionMs: Math.round(audio.currentTime * 1000),
          status: audio.ended ? 'completed' : audio.paused ? 'paused' : 'playing'
        };
        if (ended) this.recordDictionaryActivity({ kind: 'AUDIO_COMPLETED', goal: activityGoal(this.audioState.kind) });
      },
      async changeReading(reading) {
        if (!this.entry || this.disposed) return;
        this.stopAudio();
        const epoch = ++this.dictionaryEpoch;
        const query = this.entry.query;
        try {
          const entry = await request('/dictionary?query=' + encodeURIComponent(query) + '&reading=' + reading);
          if (!this.disposed && epoch === this.dictionaryEpoch && this.entry?.query === query) this.entry = entry;
        } catch (error) {
          if (!this.disposed && epoch === this.dictionaryEpoch) this.error(error);
        }
      },
      async playPronunciation(selection) {
        if (!this.entry || this.disposed || !this.dictionaryActive) return;
        this.stopAudio();
        const epoch = this.audioEpoch;
        const context = this.epoch;
        const input = this.query.trim();
        const kind = typeof selection === 'string' ? selection : selection.kind;
        const query = this.entry.query;
        const variant = typeof selection === 'object' ? selection.variant : '';
        const wantsRecording = kind === 'word' && !variant && this.entry.lookupWordRecording === true;
        const lookUpRecording = wantsRecording && (typeof Audio !== 'function' || !!new Audio().canPlayType('audio/ogg; codecs="vorbis"'));
        const word = kind === 'pinyin' ? selection.key : query.toLowerCase();
        const current = () => !this.disposed && this.dictionaryActive && epoch === this.audioEpoch &&
          context === this.epoch && this.entry?.query === query && this.query.trim() === input;
        this.audioState = { word: query, kind, positionMs: 0, status: 'loading' };
        try {
          const result = await request(kind === 'pinyin'
            ? '/pinyin/' + encodeURIComponent(word)
            : '/pronunciation/' + kind + '?word=' + encodeURIComponent(word) + (variant ? '&variant=' + encodeURIComponent(variant) : lookUpRecording ? '&preferRecording=true' : ''));
          if (!current()) {
            if (epoch === this.audioEpoch) this.stopAudio();
            return;
          }
          if (wantsRecording) {
            this.entry = { ...this.entry, resolvedWordRecording: result.recording || null,
              resolvedWordAudioLabel: result.recording ? result.wordAudioLabel : result.available ? '英式合成示范' : '' };
          }
          if (result.available === false) {
            this.audioState = {
              ...this.audioState,
              status: result.status === 'BUSY' ? 'busy' : result.status === 'RETRYABLE_ERROR' ? 'failed' : 'unavailable'
            };
            this.$message.info(result.reason || '暂无示范音');
            return;
          }
          this.audioState = { word: query, kind, cue: result.cue, positionMs: 0, status: 'ready' };
          this.audioUrl = 'data:' + result.mime + ';base64,' + result.data;
          await this.$nextTick();
          if (current() && this.$refs.audio) {
            await this.$refs.audio.play();
            if (current()) this.recordDictionaryActivity({ kind: 'AUDIO_STARTED', goal: activityGoal(kind) });
          }
        } catch (error) {
          if (!current()) return;
          this.audioState = { ...this.audioState, status: 'failed' };
          this.error(error);
        }
      },
      async recordDictionaryActivity(extra = {}) {
        if (!this.canStudy || !this.writable || !this.entry || this.disposed) return;
        const context = this.learningContext();
        const entry = this.entry;
        const event = {
          query: entry.query,
          reading: entry.selectedReading || 0,
          readingLabel: entry.language === 'zh' ? entry.pinyin || '' : '',
          goal: this.dictionaryTarget?.goal || 'meaning',
          ...extra,
          ageStage: context.ageStage,
          eventId: globalThis.crypto?.randomUUID?.() || Date.now() + '-' + Math.random().toString(16).slice(2)
        };
        try {
          await this.contextRequest(context, '/children/' + encodeURIComponent(context.childId) + '/dictionary-activity', 'POST', event);
          if (this.isLearningContext(context)) this.dictionaryActivityNotice = '';
        } catch (error) {
          if (this.isLearningContext(context)) this.dictionaryActivityNotice = '本次字词学习轨迹未保存：' + error.message;
        }
      }
    }
  };
}
