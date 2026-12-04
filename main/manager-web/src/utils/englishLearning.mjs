export function englishFrame(entry, mode, milliseconds, cue = null) {
  const word=String(entry?.query||'').toLowerCase();
  if(word.length>64||word.replace(/[^a-z]/g,'').length>32||!/^[a-z]+(?:['-][a-z]+)*(?: [a-z]+(?:['-][a-z]+)*)*$/.test(word))return null;
  const letters=[...word].map(x=>x===' '?'空格':x==="'"?'’':x.toUpperCase());
  const groups=Array.isArray(entry.graphemes)&&entry.graphemes.length<=16&&entry.graphemes.every(x=>typeof x==='string'&&/^[a-z_]{1,8}$/.test(x))?entry.graphemes:[];
  if(cue?.word===word&&cue.kind===mode&&Array.isArray(cue.steps)&&cue.steps.length>0&&cue.steps.length<=96){
    const elapsed=Math.max(0,Number(milliseconds)||0);
    const step=cue.steps.find(x=>Number.isInteger(x.startMs)&&Number.isInteger(x.endMs)&&x.startMs<=elapsed&&elapsed<x.endMs);
    if(!step||step.phase==='blend'){
      const ended=elapsed>=Math.max(...cue.steps.map(x=>x.endMs));
      const partType=mode==='phonics'?'phonics':'spell';
      const parts=partType==='phonics'?groups:letters;
      return {phase:'blend',parts:step?.phase==='blend'||ended?parts:[],index:Math.max(0,parts.length-1),joined:word,partType,completed:ended};
    }
    const parts=step.phase==='spell'?letters:step.phase==='phonics'?groups:[];
    if(!Number.isInteger(step.index)||step.index<0||step.index>=parts.length)return null;
    return {phase:step.phase,parts,index:step.index,joined:step.phase==='spell'?word.slice(0,step.index+1):word};
  }
  const spelling=mode==='overview'||mode==='spell',phonics=(mode==='overview'||mode==='phonics')&&groups.length>0;
  const spellMs=spelling?letters.length*750+800:0,phonicsMs=phonics?groups.length*950+800:0;
  let elapsed=Math.max(0,milliseconds)%(spellMs+phonicsMs+2000);
  if(mode==='phonics'&&!groups.length)return {phase:'unavailable',parts:[],index:0,joined:word};
  if(spelling&&elapsed<spellMs){const index=Math.min(letters.length-1,Math.floor(elapsed/750));return {phase:'spell',parts:letters,index,joined:word.slice(0,index+1)};}
  elapsed-=spellMs;
  if(phonics&&elapsed<phonicsMs)return {phase:'phonics',parts:groups,index:Math.min(groups.length-1,Math.floor(elapsed/950)),joined:word};
  return {phase:'blend',parts:[],index:0,joined:word};
}
