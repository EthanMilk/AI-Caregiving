<template>
  <div class="camera-preview">
    <el-button v-if="!session" size="small" icon="el-icon-video-camera" :loading="busy" @click="start">摄像头预览</el-button>
    <template v-else>
      <div class="camera-toolbar"><strong>摄像头预览</strong><el-button size="small" :loading="saving" :disabled="!image || frameBusy || saving" @click="savePhoto">拍照保存</el-button><el-button size="small" @click="stop">停止预览</el-button></div>
      <img v-if="image" :src="image" alt="设备摄像头实时画面" />
      <p v-else>正在获取画面…</p>
      <p>低帧率预览，2 分钟后自动关闭。关闭窗口即停止，服务端不保存画面。点击拍照仅将新拍画面保存到你的设备。</p>
    </template>
    <p v-if="error" role="alert">{{ error }}</p>
  </div>
</template>
<script>
import { getServiceUrl } from '@/apis/api';
import RequestService from '@/apis/httpRequest';
import { saveCameraPhoto } from '@/utils/cameraPhoto.mjs';
function request(mac,path,method){
  return new Promise((resolve,reject)=>RequestService.sendRequest()
    .url(`${getServiceUrl()}/device/camera/${encodeURIComponent(mac)}/preview${path}`).method(method)
    .success(res=>res.data?.code===0?resolve(res.data.data):reject(new Error(res.data?.msg||'预览未完成')))
    .fail(()=>reject(new Error('预览暂不可用，请检查权限和设备固件')))
    .networkFail(()=>reject(new Error('连接中断，预览已停止'))).send());
}
export default {
  props:{mac:{type:String,required:true},active:Boolean},
  data:()=>({session:null,image:'',error:'',busy:false,saving:false,frameBusy:false,nextCaptureAt:0,epoch:0,timer:null,expiryTimer:null}),
  watch:{mac(){this.stop();},active(value){if(!value)this.stop();}},
  mounted(){document.addEventListener('visibilitychange',this.visibility);},
  beforeDestroy(){this.stop();document.removeEventListener('visibilitychange',this.visibility);},
  methods:{
    visibility(){if(document.hidden)this.stop();},
    async start(){
      if(this.busy||!this.active)return;
      const epoch=++this.epoch,mac=this.mac;this.busy=true;this.error='';
      try{
        const value=await request(mac,'','POST');
        if(epoch!==this.epoch||!this.active){await request(mac,`/${value.id}`,'DELETE');return;}
        this.session={...value,mac};
        this.expiryTimer=setTimeout(()=>{if(epoch===this.epoch)this.stop();},Math.min(120000,Math.max(0,value.expiresAt-Date.now())));
        this.frame(epoch,mac);
      }catch(e){if(epoch===this.epoch)this.error=e.message;}
      finally{this.busy=false;}
    },
    async frame(epoch,mac){
      const session=this.session;if(!session||epoch!==this.epoch)return;
      this.frameBusy=true;
      try{
        if(Date.now()>=session.expiresAt){this.stop();return;}
        this.nextCaptureAt=Date.now()+session.intervalMs;
        const result=await request(mac,`/${session.id}/frame`,'POST');
        if(epoch!==this.epoch||!this.active)return;
        if(!result.waiting)this.image=result.image;
        this.timer=setTimeout(()=>this.frame(epoch,mac),session.intervalMs);
      }catch(e){if(epoch===this.epoch){this.stop();this.error=e.message;}}
      finally{if(epoch===this.epoch)this.frameBusy=false;}
    },
    async savePhoto(){
      const session=this.session,epoch=this.epoch;
      if(!session||!this.active||!this.image||this.frameBusy||this.saving)return;
      if(Date.now()>=session.expiresAt){this.stop();return;}
      clearTimeout(this.timer);this.timer=null;this.saving=true;this.error='';
      try{
        const deadline=Math.min(session.expiresAt,Date.now()+15000);
        while(Date.now()<deadline){
          const wait=Math.max(0,Math.min(session.intervalMs,this.nextCaptureAt-Date.now()));
          if(wait)await new Promise(resolve=>setTimeout(resolve,wait));
          if(epoch!==this.epoch||this.session!==session||!this.active)return;
          if(Date.now()>=deadline)break;
          // Capture again through the owner/consent-checked endpoint: a cached
          // frame must never bypass revocation, expiry or a device switch.
          this.nextCaptureAt=Date.now()+session.intervalMs;
          const result=await request(session.mac,`/${session.id}/frame`,'POST');
          if(epoch!==this.epoch||this.session!==session||!this.active)return;
          if(Date.now()>=deadline)break;
          // S31 performs capture on a worker and returns waiting on the first
          // poll. Keep this single capture loop bounded; do not restart preview.
          if(result.waiting)continue;
          saveCameraPhoto(result.image,result.capturedAt);
          this.image=result.image;
          return;
        }
        throw new Error('拍照等待已结束，请重新打开预览后再试');
      }catch(e){if(epoch===this.epoch){this.stop();this.error=e.message;}}
      finally{
        if(epoch===this.epoch){
          this.saving=false;
          if(this.session===session&&this.active)this.timer=setTimeout(()=>this.frame(epoch,session.mac),session.intervalMs);
        }
      }
    },
    stop(){
      const session=this.session,mac=session?.mac||this.mac;this.epoch++;clearTimeout(this.timer);clearTimeout(this.expiryTimer);
      this.timer=null;this.expiryTimer=null;this.session=null;this.image='';this.saving=false;this.frameBusy=false;this.nextCaptureAt=0;
      if(session)request(mac,`/${session.id}`,'DELETE').catch(()=>{});
    }
  }
};
</script>
<style scoped>
.camera-preview{margin:16px 0;color:#657795;font-size:12px}.camera-preview img{display:block;max-width:100%;max-height:360px;border-radius:8px;background:#eef3ff}.camera-toolbar{display:flex;gap:16px;align-items:center;margin-bottom:10px}.camera-toolbar strong{color:#344863}.camera-preview p{margin:8px 0}
</style>
