<template>
  <section class="age-stage-panel" :class="{'stage-inline':inline}" aria-label="孩子年龄段选择">
    <div class="stage-heading"><strong>孩子年龄段选择 <el-popover v-if="compactHelp" trigger="click" placement="bottom" :width="240" :content="help"><el-button slot="reference" type="text" icon="el-icon-question" aria-label="年龄段说明" /></el-popover></strong><el-button v-if="writable" type="text" size="small" :disabled="disabled || !selected" @click="edit">备注</el-button></div>
    <el-select :value="selected" :disabled="disabled || !stages.length" class="stage-picker" aria-label="选择年龄段" placeholder="正在加载年龄段" @change="$emit('change', $event)">
      <el-option v-for="stage in stages" :key="stage.key" :value="stage.key" :label="stage.label + (stage.key === current ? ' · 当前' : '')" />
    </el-select>
    <p v-if="active && active.note" class="stage-note" :title="active.note">{{ active.note }}</p>
    <p v-if="!compactHelp" class="stage-help">{{ help }}</p>
    <el-dialog title="年龄段资料" :visible.sync="editing" :custom-class="inline ? 'monitor-form-dialog' : 'learning-dialog'" width="min(460px, 94vw)" append-to-body :close-on-click-modal="false">
      <p class="stage-dialog-caption">{{ childName }} · {{ active ? active.label : '' }}</p>
      <el-form label-position="top" @submit.native.prevent="save"><el-form-item label="阶段备注"><el-input v-model="note" type="textarea" :rows="5" maxlength="1000" show-word-limit placeholder="记录这个年龄阶段希望补充的信息" /></el-form-item></el-form>
      <span slot="footer"><el-button :disabled="saving" @click="editing=false">取消</el-button><el-button type="primary" :loading="saving" @click="save">保存阶段资料</el-button></span>
    </el-dialog>
  </section>
</template>
<script>
import { monitorRequest } from '@/apis/module/monitor';
export default {
  name:'AgeStagePanel',
  props:{childId:String,childName:String,stages:{type:Array,default:()=>[]},selected:String,current:String,writable:Boolean,disabled:Boolean,compactHelp:Boolean,inline:Boolean},
  data:()=>({editing:false,note:'',revision:0,saving:false,epoch:0,help:'同一孩子按成长阶段分别保存资料。查看历史时，设备继续按当前年龄陪伴。记录按已设期限保留。'}),
  computed:{active(){return this.stages.find(stage=>stage.key===this.selected);}},
  watch:{childId(){this.reset();},selected(){this.reset();}},
  beforeDestroy(){this.epoch++;},
  methods:{
    reset(){this.epoch++;this.editing=false;this.saving=false;},
    edit(){if(!this.active)return;this.note=this.active.note;this.revision=Number(this.active.revision);this.editing=true;},
    async save(){
      if(this.saving||!this.writable)return;
      const child=this.childId,stage=this.selected,epoch=this.epoch;this.saving=true;
      try{await monitorRequest(`/children/${encodeURIComponent(child)}/age-stages/${encodeURIComponent(stage)}`,'PUT',{note:this.note,revision:this.revision});if(epoch===this.epoch){this.editing=false;this.$message.success('阶段资料已保存');this.$emit('saved');}}
      catch(e){if(epoch===this.epoch)this.$message.error(e.message||'保存失败');}
      finally{if(epoch===this.epoch)this.saving=false;}
    }
  }
};
</script>
<style scoped>
.age-stage-panel{border-top:1px solid #e3e9f5;padding-top:14px;margin-top:14px}.age-stage-panel:first-child{border-top:0;margin-top:0;padding-top:0}.stage-heading{display:flex;align-items:center;justify-content:space-between;gap:8px;color:#263e62;font-size:14px}.stage-picker{width:100%;margin:9px 0 3px}.stage-help{font-size:12px;line-height:1.8;color:#7889a5;margin:9px 0}.stage-note{font-size:12px;line-height:1.8;white-space:pre-wrap;overflow-wrap:anywhere;color:#506786;max-height:88px;overflow:auto}.stage-dialog-caption{font-size:14px;color:#526b90;margin:0 0 18px}
</style>
