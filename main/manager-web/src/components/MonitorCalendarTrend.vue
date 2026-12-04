<template>
  <div ref="plot" class="cal-plot" @mouseleave="hovered=null">
    <svg :viewBox="'0 0 '+width+' 170'" role="group" aria-label="按时段统计的对话段数折线图">
      <defs><linearGradient :id="gradientId" x2="0" y2="1"><stop stop-color="#abc68c" stop-opacity=".38"/><stop offset="1" stop-color="#d6e3c8" stop-opacity=".04"/></linearGradient></defs>
      <g v-for="tick in ticks" :key="'t'+tick"><line x1="25" :x2="width-23" :y1="y(tick)" :y2="y(tick)" stroke="#d7dccd" stroke-dasharray="3 5"/><text x="17" :y="y(tick)+4" text-anchor="end">{{ tick }}</text></g>
      <g v-for="(slot,i) in slots" :key="slot.key">
        <rect v-if="selected===slot.key" :x="left(i)" y="6" :width="right(i)-left(i)" height="135" rx="4" fill="#dce8d3" opacity=".66"/>
        <text v-if="labelAt(i)" :x="x(i)" y="162" text-anchor="middle">{{ slot.short }}</text>
      </g>
      <path v-for="(fill,i) in areas" :key="'a'+i" :d="fill" :fill="'url(#'+gradientId+')'"/>
      <g v-for="s in series" :key="s.key" :stroke="s.color">
        <path v-for="(piece,i) in s.parts" :key="'p'+i" :d="line(piece)" fill="none" stroke-width="2.4" :stroke-dasharray="s.key==='ORANGE'?'6 5':s.key==='RED'?'2 5':null" stroke-linecap="round" stroke-linejoin="round"/>
        <g v-for="p in s.points" :key="p.i" :transform="'translate('+p.x+' '+p.y+')'">
          <circle v-if="s.key==='GREEN'" r="3.8" fill="#fffefa" stroke-width="2"/>
          <path v-else-if="s.key==='ORANGE'" d="M0 -4 L4 0 L0 4 L-4 0 Z" :fill="s.color"/>
          <rect v-else x="-3" y="-3" width="6" height="6" rx="1" :fill="s.color"/>
        </g>
      </g>
      <rect v-for="(slot,i) in slots" :key="'hit'+slot.key" :x="left(i)" y="2" :width="right(i)-left(i)" height="162" fill="transparent" role="button" tabindex="0" class="cal-hit"
        :aria-label="slot.label+'，'+slot.rows.length+'段对话'" :aria-pressed="selected===slot.key?'true':'false'"
        @mouseenter="hovered=i" @focus="hovered=i" @blur="hovered=null" @click="$emit('select',slot)" @keydown.enter.prevent="$emit('select',slot)" @keydown.space.prevent="$emit('select',slot)"/>
    </svg>
    <div v-if="tooltip" class="cal-tooltip" :style="{left: Math.max(0,Math.min(width-194,x(hovered)-90))+'px'}">
      <strong>{{ tooltip.label }} · {{ tooltip.rows.length }} 段对话</strong>
      <span v-if="tooltip.rows.length">{{ tooltipText }}</span><span v-else>暂无对话记录</span>
    </div>
  </div>
</template>
<script>
import { marks } from '@/utils/monitorCalendar.mjs';
export default {
  name:'MonitorCalendarTrend',
  props:{slots:{type:Array,required:true},grade:{type:String,default:''},selected:{type:String,default:''}},
  data:()=>({width:575,hovered:null}),
  computed:{
    gradientId(){return 'monitor-cal-fill-'+this._uid;},
    visible(){return marks.filter(m=>!this.grade||m.key===this.grade);},
    maxValue(){return this.slots.reduce((n,s)=>Math.max(n,...this.visible.map(m=>s.counts[m.key])),1);},
    step(){return Math.max(1,Math.ceil(this.maxValue/3));},
    maxY(){return Math.max(this.step*2,Math.ceil(this.maxValue/this.step)*this.step);},
    ticks(){return Array.from({length:this.maxY/this.step+1},(_,i)=>i*this.step);},
    series(){return this.visible.slice().reverse().map(m=>{
      const parts=[],points=[];let part=[];
      this.slots.forEach((slot,i)=>{
        if(!slot.rows.length){if(part.length)parts.push(part);part=[];return;}
        const p={i,x:this.x(i),y:this.y(slot.counts[m.key])};part.push(p);points.push(p);
      });
      if(part.length)parts.push(part);return {...m,parts,points};
    });},
    areas(){const s=this.series.find(m=>m.key==='GREEN');return s?s.parts.filter(p=>p.length>1).map(p=>this.line(p)+' L'+p[p.length-1].x+',141 L'+p[0].x+',141 Z'):[];},
    tooltip(){return this.hovered==null?null:this.slots[this.hovered];},
    tooltipText(){return this.visible.map(m=>m.label+' '+this.tooltip.counts[m.key]).join(' · ');}
  },
  mounted(){this.resize();if(typeof ResizeObserver!=='undefined'){this.observer=new ResizeObserver(this.resize);this.observer.observe(this.$refs.plot);}else window.addEventListener('resize',this.resize);},
  beforeDestroy(){if(this.observer)this.observer.disconnect();else window.removeEventListener('resize',this.resize);},
  methods:{
    resize(){if(this.$refs.plot)this.width=Math.max(240,this.$refs.plot.clientWidth||575);},
    y(n){return 141-122*n/this.maxY;},
    x(i){return this.slots.length<2?this.width/2:25+(this.width-48)*i/(this.slots.length-1);},
    left(i){return i?(this.x(i)+this.x(i-1))/2:5;},right(i){return i+1<this.slots.length?(this.x(i)+this.x(i+1))/2:this.width-4;},
    line(points){return points.map((p,i)=>(i?'L':'M')+p.x+','+p.y).join(' ');},
    labelAt(i){return this.slots.length<10||i===0||i===this.slots.length-1||((i+1)%5===0&&this.slots.length-i>2);}
  }
};
</script>
