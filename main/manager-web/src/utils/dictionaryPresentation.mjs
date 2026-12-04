export const dictionaryExamples = Object.freeze([
  {query:'明',kind:'中文',hint:'拼音与笔顺',glyph:'明'},
  {query:'苹果',kind:'中文',hint:'图示与笔顺',image:'/education/illustrations/apple.png'},
  {query:'学习',kind:'中文',hint:'逐字拼音',glyph:'学'},
  {query:'cat',kind:'英文',hint:'字母与拼读',image:'/education/illustrations/cat.png'},
  {query:'ship',kind:'英文',hint:'sh → i → p',image:'/education/illustrations/ship.png'},
  {query:'banana',kind:'英文',hint:'拼写与音节',image:'/education/illustrations/banana.png'}
]);
const picture = value => /^\/education\/illustrations\/[a-z]{1,32}\.png$/.test(value || '');
export function dictionaryContent(entry) {
  if (!entry) return {available:[],missing:[]};
  const cap = entry.capabilities || {};
  const meaning = typeof cap.curatedMeaning === 'boolean' ? cap.curatedMeaning : !!entry.meaningZh && !/^暂无/.test(entry.meaningZh);
  let fields;
  if (entry.language === 'zh') {
    const characters = entry.characters || [];
    fields = [
      ['拼音图示',characters.some(c => !!c.pinyinDiagram?.syllable)],
      ['笔顺过程图',characters.some(c => c.strokes?.length > 0)],
      ['中文短释义',meaning],['词义配图',picture(entry.illustrationUrl)]
    ];
  } else {
    fields = [['字母拼写图',entry.letters?.length > 0],['整词示范音',entry.wordAudioAvailable === true],
      ['组合拼读',entry.phonicsAvailable === true],['中文短释义',meaning],['词义配图',picture(entry.illustrationUrl)]];
  }
  return {available:fields.filter(([,ok]) => ok).map(([label]) => label),missing:fields.filter(([,ok]) => !ok).map(([label]) => label)};
}
export function dictionaryFailure(error) {
  const message = error?.message || '词典查询暂未完成，请重试。';
  return {status:/暂未收录|未找到(?:这个|该|相关)?词条|词条不存在/.test(message) ? 'empty' : 'error',message};
}
export function dictionaryDefinitions(entry) {
  if(Array.isArray(entry?.dictionaryDefinitions))return entry.dictionaryDefinitions.filter(s=>typeof s?.text==='string'&&s.text.trim());
  const result=[];
  if(entry?.meaningZh&&!/^暂无/.test(entry.meaningZh))result.push({text:entry.meaningZh,language:'zh',examples:[]});
  for(const meaning of entry?.definitions||[])for(const d of meaning.definitions||[])if(d.definition)result.push({text:d.definition,language:'en',partOfSpeech:meaning.partOfSpeech,examples:d.example?[{text:d.example}]:[]});
  if(!result.length)for(const sense of entry?.senses||[])if(sense.definitionEn)result.push({text:sense.definitionEn,language:'en',reading:sense.pinyin||'',examples:[],source:'CC-CEDICT 原始英文释义'});
  if(!result.length&&entry?.characters?.length===1&&entry.characters[0].definitionEn)result.push({text:entry.characters[0].definitionEn,language:'en',examples:[],source:'Make Me a Hanzi 原始英文释义'});
  return result;
}
export function englishLookupKey(value) {
  const key=(value || '').normalize('NFKC').trim().toLowerCase().replace(/’/g,"'").replace(/[‐‑]/g,'-').replace(/\s+/g,' ');
  return key==='a.m'||key==='p.m'?key+'.':key;
}
