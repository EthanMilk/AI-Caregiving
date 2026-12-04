<template>
  <section class="family-access" aria-label="成员权限与操作记录" v-loading="loading">
    <p class="access-note">管理当前宠物所关联资料的访问权限。</p>
    <div v-if="error" class="access-error" role="alert"><p>{{ error }}</p><el-button size="small" @click="load">重新加载</el-button></div>
    <el-tabs v-else-if="family" v-model="section" @tab-click="sectionChanged">
      <el-tab-pane label="成员与权限" name="members">
        <el-table :data="family.members" max-height="340" empty-text="暂无成员">
          <el-table-column label="成员" min-width="120"><template slot-scope="s"><span :title="'成员 ID：'+s.row.userId">{{ s.row.username || '成员' }}</span></template></el-table-column>
          <el-table-column label="权限" min-width="120"><template slot-scope="s">{{ roleLabel(s.row.role) }}</template></el-table-column>
          <el-table-column label="操作" width="90"><template slot-scope="s"><el-button v-if="isOwner && s.row.role!=='OWNER'" type="text" :disabled="busy" @click="remove(s.row)">移除</el-button></template></el-table-column>
        </el-table>
        <p class="access-note">监护成员可按授权查看和设置；只读成员可查看允许的摘要。</p>
        <el-form v-if="isOwner" label-position="top" class="member-invite" @submit.native.prevent="invite">
          <el-form-item label="邀请成员的权限"><el-select v-model="inviteRole" :disabled="busy"><el-option value="GUARDIAN" label="监护成员：设置、报告和处理" /><el-option value="VIEWER" label="只读成员：查看摘要报告" /></el-select></el-form-item>
          <el-button size="small" type="primary" plain :loading="busy" @click="invite">生成邀请代码</el-button>
          <template v-if="inviteCode"><el-input :value="inviteCode" readonly aria-label="成员邀请代码" /><p class="access-note">仅可使用一次，24小时有效，请交给指定成员。</p></template>
        </el-form>
      </el-tab-pane>
      <el-tab-pane v-if="isOwner" label="访问与操作记录" name="audit">
        <div class="audit-heading"><span class="access-note">最近100条操作记录</span><el-button type="text" size="small" :disabled="auditLoading" @click="loadAudit">刷新记录</el-button></div>
        <p v-if="auditError" class="access-error" role="alert">{{ auditError }}</p>
        <el-table :data="audits" max-height="380" v-loading="auditLoading" empty-text="暂无操作记录">
          <el-table-column label="时间" min-width="170"><template slot-scope="s">{{ date(s.row.createdAt) }}</template></el-table-column>
          <el-table-column label="操作" min-width="150"><template slot-scope="s"><span :title="s.row.action">{{ actionLabel(s.row.action) }}</span></template></el-table-column>
          <el-table-column label="操作人" min-width="110"><template slot-scope="s"><span :title="s.row.actorId==null ? '设备或系统事件' : '成员 ID：'+s.row.actorId">{{ actorLabel(s.row.actorId) }}</span></template></el-table-column>
        </el-table>
        <p class="access-note">记录聊天原文查看、授权和计划等操作；并非每个页面的浏览记录。</p>
      </el-tab-pane>
    </el-tabs>
  </section>
</template>
<script>
import { monitorRequest as request } from '@/apis/module/monitor';
import { memberRoleLabel, operationLabel } from '@/utils/workspacePresentation.mjs';
export default {
  name:'FamilyAccessPanel',props:{childId:{type:String,required:true}},
  data:()=>({family:null,loading:false,busy:false,error:'',epoch:0,disposed:false,section:'members',inviteRole:'GUARDIAN',inviteCode:'',audits:[],auditLoading:false,auditError:'',auditEpoch:0}),
  computed:{isOwner(){return this.family?.role==='OWNER';}},
  watch:{childId(){this.epoch++;this.auditEpoch++;this.busy=false;this.family=null;this.audits=[];this.inviteCode='';this.section='members';this.load();}},
  mounted(){this.load();},beforeDestroy(){this.disposed=true;this.epoch++;this.auditEpoch++;},
  methods:{
    roleLabel:memberRoleLabel,actionLabel:operationLabel,
    date(value){return value?new Date(value).toLocaleString('zh-CN',{hour12:false}):'—';},
    actorLabel(id){if(id==null)return '设备／系统';return this.family?.members?.find(m=>String(m.userId)===String(id))?.username||'历史成员';},
    current(epoch,child){return !this.disposed&&epoch===this.epoch&&child===this.childId;},
    async load(){
      if(!this.childId||this.disposed)return;
      const child=this.childId,epoch=++this.epoch;this.loading=true;this.error='';this.family=null;this.audits=[];this.auditLoading=false;this.auditEpoch++;
      try{
        const detail=await request(`/children/${encodeURIComponent(child)}?includeHistory=false`);
        if(!this.current(epoch,child))return;
        if(!detail.familyId)throw new Error('当前孩子的资料关联尚未完成');
        const family=await request(`/families/${encodeURIComponent(detail.familyId)}`);
        if(!this.current(epoch,child))return;
        if(!family.children?.some(c=>c.id===child))throw new Error('资料关联已发生变化，请重新选择宠物');
        this.family=family;
        if(!this.isOwner)this.section='members';
        if(this.section==='audit')await this.loadAudit();
      }catch(e){if(this.current(epoch,child)){this.error=e.message||'权限资料加载失败';this.family=null;}}
      finally{if(this.current(epoch,child))this.loading=false;}
    },
    sectionChanged(){if(this.section==='audit')this.loadAudit();},
    async loadAudit(){
      if(!this.isOwner||this.disposed)return;
      const family=this.family.id,child=this.childId,epoch=this.epoch,sequence=++this.auditEpoch;this.auditLoading=true;this.auditError='';
      try{const rows=await request(`/families/${encodeURIComponent(family)}/audit`);if(this.current(epoch,child)&&sequence===this.auditEpoch&&this.family?.id===family)this.audits=rows;}
      catch(e){if(this.current(epoch,child)&&sequence===this.auditEpoch){this.audits=[];this.auditError=e.message||'操作记录加载失败';}}
      finally{if(sequence===this.auditEpoch)this.auditLoading=false;}
    },
    async invite(){
      if(!this.isOwner||this.busy)return;
      const family=this.family.id,child=this.childId,epoch=this.epoch,role=this.inviteRole;this.busy=true;
      try{const result=await request(`/families/${encodeURIComponent(family)}/invites`,'POST',{role});if(this.current(epoch,child)&&this.family?.id===family)this.inviteCode=result.code;}
      catch(e){if(this.current(epoch,child))this.$message.error(e.message||'邀请代码生成失败');}
      finally{if(this.current(epoch,child))this.busy=false;}
    },
    async remove(member){
      if(!this.isOwner||this.busy||member.role==='OWNER')return;
      const family=this.family.id,child=this.childId,epoch=this.epoch;this.busy=true;
      try{
        await this.$confirm('移除后该成员将失去资料访问权限；若其为安全联系人，相关观察会暂停。','移除成员',{type:'warning'});
        if(!this.current(epoch,child)||this.family?.id!==family)return;
        await request(`/families/${encodeURIComponent(family)}/members/${encodeURIComponent(member.userId)}`,'DELETE');
        if(!this.current(epoch,child))return;this.$message.success('成员已移除');this.busy=false;this.$emit('changed');await this.load();
      }catch(e){if(this.current(epoch,child)&&e!=='cancel'&&e!=='close')this.$message.error(e.message||'移除未完成');}
      finally{if(this.current(epoch,child))this.busy=false;}
    }
  }
};
</script>
<style scoped>
.family-access{min-height:190px;color:#263e62}.access-note{font-size:12px;line-height:1.8;color:#7889a5;margin:10px 0 16px}.access-error{font-size:13px;line-height:1.8;color:#ad554e;background:#fff8f6;border:1px solid #f0d9d3;border-radius:8px;padding:12px 14px}.member-invite{padding-top:14px;border-top:1px solid #e5eaf5;margin-top:18px}.member-invite .el-select{max-width:100%;width:310px}.member-invite>.el-input{margin-top:14px}.audit-heading{display:flex;align-items:center;justify-content:space-between;gap:12px}.audit-heading .access-note{margin:0}.family-access>>>.el-table{font-size:12px}.family-access>>>.el-table th{background:#f6f8fe;color:#607492}
</style>
