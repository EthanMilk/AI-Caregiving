<template>
  <details class="course-authoring" :open="expanded">
    <summary>自编课程与内容审核</summary>
    <p class="muted">为当前孩子的实际年级编写课程。发布前核对内容、来源与参考答案，修改不会改变已经开始的课程。</p>
    <div class="authoring-actions"><el-button size="small" :disabled="busy" @click="create">新建课程</el-button><el-button size="small" :disabled="busy" @click="load">刷新草稿</el-button></div>
    <div v-for="draft in drafts" :key="draft.id" class="draft-row"><span>{{ draftTitle(draft) }} · 版本 {{ draft.revision }} · {{ draft.publishedAt ? '已有发布版' : '草稿' }}</span><el-button type="text" size="small" :disabled="busy" @click="edit(draft)">编辑／预览</el-button></div>
    <el-form v-if="form" label-position="top" class="course-editor" @submit.native.prevent>
      <div class="editor-columns"><el-form-item label="课程名称"><el-input v-model="form.title" maxlength="100" /></el-form-item><el-form-item label="学科"><el-select v-model="form.subject"><el-option v-for="subject in ['语文','数学','英语']" :key="subject" :value="subject" :label="subject" /></el-select></el-form-item></div>
      <div class="editor-columns"><el-form-item label="单元"><el-input v-model="form.unit" maxlength="100" /></el-form-item><el-form-item label="知识点"><el-input v-model="form.knowledgePoint" maxlength="100" /></el-form-item></div>
      <div class="editor-columns"><el-form-item label="学期"><el-select v-model="form.semester"><el-option v-for="term in ['全年','上','下']" :key="term" :value="term" :label="term" /></el-select></el-form-item><el-form-item label="预计分钟"><el-input-number v-model="form.minutes" :min="3" :max="20" /></el-form-item></div>
      <el-form-item label="资料来源或自编说明"><el-input v-model="form.source" maxlength="300" /></el-form-item>
      <fieldset v-for="(step,index) in form.steps" :key="index"><legend>第 {{ index+1 }} 步</legend>
        <el-form-item label="步骤标题"><el-input v-model="step.title" maxlength="80" /></el-form-item>
        <el-form-item label="讲解"><el-input v-model="step.text" type="textarea" :rows="3" maxlength="1200" /></el-form-item>
        <el-form-item label="简化讲解"><el-input v-model="step.simple" type="textarea" :rows="2" maxlength="1200" /></el-form-item>
        <el-form-item label="提示"><el-input v-model="step.hint" maxlength="1200" /></el-form-item>
        <el-form-item label="问题"><el-input v-model="step.question" maxlength="1200" /></el-form-item>
        <el-form-item label="题型"><el-radio-group v-model="step.kind"><el-radio-button label="EXACT">明确答案</el-radio-button><el-radio-button label="OPEN">开放作答</el-radio-button></el-radio-group></el-form-item>
        <el-form-item label="参考答案（每行一个）"><el-input v-model="step.answerLines" type="textarea" :rows="2" maxlength="6000" /></el-form-item>
        <el-form-item label="评分依据"><el-input v-model="step.rubric" type="textarea" :rows="2" maxlength="1200" /></el-form-item>
        <el-button v-if="form.steps.length>2" type="text" :disabled="busy" @click="form.steps.splice(index,1);reviewed=false">移除此步骤</el-button>
      </fieldset>
      <el-button size="small" :disabled="busy || form.steps.length>=12" @click="form.steps.push(blankStep());reviewed=false">增加步骤</el-button>
      <details class="course-preview"><summary>教学预览</summary><article v-for="(step,index) in form.steps" :key="index"><h4>{{ index+1 }}. {{ step.title }}</h4><p>{{ step.text }}</p><p>问题：{{ step.question }}</p><p>简化：{{ step.simple }}</p><p>提示：{{ step.hint }}</p><p>参考：{{ step.answerLines }}</p></article></details>
      <p><el-checkbox v-model="reviewed">已核对当前年级、内容来源、讲解与参考答案</el-checkbox></p>
      <div class="authoring-actions"><el-button :loading="busy" @click="save(false)">保存草稿</el-button><el-button type="primary" :disabled="!reviewed" :loading="busy" @click="save(true)">保存并发布</el-button><el-button :disabled="busy" @click="form=null">关闭编辑</el-button></div>
    </el-form>
    <p v-if="message" role="status">{{ message }}</p>
  </details>
</template>
<script>
import { educationRequest as request } from '@/apis/module/education';
export default {
  props:{childId:String,expanded:Boolean},
  data:()=>({drafts:[],form:null,reviewed:false,busy:false,message:'',epoch:0,disposed:false}),
  watch:{childId(){this.epoch++;this.form=null;this.drafts=[];this.reviewed=false;this.busy=false;this.message='';this.load();}},
  mounted(){this.load();},beforeDestroy(){this.disposed=true;this.epoch++;},
  methods:{
    valid(epoch,child){return !this.disposed&&epoch===this.epoch&&child===this.childId;},
    blankStep(){return {title:'',text:'',question:'',simple:'',hint:'',rubric:'',kind:'EXACT',answerLines:'',requiredText:''};},
    create(){this.form={title:'',subject:'语文',unit:'',knowledgePoint:'',source:'家庭自编',semester:'全年',minutes:6,steps:[this.blankStep(),this.blankStep()]};this.reviewed=false;this.message='';},
    draftTitle(draft){try{return JSON.parse(draft.draftJson).title;}catch{return '课程资料需检查';}},
    edit(draft){try{this.form={...JSON.parse(draft.draftJson),id:draft.id,revision:draft.revision};this.form.steps=this.form.steps.map(step=>({...step,answerLines:(step.accepted||[]).join('\n')}));this.reviewed=false;this.message='';}catch{this.message='课程资料无法读取，请刷新';}},
    async load(){const epoch=this.epoch,child=this.childId;if(!child)return;try{const rows=await request(`/children/${child}/courses`);if(this.valid(epoch,child))this.drafts=rows;}catch(e){if(this.valid(epoch,child))this.message=e.message;}},
    async save(publish){if(this.busy||!this.form||publish&&!this.reviewed)return;const epoch=this.epoch,child=this.childId;this.busy=true;this.message='';
      const payload=JSON.parse(JSON.stringify(this.form));payload.steps=payload.steps.map(step=>({...step,accepted:step.answerLines.split('\n').map(v=>v.trim()).filter(Boolean)}));
      try{const saved=await request(`/children/${child}/courses`,'POST',payload);if(!this.valid(epoch,child))return;
        this.form={...this.form,id:saved.id,revision:saved.revision};
        if(publish){await request(`/children/${child}/courses/${saved.id}/publish`,'POST',{revision:saved.revision,reviewed:true});if(!this.valid(epoch,child))return;this.message='课程已发布，可在课程列表中加入计划';this.$emit('published');}
        else this.message='草稿已保存';await this.load();
      }catch(e){if(this.valid(epoch,child))this.message=e.message;}finally{if(this.valid(epoch,child))this.busy=false;}
    }
  }
};
</script>
<style scoped>
.course-authoring{margin:20px 0;padding:16px;border:1px solid #dce4ef;border-radius:12px}.course-authoring summary{cursor:pointer;font-weight:600}.muted{color:#607084;line-height:1.6}.authoring-actions{display:flex;gap:8px;flex-wrap:wrap;margin:12px 0}.draft-row{display:flex;justify-content:space-between;gap:12px;align-items:center;padding:8px 0;border-bottom:1px solid #edf0f5}.course-editor{max-width:820px;margin-top:16px}.editor-columns{display:grid;grid-template-columns:1fr 1fr;gap:16px}fieldset{border:1px solid #dce4ef;border-radius:8px;padding:16px;margin:16px 0}.course-preview{margin:18px 0}.course-preview p{white-space:pre-wrap;overflow-wrap:anywhere}@media(max-width:600px){.editor-columns{grid-template-columns:1fr}.draft-row{align-items:flex-start;flex-direction:column}}
</style>
