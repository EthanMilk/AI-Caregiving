<template>
  <el-dialog title="设备运行诊断" :visible="visible" @close="$emit('update:visible', false)" width="1000px" append-to-body custom-class="device-diagnostics-dialog">
    <div class="diagnostics-content" v-loading="loading && !data">
      <div class="diagnostics-toolbar"><code>{{ mac }}</code><el-button size="small" icon="el-icon-refresh" :loading="loading" @click="load">刷新</el-button></div>
      <el-alert v-if="error" :title="error" type="warning" :closable="false" show-icon />
      <CameraPreview v-if="!childId" :mac="mac" :active="visible" />
      <template v-if="data">
        <div class="connection-summary"><el-tag :type="presenceType(error ? 'UNAVAILABLE' : data.presence)">{{ presenceLabels[error ? 'UNAVAILABLE' : data.presence] || '暂无法确认' }}</el-tag><span v-if="data.state.reason">{{ reasonLabels[data.state.reason] || '连接结束' }}</span></div>
        <div class="diagnostic-facts"><div>连接建立 <strong>{{ time(data.state.started_at) }}</strong></div><div>最近通信 / Pong <strong>{{ time(data.state.last_seen_at) }}</strong></div><div>最近业务消息 <strong>{{ time(data.state.last_activity_at) }}</strong></div></div>
        <p class="diagnostic-note">这里显示 WebSocket 语音会话状态，与 MQTT 通话状态分别记录。语音未连接可能是设备正在待命；状态过期时无法确认设备是否在线。</p>
        <div v-if="!childId" class="diagnostic-facts">
          <el-button size="small" :loading="hardwareLoading" @click="loadHardware">读取设备电量和网络</el-button>
          <template v-if="hardware && hardware.available">
            <div>电量 <strong>{{ hardware.batteryPercent == null ? '设备未上报' : hardware.batteryPercent + '%' }}<template v-if="hardware.charging"> · 充电中</template></strong></div>
            <div>网络 <strong>{{ networkLabels[hardware.networkType] || '设备未上报' }}<template v-if="signalLabels[hardware.networkSignal]"> · {{ signalLabels[hardware.networkSignal] }}</template></strong></div>
          </template>
          <p v-if="hardwareError" class="diagnostic-note">{{ hardwareError }}</p>
        </div>
        <div class="diagnostic-section"><h3>最近故障与恢复</h3><p v-if="!data.faults.length" class="diagnostic-note">最近 7 天暂无已上报的故障；设备未接入或上报中断时也可能没有记录。</p><ul v-else class="fault-list"><li v-for="fault in data.faults" :key="fault.id"><time>{{ time(fault.at) }}</time><span>{{ faultLabels[fault.code] || '未知故障' }}</span><code>{{ fault.code }}</code></li></ul></div>
        <div class="diagnostic-section"><h3>分段耗时</h3><p class="diagnostic-note">{{ data.stats.window }}。有效样本 {{ data.stats.sampleCount }} 轮；首包 P50 {{ duration(data.stats.p50Ms) }}，P95 {{ duration(data.stats.p95Ms) }}。</p>
          <p v-if="data.stats.deviceTiming" class="diagnostic-note">
            最近 {{ data.stats.deviceTiming.total }} 轮普通语音问答中，板端确认 1 秒内写入 {{ data.stats.deviceTiming.within }} 轮，缺少计时 {{ data.stats.deviceTiming.unmeasured }} 轮。
            <template v-if="data.stats.deviceTiming.withinTwo != null">2 秒内 {{ data.stats.deviceTiming.withinTwo }}/{{ data.stats.deviceTiming.total }} 轮，超过 3 秒 {{ data.stats.deviceTiming.overThree }} 轮。<template v-if="data.stats.deviceTiming.measured">板端中位 {{ duration(data.stats.deviceTiming.p50Ms) }}，P95 {{ duration(data.stats.deviceTiming.p95Ms) }}，最慢 {{ duration(data.stats.deviceTiming.maxMs) }}。</template>
              无首包记录 {{ data.stats.deviceTiming.noStart }} 轮，错误 {{ data.stats.deviceTiming.errors }} 轮。首包前打断 {{ data.stats.deviceTiming.interruptedBefore }} 轮，仅发包时打断 {{ data.stats.deviceTiming.interruptedSent }} 轮，板端已写入后打断 {{ data.stats.deviceTiming.interruptedAfter }} 轮。</template>
          </p>
          <div class="timing-scroll"><table class="timing-table"><thead><tr><th>时间 / 输入</th><th>结果</th><th>板端首帧写入</th><th>合成音色 / 来源</th><th v-for="metric in metrics" :key="metric.key">{{ metric.label }}</th></tr></thead><tbody><tr v-for="turn in data.turns" :key="turn.id"><td>{{ time(turn.at) }}<small>{{ turn.source === 'AUDIO' ? '语音输入' : '文字 / 唤醒' }} · {{ replyKindLabels[turn.replyKind] || '未分类' }}</small></td><td>{{ outcomeLabels[turn.outcome] || turn.outcome }}</td>
            <td>{{ turn.deviceWriteMs != null ? duration(turn.deviceWriteMs) : turn.outputWritten ? '已输出' : turn.expectsPlayback ? '未确认' : '—' }}</td>
            <td>{{ turn.voice || '—' }}<small>{{ audioSources[turn.audioSource] || '' }}</small></td><td v-for="metric in metrics" :key="metric.key">{{ duration(turn.durations[metric.key]) }}</td></tr><tr v-if="!data.turns.length"><td :colspan="metrics.length + 4">暂无对话测量数据，接入设备并完成一轮对话后自动更新。</td></tr></tbody></table></div>
          <p class="diagnostic-note">采集时长包含前置和尾部静音。判停静音按音频采样计算，起点是 VAD 判定的末次有效语音。服务端判停耗时从处理该语音帧或收到停止消息起算，包含收包及处理等待。判停至下发以服务端首次成功发包为终点。旧记录缺少采样计时的列显示为 —。</p>
          <p class="diagnostic-note">板端首帧写入以设备向音频接口写入第一帧有声数据为准。实际停口与扬声器出声需用现场同录核对。各列有重叠。</p>
        </div>
      </template>
    </div>
  </el-dialog>
</template>

<script>
import { getDeviceDiagnostics, getDeviceHardwareStatus } from '@/apis/module/deviceDiagnostics';
import CameraPreview from './CameraPreview.vue';
import { presenceLabels, presenceType, reasonLabels, faultLabels, outcomeLabels, duration, diagnosticTime } from '@/utils/deviceDiagnostics.mjs';
export default {
  components:{CameraPreview},
  props: { visible: Boolean, mac: {type:String,default:''}, childId: {type:String,default:''} },
  data() { return {data:null,error:'',loading:false,timer:null,requestId:0,hardware:null,hardwareLoading:false,hardwareError:'',hardwareRequest:0,presenceLabels,reasonLabels,faultLabels,outcomeLabels,
    networkLabels:{wifi:'Wi-Fi',ethernet:'以太网',cellular:'蜂窝网络'},signalLabels:{strong:'信号强',medium:'信号中等',weak:'信号弱'},
    audioSources:{CLOUD_TTS:'云端合成',RECORDING:'录音',MIXED:'合成和录音'},
    replyKindLabels:{MODEL:'普通问答',FIXED:'固定说明',FALLBACK:'兜底回复',ARITHMETIC:'本地算术',CONTROL:'设备指令',EDUCATION:'学习与阅读',UNKNOWN:'未分类'},
    metrics:[
      {key:'captureMs',label:'采集时长'},{key:'asrInputMs',label:'送入转写的音频'},
      {key:'vadQuietMs',label:'判停静音（采样）'},{key:'vadMs',label:'服务端判停耗时'},
      {key:'asrMs',label:'识别流程总计'},{key:'challengeMs',label:'口令确认'},{key:'cloudMs',label:'云端转写'},
      {key:'postAsrFirstMs',label:'识别完成至答案首句'},{key:'ownerPolicyMs',label:'成人问答授权'},
      {key:'ownerGrantMs',label:'核对校验设置'},{key:'screenWaitMs',label:'等待清卡回执'},
      {key:'replyQueueMs',label:'回答任务排队'},{key:'policyMs',label:'陪伴设置校验'},
      {key:'inputReviewMs',label:'输入内容校验等待'},{key:'outputReviewMs',label:'首段输出校验等待'},
      {key:'llmFirstTokenMs',label:'模型首段'},{key:'llmToTtsMs',label:'首段衔接'},
      {key:'ttsFirstPacketMs',label:'合成→首包'},{key:'pcmToQueueMs',label:'PCM 至首帧入队'},
      {key:'queueToWireMs',label:'首帧入队至下发'},{key:'endpointToFirstPacketMs',label:'判停至下发'},
      {key:'firstPacketMs',label:'服务端首包总等待'}]}; },
  watch: { visible: {immediate:true,handler() {this.restart();}}, mac() {this.restart();}, childId() {this.restart();} },
  beforeDestroy() {this.requestId++;this.hardwareRequest++;clearInterval(this.timer);},
  methods: {
    duration, presenceType, time:diagnosticTime,
    restart() {
      this.requestId++;this.hardwareRequest++;clearInterval(this.timer);
      this.data=null;this.error='';this.loading=false;this.hardware=null;this.hardwareError='';this.hardwareLoading=false;
      if(this.visible && this.mac){this.load();this.timer=setInterval(()=>this.load(),5000);}
    },
    async loadHardware() {
      if(this.hardwareLoading || !this.visible || !this.mac || this.childId)return;
      const id=++this.hardwareRequest;
      this.hardwareLoading=true;this.hardware=null;this.hardwareError='';
      try {
        const result=await getDeviceHardwareStatus(this.mac);
        if(id!==this.hardwareRequest)return;
        this.hardware=result;
        if(!result.available)this.hardwareError='设备当前没有返回硬件状态';
      } catch(error) {
        if(id===this.hardwareRequest)this.hardwareError=error.message;
      } finally {
        if(id===this.hardwareRequest)this.hardwareLoading=false;
      }
    },
    async load() {if(this.loading || !this.visible || !this.mac)return;const id=++this.requestId;this.loading=true;try{const data=await getDeviceDiagnostics(this.mac,this.childId);if(id===this.requestId){this.data=data;this.error='';}}catch(e){if(id===this.requestId)this.error=e.message;}finally{if(id===this.requestId)this.loading=false;}},
  },
};
</script>

<style scoped>
.diagnostics-content{color:#344863;line-height:1.7;min-height:110px}.diagnostics-toolbar{display:flex;justify-content:space-between;align-items:center;gap:12px;margin-bottom:18px}.diagnostics-toolbar code{overflow-wrap:anywhere}.connection-summary{display:flex;gap:14px;align-items:center;flex-wrap:wrap;margin:16px 0}.diagnostic-facts{display:flex;gap:18px 32px;flex-wrap:wrap;font-size:12px;color:#718098}.diagnostic-facts strong{display:block;font-weight:400;color:#344863}.diagnostic-note{font-size:12px;line-height:1.8;color:#718098;margin:12px 0}.diagnostic-section{border-top:1px solid #e6ebf3;padding-top:18px;margin-top:20px}.diagnostic-section h3{font-size:15px;margin:0 0 12px}.fault-list{list-style:none;padding:0;margin:0;max-height:190px;overflow:auto}.fault-list li{display:flex;flex-wrap:wrap;gap:8px 16px;border-bottom:1px solid #edf1f7;padding:9px 0;font-size:13px}.fault-list time,.fault-list code{font-size:12px;color:#718098}.timing-scroll{overflow-x:auto}.timing-table{border-collapse:collapse;min-width:820px;width:100%;font-size:12px;white-space:nowrap;text-align:left}.timing-table td,.timing-table th{padding:11px 9px;border-bottom:1px solid #e6ebf3;font-weight:400}.timing-table th{background:#f5f7fd;color:#657795}.timing-table small{display:block;color:#8190a5}
</style>
<style>
.device-diagnostics-dialog{border-radius:10px;max-width:94vw;max-height:88vh;margin-top:6vh!important;display:flex;flex-direction:column}.device-diagnostics-dialog .el-dialog__body{padding-top:12px;min-height:0;overflow-y:auto}.device-diagnostics-dialog .el-dialog__header{border-bottom:1px solid #e6ebf3;flex-shrink:0}.device-diagnostics-dialog .el-button,.device-diagnostics-dialog .el-tag{border-radius:6px}
</style>
