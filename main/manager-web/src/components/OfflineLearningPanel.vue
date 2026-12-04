<template>
  <div class="offline-learning">
    <el-button size="small" :loading="busy" @click="download">保存离线学习包</el-button>
    <template v-if="scope"><el-button size="small" :disabled="expired" @click="open">离线阅读</el-button><el-button size="small" :loading="busy" @click="sync">同步浏览记录</el-button><el-button type="text" @click="clear">清除本机内容</el-button></template>
    <p v-if="message" role="status">{{ message }}</p>
  </div>
</template>
<script>
import { educationRequest as request } from '@/apis/module/education';
import { savePack,savedPack,acknowledgePack,removePack } from '@/utils/offlineLearning.mjs';
export default {
  props:{childId:{type:String,required:true}},data:()=>({busy:false,scope:'',message:'',epoch:0,expired:false}),
  watch:{childId:{immediate:true,handler(){this.epoch++;this.scope='';this.message='';this.expired=false;this.restore();}}},beforeDestroy(){this.epoch++;},
  methods:{
    async restore(){const epoch=this.epoch,child=this.childId;if(!child)return;try{
      // Resolve scope using the authenticated child endpoint, never a last-used
      // browser key that could belong to a different account or child.
      const pack=await request(`/children/${child}/offline`);if(epoch!==this.epoch||this.scope)return;
      const row=await savedPack(pack.scope);if(epoch!==this.epoch||this.scope||!row)return;
      if(navigator.serviceWorker)await this.prepareShell();if(epoch!==this.epoch||this.scope)return;
      this.scope=pack.scope;this.expired=row.pack.expiresAt<=Date.now()||row.pack.grant!==pack.grant;
      this.message=this.expired?'本机学习包已过期或与当前设置不同，可先同步旧浏览记录，再重新保存；旧版或已清除的包需清除本机内容后重存。':`已找到本机学习包，可继续离线阅读；${row.pending.length} 条浏览记录待同步。`;
    }catch(e){/* No saved content is exposed if authenticated scope cannot be resolved. */}},
    async prepareShell(){
      if(!navigator.serviceWorker)throw new Error('离线打开需要通过本机 localhost 或 HTTPS 访问平台');
      const registration=await navigator.serviceWorker.register('/offline/sw.js',{scope:'/offline/'});
      await new Promise((resolve,reject)=>{
        const worker=registration.installing||registration.waiting;if(!worker||worker.state==='activated')return resolve();
        const finish=error=>{clearTimeout(timer);worker.removeEventListener('statechange',changed);error?reject(error):resolve();};
        const changed=()=>{if(worker.state==='activated')finish();else if(worker.state==='redundant')finish(new Error('离线页面准备失败'));};
        const timer=setTimeout(()=>finish(new Error('离线页面准备超时，请重试')),10000);worker.addEventListener('statechange',changed);changed();
      });
    },
    async download(){if(this.busy)return;const epoch=this.epoch,child=this.childId;this.busy=true;try{
      const pack=await request(`/children/${child}/offline`);if(epoch!==this.epoch)return;
      await this.prepareShell();
      if(epoch!==this.epoch)return;await savePack(pack);if(epoch!==this.epoch)return;this.scope=pack.scope;this.expired=false;this.message=`已保存 ${pack.grade} 年级基础文字，24小时内可离线阅读。联网朗读仍使用原台湾音色。`;
    }catch(e){if(epoch===this.epoch)this.message=e.message;}finally{this.busy=false;}},
    open(){if(this.scope&&!this.expired)window.open(`/offline/?scope=${encodeURIComponent(this.scope)}`,'_blank','noopener');},
    async sync(){if(this.busy||!this.scope)return;const epoch=this.epoch,scope=this.scope,child=this.childId;this.busy=true;try{const row=await savedPack(scope);if(!row||epoch!==this.epoch)return;const result=await request(`/children/${child}/offline/sync`,'POST',{scope,grant:row.pack.grant,revision:row.pack.revision,ageStage:row.pack.ageStage,events:row.pending});await acknowledgePack(scope,result.accepted);if(epoch===this.epoch)this.message=`已同步 ${result.accepted.length} 条离线浏览记录；未改动跨端书签和AI评分。`;}catch(e){if(epoch===this.epoch)this.message=e.message;}finally{this.busy=false;}},
    async clear(){const scope=this.scope,epoch=this.epoch;try{await this.$confirm('清除本机离线文字和未同步浏览记录？云端数据保留。','清除离线内容');if(epoch!==this.epoch)return;await removePack(scope);if(epoch===this.epoch){this.scope='';this.message='本机离线内容已清除';}}catch(e){if(epoch===this.epoch&&e?.message)this.message=e.message;}}
  }
};
</script>
<style scoped>.offline-learning{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:12px 0}.offline-learning p{width:100%;font-size:12px;color:#7889a7;margin:0;line-height:1.7}</style>
