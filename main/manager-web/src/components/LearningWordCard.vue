<template>
  <article class="word-card" v-if="entry">
    <div class="word-top"><div><h2>{{ entry.query }}</h2><p>{{ entry.pinyin || entry.phonetic }}</p></div><el-button v-if="canSave" size="small" @click="$emit('save', entry.query)">加入复习</el-button></div>
    <section class="dictionary-coverage" aria-label="词条可用内容"><div v-if="content.available.length" class="coverage-available"><span>已提供</span><span v-for="label in content.available" :key="label" class="coverage-chip">{{ label }}</span></div><p v-if="content.missing.length" class="coverage-missing">当前词条暂无：{{ content.missing.join('、') }}。其他可用内容仍可查看。</p></section>
    <template v-if="entry.language === 'zh'">
      <el-select v-if="entry.readings && entry.readings.length>1" :value="entry.selectedReading || 0" size="small" @change="$emit('reading',$event)"><el-option v-for="(reading,i) in entry.readings" :key="i" :label="reading" :value="i" /></el-select>
      <div class="character-picker" v-if="entry.characters && entry.characters.length > 1"><el-radio-group v-model="characterIndex" size="small"><el-radio-button v-for="(ch,i) in entry.characters" :key="i" :label="i">{{ ch.character }}</el-radio-button></el-radio-group></div>
      <section v-if="character && character.pinyinDiagram && character.pinyinDiagram.syllable" class="pinyin-panel" aria-label="当前汉字的拼音组成和声调">
        <img v-if="illustration" :src="illustration" :alt="entry.meaningZh" class="word-illustration" />
        <div><h3>{{ character.character }} · {{ character.pinyinDiagram.syllable }}</h3>
          <div class="phonics"><span v-if="character.pinyinDiagram.initial"><strong>{{ character.pinyinDiagram.initial }}</strong><small>声母</small></span><b v-if="character.pinyinDiagram.initial">＋</b><span><strong>{{ character.pinyinDiagram.final || character.pinyinDiagram.base }}</strong><small>{{ character.pinyinDiagram.kind==='whole'?'整体认读':'韵母' }}</small></span><b>→</b><span><strong>{{ character.pinyinDiagram.syllable }}</strong><small>{{ character.pinyinDiagram.toneLabel }}</small></span></div>
          <svg class="tone-diagram" viewBox="0 0 160 55" role="img" :aria-label="character.pinyinDiagram.toneLabel"><path d="M10 12H150M10 25H150M10 38H150" stroke="#dce4f4"/><path :d="tonePath" fill="none" stroke="#386bff" stroke-width="4" stroke-linecap="round"/></svg>
          <p class="source">{{ character.pinyinDiagram.kind==='whole'?'整体认读音节，直接读完整音节。':'图示区分声母和韵母，示范音播放完整音节。' }}</p>
          <p v-if="character.pinyinDiagram.note" class="source">{{ character.pinyinDiagram.note }}</p>
          <el-button size="small" :disabled="!character.pinyinAudioAvailable" @click="$emit('audio',{kind:'pinyin',key:character.pinyinDiagram.key})">{{ character.pinyinAudioExample?'听词中轻声':'听拼音' }}</el-button><span v-if="character.pinyinAudioExample" class="source"> 示范词「{{ character.pinyinAudioExample }}」</span><span v-else-if="!character.pinyinAudioAvailable" class="source"> 暂无此声调的独立录音</span>
        </div>
      </section>
      <div class="hanzi-layout" v-if="character && character.strokes.length">
        <svg class="hanzi" viewBox="0 0 1024 1024" role="img" :aria-label="character.character + '的笔顺'">
          <path d="M512 0V1024M0 512H1024M0 0L1024 1024M1024 0L0 1024" stroke="#dae2f2" stroke-width="3" stroke-dasharray="12 12" />
          <g transform="translate(0,900) scale(1,-1)"><path v-for="(stroke,i) in character.strokes" :key="i" :d="stroke" :fill="i < strokeIndex ? '#386bff' : '#e5eaf5'" /></g>
        </svg>
        <div><p>{{ (character.pinyin || []).join(' / ') }}</p><p>部首：{{ character.radical || '—' }} · 共 {{ character.strokes.length }} 笔</p><p>当前 {{ strokeIndex }} / {{ character.strokes.length }} 笔</p><el-button size="small" @click="replay">重播</el-button><el-button size="small" @click="nextStroke">下一笔</el-button></div>
      </div>
      <section v-if="character && character.strokes.length" class="stroke-history">
        <h3>笔顺过程图</h3>
        <div class="stroke-history-grid"><figure v-for="step in strokeFrames" :key="step"><svg viewBox="0 0 1024 1024" role="img" :aria-label="character.character+'写到第'+step+'笔的字形'"><g transform="translate(0,900) scale(1,-1)"><path v-for="(stroke,i) in character.strokes.slice(0,step)" :key="i" :d="stroke" :fill="i===step-1?'#e85c50':'#386bff'" /></g></svg><figcaption>第 {{ step }} 笔</figcaption></figure></div>
        <el-pagination v-if="character.strokes.length>12" small :current-page="processPage" :page-size="12" :total="character.strokes.length" layout="prev, pager, next" @current-change="processPage=$event" />
      </section>
      <p v-if="character && !character.strokes.length" class="source">当前字暂无笔顺数据，已显示可用的拼音与释义。</p>
      <p>{{ entry.meaningZh }}</p>
      <details v-if="entry.senses && entry.senses.length"><summary>读音与来源释义</summary><p v-for="(sense,i) in entry.senses" :key="i"><strong>{{ sense.pinyin }}</strong> · {{ sense.definitionEn }}</p></details>
    </template>
    <template v-else>
      <p class="spelling">{{ (entry.letters || []).join(' · ') }}</p><p>{{ entry.meaningZh }}</p>
      <section v-if="englishDiagram" class="english-diagram" aria-label="英文拼写和拼读过程图">
        <img v-if="illustration" :src="illustration" :alt="entry.meaningZh" class="word-illustration" />
        <div class="english-diagram-body"><h3>{{ diagramHeading }}</h3>
          <div class="phonics english-parts"><template v-for="(part,i) in englishDiagram.parts"><span :key="'part'+i" :class="{active:englishDiagram.phase==='blend'||i===englishDiagram.index,complete:englishDiagram.phase!=='blend'&&i<englishDiagram.index}"><strong>{{ part }}</strong><small v-if="isPhonicsDiagram">/{{ entry.phonemes[i] }}/</small></span><b v-if="i<englishDiagram.parts.length-1" :key="'arrow'+i" class="english-arrow" aria-hidden="true">→</b></template></div>
          <p class="english-joined"><span v-for="(letter,n) in englishDiagram.joined" :key="n" :class="{'linked-letter':isPhonicsDiagram && englishDiagram.phase!=='blend' && (entry.graphemePositions || [])[englishDiagram.index] && entry.graphemePositions[englishDiagram.index].includes(n)}">{{ letter }}</span></p><p class="source">{{ englishDiagram.phase==='spell'?'按字母名称拼写':isPhonicsDiagram?'高亮字母对应当前组合；带下划线的组合跨过中间字母。':'字母名称与单词发音不同' }}</p>
        </div>
      </section>
      <div class="word-audio"><el-button size="small" :loading="audioState && audioState.kind==='word' && audioState.status==='loading'" :disabled="!entry.wordAudioAvailable && !entry.lookupWordRecording" @click="playEnglish('word')">{{ entry.resolvedWordAudioLabel || (entry.lookupWordRecording ? '听单词发音' : entry.wordAudioLabel) || '听单词' }}</el-button><el-button size="small" :disabled="!entry.spellAudioAvailable" @click="playEnglish('spell')">听拼写</el-button><el-button size="small" :disabled="!entry.phonicsAvailable" @click="playEnglish('phonics')">听拼读</el-button></div>
      <p class="source">{{ entry.teachingNote }}<span v-if="!entry.phonicsAvailable"> 暂无已编排的分组拼读；可查看拼写并听可用的整词示范。</span><span v-if="!illustration"> 当前词暂无专属词义配图。</span></p>
      <details v-if="entry.definitions && entry.definitions.length"><summary>词典释义与例句</summary><div v-for="(meaning,i) in entry.definitions" :key="i"><p><strong>{{ meaning.partOfSpeech }}</strong></p><p v-for="(definition,n) in (meaning.definitions || []).slice(0,3)" :key="n">{{ definition.definition }} <span v-if="definition.example">例：{{ definition.example }}</span></p></div></details>
    </template>
    <p class="source">{{ entry.source }}</p><p v-if="illustration" class="source">词义配图：<a href="https://github.com/googlefonts/noto-emoji" target="_blank" rel="noopener noreferrer">Noto Emoji</a></p><p v-if="entry.entryLicense || entry.audioLicense" class="source"><span v-if="entry.entryLicense">词条许可：{{ entry.entryLicense.name }} </span><span v-if="entry.audioLicense">发音许可：{{ entry.audioLicense.name }}</span></p><p class="source">{{ entry.notice }}</p>
    <p v-if="audioState" class="source" aria-live="polite">{{ ({loading:'示范音加载中',ready:'示范音就绪',playing:'正在播放，图示按声音高亮',paused:'已暂停，图示保持当前位置',completed:'本次示范已完成',failed:'示范音暂时加载或播放失败，可重试',busy:'示范音服务繁忙，请稍后重试',unavailable:'当前示范音不可用'})[audioState.status] }}</p>
    <p v-if="entry.language==='zh'" class="source">拼音录音：Chen Wang / Hugo Lopez，<a href="https://github.com/hugolpz/audio-cmn" target="_blank" rel="noopener noreferrer">audio-cmn（CC BY-SA）</a>。</p>
  </article>
</template>
<script>
import { englishFrame } from '../utils/englishLearning.mjs';
import { dictionaryContent } from '../utils/dictionaryPresentation.mjs';
export default {
  props: { entry: Object, canSave: Boolean, audioState: Object, active: {type:Boolean,default:true} },
  data: () => ({ characterIndex: 0, strokeIndex: 0, processPage:1, timer: null,englishMode:'overview',englishElapsed:0 }),
  computed: { content(){return dictionaryContent(this.entry);}, isPhonicsDiagram(){return this.englishDiagram?.phase==='phonics'||this.englishDiagram?.partType==='phonics';},diagramHeading(){const d=this.englishDiagram;if(!d)return '';if(d.phase==='spell')return '逐步拼写';if(d.phase==='phonics')return '组合拼读';if(d.phase==='unavailable')return '暂无组合示范';if(this.isPhonicsDiagram)return d.completed?'组合拼读 · 已完成':'组合拼读 · 合起来读';return this.audioState?.kind==='spell'?'字母拼写 · 合起来读':'整词读音与拼写示意';}, tonePath(){return ({1:'M25 12H135',2:'M25 38L135 12',3:'M25 25L75 45L135 16',4:'M25 12L135 42',5:'M70 27H90'})[this.character?.pinyinDiagram?.tone]||'M70 27H90';}, character() { return this.entry?.characters?.[this.characterIndex]; }, illustration(){return /^\/education\/illustrations\/[a-z]{1,32}\.png$/.test(this.entry?.illustrationUrl||'')?this.entry.illustrationUrl:'';},englishDiagram(){if(this.entry?.language!=='en')return null;const audio=this.audioState;return audio?.word===this.entry.query&&audio.cue?englishFrame(this.entry,audio.kind,audio.positionMs,audio.cue):englishFrame(this.entry,this.englishMode,this.englishElapsed);},strokeFrames(){const start=(this.processPage-1)*12;return Array.from({length:Math.min(12,Math.max(0,(this.character?.strokes?.length||0)-start))},(_,i)=>start+i+1);} },
  watch: { active(value){if(value)this.replay();else clearInterval(this.timer);}, entry(value,previous) { this.characterIndex = value?.query===previous?.query?Math.min(this.characterIndex,(value?.characters?.length||1)-1):0; this.processPage=1; this.replay(); }, characterIndex() { this.$emit('stop-audio');this.processPage=1; this.replay(); } },
  mounted() { this.replay(); }, beforeDestroy() { clearInterval(this.timer); },
  methods: {
    replay() { clearInterval(this.timer); if(!this.active)return; this.strokeIndex = 0; if(this.entry?.language==='en'){this.replayEnglish('overview');return;} if (this.character?.strokes?.length) this.timer = setInterval(() => { if (this.strokeIndex >= this.character.strokes.length) clearInterval(this.timer); else this.strokeIndex++; }, 600); },
    replayEnglish(mode){clearInterval(this.timer);if(!this.active)return;this.englishMode=mode;this.englishElapsed=0;const started=Date.now();this.timer=setInterval(()=>{this.englishElapsed=Date.now()-started;},150);},
    playEnglish(mode){if(!this.active)return;clearInterval(this.timer);this.englishMode=mode;this.englishElapsed=0;this.$emit('audio',mode);},
    nextStroke() { clearInterval(this.timer); if (this.character) this.strokeIndex = Math.min(this.strokeIndex + 1, this.character.strokes.length); }
  }
};
</script>
<style scoped>
.word-top{gap:14px}.word-top>div{min-width:0}.word-top h2,.word-top p,.spelling{overflow-wrap:anywhere;word-break:break-word}.word-top>.el-button{flex-shrink:0}
.dictionary-coverage{border-top:1px solid #e5eaf4;border-bottom:1px solid #e5eaf4;padding:12px 0;margin:14px 0 18px;font-size:12px;color:#647b9d}.coverage-available{display:flex;align-items:center;gap:7px;flex-wrap:wrap}.coverage-available>span:first-child{margin-right:3px}.coverage-chip{background:#eff4ff;border:1px solid #e0e8f7;border-radius:4px;padding:2px 7px;color:#536f9a}.coverage-missing{font-size:12px;line-height:1.8;color:#8a7962;margin:8px 0 0;overflow-wrap:anywhere}

.linked-letter{color:#fff;background:#386bff;border-radius:4px;padding:1px 2px}
.pinyin-panel{display:flex;gap:20px;align-items:center;border:1px solid #e0e7f5;border-radius:12px;background:#f8faff;padding:18px;margin:18px 0}.pinyin-panel h3{margin:0}.pinyin-panel .phonics{align-items:center;flex-wrap:wrap}.tone-diagram{width:160px;height:55px}.pinyin-panel small{color:#8391aa}@media(max-width:700px){.pinyin-panel{flex-direction:column;align-items:flex-start}}
.english-diagram{display:flex;align-items:center;gap:24px;padding:20px;border:1px solid #e0e7f5;border-radius:12px;background:#f8faff;margin:18px 0}.word-illustration{width:104px;height:104px;object-fit:contain;flex-shrink:0}.english-diagram-body{min-width:0;flex:1}.english-diagram h3{margin:0;color:#23395d;font-size:15px}.english-parts{align-items:center;flex-wrap:wrap}.english-parts .active{background:#386bff;color:#fff}.english-parts .active small{color:#fff}.english-parts .complete{background:#dce8ff}.english-arrow{font-weight:normal;color:#7798d8}.english-joined{margin:8px 0;font-size:26px;color:#386bff;word-break:break-word}@media(max-width:700px){.english-diagram{flex-direction:column;gap:12px}.english-diagram-body{width:100%}}
.stroke-history{margin:22px 0}.stroke-history h3{font-size:15px}.stroke-history-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(80px,1fr));gap:10px}.stroke-history figure{margin:0;border:1px solid #e0e7f5;border-radius:8px;padding:8px;background:#fbfcff;text-align:center}.stroke-history svg{display:block;width:100%;max-height:90px}.stroke-history figcaption{font-size:12px;color:#617393;margin-top:6px}
.word-card{border:1px solid #e0e7f5;border-radius:16px;padding:24px;background:#fff}.word-top{display:flex;justify-content:space-between;align-items:center}.word-top h2{margin:0;font-size:32px;color:#23395d}.word-top p{color:#5470a6}.hanzi-layout{display:flex;align-items:center;gap:28px;margin:20px 0}.hanzi{width:200px;height:200px;border:1px solid #dce4f4;border-radius:8px;background:#fbfcff}.character-picker{margin-top:14px}.spelling{letter-spacing:3px;font-size:25px;color:#386bff}.phonics{display:flex;gap:10px;margin:18px 0}.phonics span{display:flex;flex-direction:column;align-items:center;min-width:46px;padding:12px;background:#f1f5ff;border-radius:10px}.phonics small{margin-top:8px;color:#617393}.word-audio{display:flex;gap:8px;margin:14px 0}details{margin-top:18px;line-height:1.8}summary{cursor:pointer;color:#386bff}.source{font-size:12px;color:#8491a8;line-height:1.7}@media(max-width:700px){.hanzi-layout{flex-direction:column;gap:10px}}
</style>
