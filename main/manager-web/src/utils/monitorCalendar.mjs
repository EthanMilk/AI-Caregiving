export const marks = [
  {key:'GREEN',label:'轻松分享',hint:'说到开心或放松的事',color:'#43895c'},
  {key:'ORANGE',label:'值得留意',hint:'表达了担心或困扰',color:'#b96b26'},
  {key:'RED',label:'优先核实',hint:'有需要及时核实的安全线索',color:'#ba4f5e'},
  {key:'UNKNOWN',label:'线索不足',hint:'尚无足够的感受线索',color:'#889486'}
];
export const pad = value => String(value).padStart(2,'0');
export function todayInBeijing(now = new Date()) { return new Date(now.getTime()+8*3600000).toISOString().slice(0,10); }
export function monthLength(date) { return new Date(Date.UTC(Number(date.slice(0,4)),Number(date.slice(5,7)),0)).getUTCDate(); }
export function shiftDate(value,step,mode) {
  const d=new Date(value+'T12:00:00Z');
  if(mode==='month'){
    const day=d.getUTCDate();d.setUTCDate(1);d.setUTCMonth(d.getUTCMonth()+step);
    d.setUTCDate(Math.min(day,monthLength(d.toISOString().slice(0,10))));
  }else d.setUTCDate(d.getUTCDate()+step);
  return d.toISOString().slice(0,10);
}
export function trendSlots(rows,date,mode,grain){
  const slots=[];
  function add(key,label,short){slots.push({key,label,short,rows:[],counts:{GREEN:0,ORANGE:0,RED:0,UNKNOWN:0}});}
  let indexOf;
  if(mode==='day'){
    const band=r=>Math.floor(Number(r.time.slice(0,2))/3);
    const bands=rows.map(band);
    const lo=bands.length?bands.reduce((a,b)=>Math.min(a,b)):2,hi=bands.length?bands.reduce((a,b)=>Math.max(a,b)):6;
    for(let i=lo;i<=hi;i++){
      const label=pad(i*3)+'–'+pad(i*3+3);add('h'+i,label+'时',label);
    }
    indexOf=row=>band(row)-lo;
  }else{
    const days=monthLength(date),dayToSlot=[];
    for(let first=1;first<=days;){
      const weekday=(new Date(date.slice(0,7)+'-'+pad(first)+'T12:00:00Z').getUTCDay()+6)%7;
      const last=grain==='day'?first:Math.min(days,first+6-weekday);
      const label=first===last?first+'日':first+'–'+last+'日';add('d'+first,label,label);
      for(let i=first;i<=last;i++)dayToSlot[i]=slots.length-1;
      first=last+1;
    }
    indexOf=row=>dayToSlot[Number(row.day.slice(8))];
  }
  for(const row of rows){const slot=slots[indexOf(row)];if(slot){slot.rows.push(row);slot.counts[row.grade]++;}}
  return slots;
}
export function topicTree(rows){
  const topics=new Map();
  for(const row of rows){
    if(!topics.has(row.topic))topics.set(row.topic,{label:row.topic,count:0,scenes:new Map()});
    const t=topics.get(row.topic);t.count++;
    if(!t.scenes.has(row.scene))t.scenes.set(row.scene,{label:row.scene,rows:[]});
    t.scenes.get(row.scene).rows.push(row);
  }
  return Array.from(topics.values(),t=>({...t,scenes:Array.from(t.scenes.values()).sort((a,b)=>b.rows.length-a.rows.length)}));
}
