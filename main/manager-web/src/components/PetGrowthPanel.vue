<template>
  <section v-loading="loading" class="growth-panel">
    <div class="growth-toolbar"><el-radio-group v-model="kind" size="small"><el-radio-button label="memory">成长记忆</el-radio-button><el-radio-button label="followups">亲子回访</el-radio-button></el-radio-group><el-button v-if="writable" size="small" @click="create">{{ kind==='memory'?'添加记忆':'安排回访' }}</el-button></div>
    <p class="pet-note">{{ kind==='memory'?'只参考家长确认且已开启记忆的事实；旧年龄段资料会保留，不用于固定评价孩子。':'回访由孩子自愿参加。孩子可说“亲子回访”“回访回答…”或“暂不回访”。家长观察与孩子回应分别保存。' }}</p>
    <article v-for="row in visibleRows" :key="row.id" class="growth-row">
      <div class="growth-toolbar"><strong>{{ kind==='memory'?categoryLabels[row.category]:row.question }}</strong><el-tag size="mini">{{ statusLabels[row.status]||row.status }}</el-tag></div>
      <p>{{ kind==='memory'?row.content:row.childResponse?'孩子回应：'+row.childResponse:'尚无孩子回应' }}</p>
      <p v-if="row.parentObservation">家长观察：{{ row.parentObservation }}</p>
      <p class="pet-note">{{ row.ageStage }} 岁 · {{ kind==='followups'?'计划回访 '+row.dueDay:row.source==='CHILD'?'孩子主动提出':'监护人记录' }}</p>
      <template v-if="writable && kind==='memory'"><el-button size="mini" @click="editMemory(row)">修改{{ row.status==='PENDING'?'并确认':'' }}</el-button><el-button type="text" @click="remove(row)">删除</el-button></template>
      <el-button v-if="writable && kind==='followups'" size="mini" @click="observe(row)">记录家长观察</el-button>
    </article>
    <el-empty v-if="!rows.length && !loading" description="暂时没有记录" />
    <el-pagination v-if="rows.length>5" :current-page.sync="page" :total="rows.length" :page-size="5" layout="prev,pager,next,total" />
    <el-dialog :title="kind==='memory'?'成长记忆':'亲子回访'" :visible.sync="editing" width="480px" append-to-body>
      <el-form label-position="top" @submit.native.prevent>
        <template v-if="kind==='memory'"><el-form-item label="记录类型"><el-select v-model="form.category"><el-option v-for="(label,id) in categoryLabels" :key="id" :label="label" :value="id" /></el-select></el-form-item><el-form-item label="确认过的具体事实"><el-input type="textarea" v-model="form.content" :maxlength="240" show-word-limit /></el-form-item><el-checkbox v-model="confirmed">已核对，并允许宠物在相关话题中参考</el-checkbox></template>
        <template v-else-if="!form.id"><el-form-item label="希望温和回顾的小目标"><el-input type="textarea" v-model="form.question" :maxlength="240" /></el-form-item><el-form-item v-if="data.plans && data.plans.length" label="关联陪伴计划（可选）"><el-select v-model="form.planId" clearable><el-option v-for="plan in data.plans" :key="plan.id" :value="plan.id" :label="data.goalLabels[plan.goal]||plan.goal" /></el-select></el-form-item><el-form-item label="回访日期"><el-date-picker v-model="form.dueDay" type="date" value-format="yyyy-MM-dd" /></el-form-item></template>
        <template v-else><el-form-item label="家长的实际观察"><el-input type="textarea" v-model="form.parentObservation" :maxlength="600" /></el-form-item><el-select v-model="form.status"><el-option label="完成本次回访" value="CLOSED" /><el-option label="保留待回访" value="PLANNED" /></el-select></template>
      </el-form>
      <span slot="footer"><el-button @click="editing=false">取消</el-button><el-button type="primary" :loading="busy" @click="save">保存</el-button></span>
    </el-dialog>
  </section>
</template>
<script>
import { petRequest as request } from '@/apis/module/pet';
export default {
  props:{childId:{type:String,required:true},writable:Boolean},
  data:()=>({data:{memory:[],followups:[]},kind:'memory',page:1,loading:false,busy:false,editing:false,form:{},confirmed:false,epoch:0,
    categoryLabels:{PREFERENCE:'喜好',SKILL:'学会的技能',GOAL:'小目标',MILESTONE:'成长里程碑'},
    statusLabels:{APPROVED:'已确认',PENDING:'待家长确认',PLANNED:'待回访',INVITED:'已邀请',ANSWERED:'孩子已回应',DECLINED:'孩子暂不参加',CLOSED:'已回顾'}}),
  computed:{rows(){return this.data[this.kind]||[];},visibleRows(){return this.rows.slice((this.page-1)*5,this.page*5);}},
  watch:{childId:{immediate:true,handler(){this.epoch++;this.editing=false;this.form={};this.data={memory:[],followups:[]};this.page=1;this.load();}},kind(){this.page=1;this.editing=false;}},
  beforeDestroy(){this.epoch++;},
  methods:{
    async load(){const epoch=++this.epoch,child=this.childId;this.loading=true;try{const data=await request(`/children/${child}/growth`);if(epoch===this.epoch){this.data=data;this.page=1;}}catch(e){if(epoch===this.epoch)this.$message.error(e.message);}finally{if(epoch===this.epoch)this.loading=false;}},
    create(){const creationId=Array.from(crypto.getRandomValues(new Uint8Array(16)),x=>x.toString(16).padStart(2,'0')).join(''),baseRevision=this.data.revision||0,baseMemoryEpoch=String(this.data.memoryEpoch||'0');this.form=this.kind==='memory'?{creationId,baseRevision,baseMemoryEpoch,category:'PREFERENCE',content:''}:{creationId,baseRevision,baseMemoryEpoch,question:'',dueDay:''};this.confirmed=false;this.editing=true;},
    editMemory(row){this.form={...row};this.confirmed=row.status==='APPROVED';this.editing=true;},
    observe(row){this.form={...row,status:'CLOSED'};this.editing=true;},
    async save(){if(this.busy)return;const child=this.childId,epoch=this.epoch,kind=this.kind,id=this.form.id;this.busy=true;try{const body={...this.form};if(kind==='memory')body.status=this.confirmed?'APPROVED':'PENDING';await request(`/children/${child}/growth/${kind}${id?'/'+id:''}`,id?'PUT':'POST',body);if(epoch===this.epoch){this.editing=false;await this.load();}}catch(e){if(epoch===this.epoch)this.$message.error(e.message);}finally{this.busy=false;}},
    async remove(row){const child=this.childId,epoch=this.epoch;try{await this.$confirm('删除后，宠物不会再参考这条成长记忆。','删除记忆');if(epoch!==this.epoch)return;await request(`/children/${child}/growth/memory/${row.id}?revision=${encodeURIComponent(row.revision)}`,'DELETE');if(epoch===this.epoch)await this.load();}catch(e){if(e?.message&&epoch===this.epoch)this.$message.error(e.message);}}
  }
};
</script>
<style scoped>
.growth-panel{color:#213b64}.growth-toolbar{display:flex;align-items:center;gap:12px;justify-content:space-between}.growth-row{border:1px solid #e0e7f4;border-radius:10px;padding:14px;margin:12px 0;line-height:1.7}.growth-row p{margin:8px 0;white-space:pre-wrap;overflow-wrap:anywhere}.pet-note{font-size:12px;color:#7889a7;line-height:1.7}
</style>
