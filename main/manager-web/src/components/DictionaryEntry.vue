<template>
  <article v-if="entry" class="dictionary-entry">
    <header class="entry-heading">
      <div><span class="entry-language">{{ entry.language==='zh'?'汉语字词':'English' }}</span><h2>{{ entry.query }}</h2><p class="entry-pronunciation">{{ entry.pinyin || entry.phonetic || '当前来源未提供读音' }}</p>
        <div v-if="entry.language==='zh' && entry.readings && entry.readings.length>1" class="entry-readings"><span>选择读音：</span><el-button v-for="(reading,i) in entry.readings" :key="i" size="mini" :type="i===entry.selectedReading?'primary':'default'" plain @click="$emit('reading',i)">{{ reading }}</el-button></div>
        <p v-if="entry.language==='zh' && singleCharacter" class="entry-meta">部首 {{ singleCharacter.radical || '—' }}<span v-if="strokeCount"> · {{ strokeCount }} 画</span></p>
      </div>
      <div class="entry-actions"><el-button v-if="entry.language==='en'" size="small" :loading="audioState && audioState.kind==='word' && audioState.status==='loading'" :disabled="!entry.wordAudioAvailable && !entry.lookupWordRecording" @click="$emit('audio','word')"><i class="el-icon-headset" /> {{ entry.resolvedWordAudioLabel || (entry.lookupWordRecording ? '听单词发音' : entry.wordAudioLabel) || '听单词' }}</el-button><template v-if="canSave"><el-select v-model="studyGoal" size="small" label="学习目标" aria-label="学习目标" class="study-goal" @change="targetChanged"><el-option v-for="goal in goals" :key="goal.id" :value="goal.id" :label="goal.label" /></el-select><el-button size="small" @click="$emit('save',target)">加入复习</el-button><el-button size="small" type="primary" plain @click="$emit('practice',target)">开始练习</el-button><el-button size="small" @click="$emit('plan',target)">加入计划</el-button></template></div>
    </header>
    <p v-if="entry.sourceHeadword && entry.sourceHeadword!==entry.query" class="entry-meta">来源词形：{{ entry.sourceHeadword }} · 已按完整词语匹配简繁体</p>
    <p v-if="entry.dictionaryNotice" class="entry-notice" role="status">{{ entry.dictionaryNotice }}</p>
    <el-tabs v-model="view" class="entry-tabs">
      <el-tab-pane label="释义与用法" name="meaning">
        <section v-if="entry.wordPronunciations && entry.wordPronunciations.length" class="entry-inflections">
          <h3>按用法听读音</h3>
          <p v-for="reading in entry.wordPronunciations" :key="reading.id">
            <el-button size="mini" plain @click="$emit('audio',{kind:'word',variant:reading.id})">听 {{ reading.phonetic }} · 合成示范</el-button>
            {{ reading.label }} · {{ reading.example }}
          </p>
        </section>
        <el-radio-group v-if="entry.language==='en' && chineseDefinitions.length && englishDefinitions.length" v-model="definitionLanguage" size="small" class="definition-languages"><el-radio-button label="zh">英汉释义</el-radio-button><el-radio-button label="en">英英释义</el-radio-button></el-radio-group>
        <p v-if="entry.language==='zh' && !chineseDefinitions.length && englishDefinitions.length" class="entry-meta">当前来源提供以下英文原释义，保留原文及出处。</p>
        <ol v-if="visibleDefinitions.length" class="sense-list" :start="(definitionPage-1)*6+1"><li v-for="(sense,i) in visibleDefinitions" :key="i"><div class="sense-meta"><span v-if="sense.headword && sense.headword!==entry.query && (i===0 || sense.headword!==visibleDefinitions[i-1].headword)">{{ sense.headword }}</span><span v-if="sense.reading">{{ sense.reading }}</span><span v-if="sense.partOfSpeech">{{ sense.partOfSpeech }}</span><span v-if="sense.source">{{ sense.source }}</span><span v-if="sense.teaching">项目教学短释义</span></div><p>{{ sense.text }}</p><details v-if="sense.examples && sense.examples.length" class="sense-examples"><summary>例句与用法</summary><div v-for="(example,n) in sense.examples" :key="n"><p>{{ example.text }}</p><p v-if="example.translation" class="muted">{{ example.translation }}</p></div></details></li></ol>
        <div v-else class="entry-empty"><p>尚未取得可核实的词义，先展示本地已有的基础资料。</p><p v-if="entry.pinyin || entry.phonetic">读音：{{ entry.pinyin || entry.phonetic }}</p><p v-if="singleCharacter">部首：{{ singleCharacter.radical || '来源未提供' }}<template v-if="strokeCount"> · {{ strokeCount }}画</template></p><el-button size="small" @click="$emit('retry',entry.query)">重新获取释义</el-button></div>
        <el-pagination v-if="selectedDefinitions.length>6" small :current-page="definitionPage" :page-size="6" :total="selectedDefinitions.length" layout="total, prev, pager, next" @current-change="definitionPage=$event" />
        <section v-if="entry.inflections && entry.inflections.length" class="entry-inflections"><h3>词形变化</h3><span v-for="(form,i) in entry.inflections" :key="i"><small>{{ form.label }}</small> {{ form.word }}</span></section>
      </el-tab-pane>
      <el-tab-pane :label="entry.language==='zh'?'拼音与笔顺':'拼写与拼读'" name="learning">
        <WordDemonstration v-if="view==='learning'" :entry="entry" :active="active && view==='learning'" :can-save="false" :audio-state="audioState" @audio="$emit('audio',$event)" @reading="$emit('reading',$event)" @stop-audio="$emit('stop-audio')" />
      </el-tab-pane>
      <el-tab-pane label="词条来源" name="sources">
        <section class="entry-sources" v-for="(source,i) in sources" :key="i"><h3>{{ source.name }}</h3><p><a v-if="safeLink(source.url)" :href="source.url" target="_blank" rel="noopener noreferrer">查看原始来源 <i class="el-icon-top-right" /></a></p><p>许可：{{ source.license || '以原始来源说明为准' }}</p><p v-if="source.version" class="muted">版本：{{ source.version }}</p></section>
        <section v-if="recording" class="entry-sources">
          <h3>{{ entry.resolvedWordAudioLabel || entry.wordAudioLabel }} · Wikimedia Commons</h3>
          <p>{{ recording.artist }}<template v-if="entry.wordRecording"> · 已转为单声道 WAV</template></p>
          <a :href="recording.url" target="_blank" rel="noopener noreferrer">查看原始录音</a>
          <span> · </span><a :href="recording.licenseUrl" target="_blank" rel="noopener noreferrer">{{ recording.license }}</a>
        </section>
        <p class="muted">读音、笔顺与教学素材：{{ entry.source }}</p><p class="muted">字典原文按来源保留；教学讲解、字母拼写与组合拼读分别呈现。未提供的媒体不会影响其他词条内容。</p>
      </el-tab-pane>
    </el-tabs>
  </article>
</template>
<script>
import WordDemonstration from './LearningWordCard.vue';
import { dictionaryDefinitions } from '../utils/dictionaryPresentation.mjs';
export default {
  name:'DictionaryEntry',components:{WordDemonstration},
  props:{entry:Object,canSave:Boolean,audioState:Object,initialTarget:Object,active:{type:Boolean,default:true}},
  data:()=>({view:'meaning',definitionLanguage:'zh',definitionPage:1,studyGoal:'meaning'}),
  computed:{
    recording(){return this.entry?.wordRecording || this.entry?.resolvedWordRecording;},
    definitions(){return dictionaryDefinitions(this.entry);},
    strokeCount(){return this.singleCharacter?.strokeCount || this.singleCharacter?.strokes?.length || 0;},
    chineseDefinitions(){return this.definitions.filter(s=>s.language==='zh');},
    englishDefinitions(){return this.definitions.filter(s=>s.language==='en');},
    selectedDefinitions(){if(this.entry?.language==='zh')return this.chineseDefinitions.length?this.chineseDefinitions:this.englishDefinitions;return this.definitionLanguage==='en'&&this.englishDefinitions.length?this.englishDefinitions:this.chineseDefinitions.length?this.chineseDefinitions:this.englishDefinitions;},
    visibleDefinitions(){return this.selectedDefinitions.slice((this.definitionPage-1)*6,this.definitionPage*6);},
    singleCharacter(){return this.entry?.characters?.length===1?this.entry.characters[0]:null;},
    sources(){return Array.isArray(this.entry?.dictionarySources)?this.entry.dictionarySources:[];},
    goals(){const values=[{id:'meaning',label:'词义与用法'}];if(this.entry?.language==='en'){if(this.entry.spellAudioAvailable!==false)values.push({id:'spell',label:'字母拼写'});if(this.entry.phonicsAvailable)values.push({id:'phonics',label:'字母组合'});}else{if(this.entry?.pinyin)values.push({id:'pinyin',label:'拼音'});if(this.singleCharacter?.strokes?.length)values.push({id:'stroke',label:'笔画知识'});}return values;},
    target(){return {query:this.entry?.query,language:this.entry?.language,reading:this.entry?.selectedReading||0,readingLabel:this.entry?.language==='zh'?this.entry.pinyin||'':'',goal:this.studyGoal};}
  },
  created(){this.restoreTarget();},
  watch:{
    entry(value,previous){
      if(value?.query!==previous?.query || value?.language!==previous?.language){
        this.view='meaning';
        this.definitionLanguage='zh';
        this.definitionPage=1;
        this.restoreTarget();
      }else if(value?.dictionaryDefinitions!==previous?.dictionaryDefinitions || value?.selectedReading!==previous?.selectedReading){
        this.definitionPage=1;
      }
    },
    initialTarget(){this.restoreTarget();},
    definitionLanguage(){this.definitionPage=1;},
    view(value){if(value!=='learning')this.$emit('stop-audio');else this.$emit('activity',{kind:'VIEW_DEMO',...this.target});}
  },
  methods:{safeLink(value){try{return new URL(value).protocol==='https:';}catch{return false;}},restoreTarget(){const wanted=this.initialTarget?.query===this.entry?.query?this.initialTarget.goal:'meaning';this.studyGoal=this.goals.some(goal=>goal.id===wanted)?wanted:'meaning';},targetChanged(){this.$emit('target',this.target);}}
};
</script>
<style scoped>
.entry-readings{display:flex;align-items:center;gap:7px;flex-wrap:wrap;margin:10px 0;font-size:12px;color:#8391aa}.entry-readings .el-button{margin:0}
.dictionary-entry{padding:8px 0 0;color:#23395d}.entry-heading{display:flex;justify-content:space-between;gap:18px;align-items:center;padding:6px 0 18px}.entry-heading h2{font-size:36px;line-height:1.3;margin:6px 0;overflow-wrap:anywhere}.entry-language{font-size:12px;color:#8795aa}.entry-pronunciation{font-size:16px;color:#5376b0;margin:8px 0}.entry-meta{font-size:13px;color:#72829b;margin:8px 0 0}.entry-actions{display:flex;gap:8px;flex-shrink:0}.entry-actions .el-button{margin:0}.entry-notice{border-radius:6px;background:#f5f7fc;color:#75839a;padding:10px 12px;font-size:12px;line-height:1.8}.definition-languages{margin:4px 0 12px}.sense-list{margin:10px 0 16px;padding-left:27px}.sense-list>li{padding:10px 12px 14px 5px;border-bottom:1px solid #edf0f7;line-height:1.9}.sense-list>li:last-child{border-bottom:0}.sense-list p{white-space:pre-line;overflow-wrap:anywhere;margin:5px 0}.sense-meta{display:flex;gap:12px;font-size:12px;color:#7a8da9}.sense-examples{font-size:13px;color:#516a90}.sense-examples summary{cursor:pointer;color:#4d77cc;margin-top:9px}.sense-examples>div{padding:4px 12px;border-left:2px solid #dce6fb;margin:10px 0}.entry-empty{padding:20px 0;color:#8b96a8;font-size:13px;line-height:1.9}.entry-inflections{padding:14px 0;border-top:1px solid #e7ecf6}.entry-inflections h3,.entry-sources h3{font-size:14px;margin:6px 0 12px}.entry-inflections>span{display:inline-block;margin:0 22px 10px 0;font-size:14px}.entry-inflections small{color:#8391aa;margin-right:7px}.entry-sources{padding:12px 0;border-bottom:1px solid #e7ecf6;font-size:13px;line-height:1.8}.entry-sources a{color:#386bff}.muted{color:#8491a8;font-size:12px;line-height:1.9;overflow-wrap:anywhere}.entry-tabs /deep/ .word-card{padding:14px;border-radius:8px}.entry-tabs /deep/ .word-top{display:none}@media(max-width:700px){.entry-heading{align-items:flex-start;flex-direction:column}.entry-heading h2{font-size:30px}.entry-actions{flex-wrap:wrap}}
</style>
<style scoped>.entry-actions{flex-wrap:wrap;justify-content:flex-end;max-width:430px}.study-goal{width:128px}@media(max-width:700px){.entry-actions{justify-content:flex-start;max-width:100%}}</style>
