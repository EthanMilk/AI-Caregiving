<template>
  <section class="knowledge-reading">
    <div class="materials-heading">
      <div><h2>阅读资料</h2><p>家庭共用原文，按所选孩子和适用年级分别上架。</p></div>
      <el-button type="primary" size="small" :disabled="!childId || busy" @click="openCreate">添加阅读资料</el-button>
    </div>
    <div v-if="!embedded" class="material-tools">
      <span>查看孩子的上架状态</span>
      <el-select v-model="childId" size="small" aria-label="选择孩子" placeholder="选择孩子" :disabled="busy || creating || previewVisible" @change="load">
        <el-option v-for="child in children" :key="child.id" :label="child.nickname" :value="child.id" />
      </el-select>
      <el-button v-if="childId" size="small" @click="goToShelf">打开阅读书架</el-button>
    </div>
    <p v-if="error" class="material-error" role="alert">{{ error }}</p>
    <div v-loading="loading" :aria-busy="loading">
      <article v-for="material in materials" :key="material.id" class="material-row">
        <div>
          <strong>{{ material.title }}</strong>
          <p>{{ material.author }} · {{ material.paragraphCount }} 段<span v-if="material.minGrade"> · 适用 {{ gradeRange(material) }}</span></p>
        </div>
        <el-tag size="mini" :type="material.publishedAt && fits(material) ? 'success' : 'info'">{{ material.publishedAt ? (fits(material) ? '已上架' : '年级不符') : '未上架' }}</el-tag>
        <el-button size="small" :disabled="busy" @click="preview(material,0)">预览原文</el-button>
        <el-button type="text" size="small" :disabled="busy" @click="remove(material)">删除资料</el-button>
      </article>
      <el-empty v-if="!loading && !materials.length" :description="childId ? '还没有阅读资料' : '请先为孩子完成学习设置'" />
    </div>

    <el-dialog title="添加阅读资料" custom-class="learning-dialog" :visible.sync="creating" :close-on-click-modal="false" width="min(640px, 94vw)" append-to-body>
      <div class="reading-import-steps" aria-label="添加读物步骤"><strong>1 添加资料</strong><span>2 预览原文</span><span>3 上架书架</span></div>
      <el-form label-position="top" :disabled="busy">
        <el-form-item label="添加方式">
          <el-radio-group v-model="form.mode" size="small"><el-radio-button label="text">粘贴正文</el-radio-button><el-radio-button label="file">导入文件</el-radio-button></el-radio-group>
        </el-form-item>
        <el-form-item label="资料标题"><el-input v-model="form.title" maxlength="100" /></el-form-item>
        <el-form-item label="作者或提供者"><el-input v-model="form.author" maxlength="100" /></el-form-item>
        <el-form-item v-if="form.mode==='text'" label="原文正文">
          <el-input v-model="form.text" type="textarea" :rows="6" maxlength="200000" placeholder="粘贴原文，使用换行分段" />
        </el-form-item>
        <el-form-item v-else label="导入文件">
          <label class="reading-file-picker"><i class="el-icon-upload" aria-hidden="true" /><strong>{{ form.file ? form.file.name : '选择一本想读的书' }}</strong><span>点击选择 TXT 或 EPUB 文件</span><input type="file" accept=".txt,.epub" aria-label="选择阅读文件" :disabled="busy" @change="selectFile" /></label>
          <p>支持 UTF-8 TXT、无加密 EPUB，单份最多 5 MB。</p>
          <p v-if="fileError" class="material-error" role="alert">{{ fileError }}</p>
        </el-form-item>
        <el-checkbox v-model="form.rightsConfirmed">我确认有权在本家庭内阅读和听读这份资料。</el-checkbox>
        <p v-if="missingFields.length" class="import-requirements" aria-live="polite">还需完成：{{ missingFields.join('、') }}。</p>
      </el-form>
      <span slot="footer">
        <el-button :disabled="busy" @click="creating=false">取消</el-button>
        <el-button type="primary" :loading="busy" :disabled="!validForm" @click="save">保存并预览</el-button>
      </span>
    </el-dialog>

    <el-dialog title="预览原文" custom-class="learning-dialog" :visible.sync="previewVisible" :close-on-click-modal="false" width="min(680px, 94vw)" append-to-body>
      <div class="reading-import-steps"><span>1 添加资料</span><strong>2 预览原文</strong><span>3 上架书架</span></div>
      <div v-if="page" class="material-preview">
        <h3>{{ page.title }}</h3>
        <p>{{ page.author }} · 第 {{ page.index + 1 }} / {{ page.count }} 段</p>
        <blockquote>{{ page.text }}</blockquote>
        <div class="record-actions">
          <el-button size="small" :disabled="busy || page.index===0" @click="preview(selected,page.index-1)">上一段</el-button>
          <el-button size="small" :disabled="busy || page.index+1>=page.count" @click="preview(selected,page.index+1)">下一段</el-button>
        </div>
        <el-form v-if="selected" label-position="top" class="assignment-form" :disabled="busy">
          <el-form-item :label="`上架到 ${selectedChild.nickname} 的书架 · 当前 ${selectedChild.grade} 年级`">
            <div class="grade-picker"><el-input-number v-model="grades.minGrade" aria-label="最低适用年级" :min="1" :max="12" size="small" /><span>至</span><el-input-number v-model="grades.maxGrade" aria-label="最高适用年级" :min="1" :max="12" size="small" /><span>年级</span></div>
          </el-form-item>
          <p>小学一年级为 1，高三为 12。</p>
        </el-form>
      </div>
      <span slot="footer" v-if="selected">
        <el-button :disabled="busy" @click="previewVisible=false">关闭</el-button>
        <el-button v-if="selected.publishedAt" :loading="busy" @click="publish(false)">从书架下架</el-button>
        <el-button type="primary" :loading="busy" :disabled="!page || !canPublish" @click="publish(true)">{{ selected.publishedAt ? '保存适用年级' : '上架到阅读书架' }}</el-button>
      </span>
    </el-dialog>
  </section>
</template>

<script>
import { educationRequest, importEducationBook } from '@/apis/module/education';
import { mallShelfLocation } from '@/utils/mallShelfRoute.mjs';

export default {
  props: { initialChild: { type: String, default: '' }, contextChild: { type: String, default: '' }, embedded: Boolean },
  data: () => ({
    children: [], childId: '', materials: [], loading: false, busy: false, error: '', disposed: false, fileError: '',
    creating: false, form: {}, previewVisible: false, page: null, selected: null, grades: {}, scope: 0
  }),
  computed: {
    missingFields() { return [!this.form.title?.trim() && '资料标题', !this.form.author?.trim() && '作者或提供者', (this.form.mode==='file' ? !this.form.file : !this.form.text?.trim()) && (this.form.mode==='file' ? '有效文件' : '原文正文'), !this.form.rightsConfirmed && '阅读授权确认'].filter(Boolean); },
    base() { return `/children/${encodeURIComponent(this.childId)}/reading-materials`; },
    selectedChild() { return this.children.find(child => child.id === this.childId); },
    canPublish() { return this.fits(this.grades); },
    validForm() {
      return this.form.rightsConfirmed && this.form.title?.trim() && this.form.author?.trim() &&
        (this.form.mode==='file' ? this.form.file : this.form.text?.trim());
    }
  },
  async mounted() {
    try {
      const children = await educationRequest('/reading-materials/children');
      if (this.disposed) return;
      this.children = children;
      this.childId = this.contextChild ? (this.children.find(child => child.id===this.contextChild)?.id || '') : this.children.find(child => child.id === this.initialChild)?.id || this.children[0]?.id || '';
      await this.load();
    } catch (error) {
      this.error = error.message;
    }
  },
  watch: { contextChild(value) { this.scope++; this.creating=false; this.previewVisible=false; this.selected=null; this.page=null; this.childId=this.children.find(child=>child.id===value)?.id || ''; this.materials=[]; this.load(); } },
  beforeDestroy() { this.disposed=true; this.scope++; },
  methods: {
    fits(material) {
      const grade = Number(this.selectedChild?.grade);
      return Number.isInteger(material.minGrade) && Number.isInteger(material.maxGrade) &&
        material.minGrade <= grade && grade <= material.maxGrade;
    },
    gradeRange(material) {
      return material.minGrade === material.maxGrade ? `${material.minGrade} 年级` : `${material.minGrade}—${material.maxGrade} 年级`;
    },
    async load() {
      const scope = ++this.scope;
      this.error = '';
      const childId = this.childId;
      if (!childId) return;
      this.materials = [];
      this.loading = true;
      try {
        const result = await educationRequest(this.base);
        if (this.scope === scope) this.materials = result;
      } catch (error) {
        if (this.scope === scope) this.error = error.message;
      } finally {
        if (this.scope === scope) this.loading = false;
      }
    },
    openCreate() {
      this.fileError = '';
      this.form = { title: '', author: '', text: '', mode: 'text', file: null, rightsConfirmed: false };
      this.creating = true;
    },
    selectFile(event) {
      this.fileError = '';
      this.form.file = event.target.files[0] || null;
      if (this.form.file && (!/\.(txt|epub)$/i.test(this.form.file.name) || this.form.file.size>5*1024*1024)) { this.fileError='请选择不超过 5 MB 的 TXT 或无加密 EPUB 文件。'; this.form.file=null; event.target.value=''; return; }
      if (this.form.file && !this.form.title) this.form.title = this.form.file.name.replace(/\.(txt|epub)$/i,'').slice(0,100);
    },
    async perform(action) {
      if (this.busy) return;
      const child=this.childId;
      this.busy = true;
      try { await action(); } catch (error) { if(!this.disposed && child===this.childId)this.$message.error(error.message); }
      finally { this.busy = false; }
    },
    async save() {
      if (!this.validForm) return;
      const child = this.childId;
      await this.perform(async () => {
        const { mode, file, rightsConfirmed, title, author, text } = this.form;
        const result = mode==='file'
          ? await importEducationBook(this.childId,file,rightsConfirmed,{title,author})
          : await educationRequest(this.base,'POST',{title,author,text,rightsConfirmed});
        if (this.disposed || child!==this.childId) return;
        this.creating = false;
        await this.load();
        if(this.disposed || child!==this.childId) return;
        const material = this.materials.find(item => item.id === result.id);
        if (material) await this.fetchPreview(material, 0);
      });
    },
    async fetchPreview(material, index) {
      const child=this.childId, scope=this.scope;
      const page = await educationRequest(`${this.base}/${material.id}/preview?index=${index}`);
      if(this.disposed || child!==this.childId || scope!==this.scope) return;
      if (!this.previewVisible || this.selected?.id !== material.id) {
        const grade = Number(this.selectedChild.grade);
        this.grades = this.fits(material) ? {minGrade:material.minGrade,maxGrade:material.maxGrade}
          : {minGrade:grade,maxGrade:grade};
      }
      this.selected = material;
      this.page = page;
      this.previewVisible = true;
    },
    async preview(material, index) {
      await this.perform(() => this.fetchPreview(material, index));
    },
    async publish(published) {
      const child=this.childId;
      await this.perform(async () => {
        const id = this.selected.id;
        await educationRequest(`${this.base}/${id}/publication`, published ? 'PUT' : 'DELETE',
          published ? this.grades : {});
        if(this.disposed || child!==this.childId) return;
        await this.load();
        if(this.disposed || child!==this.childId) return;
        this.selected = this.materials.find(material => material.id === id) || null;
        this.$message.success(published ? '书架分配已保存' : '已从所选孩子的书架下架');
        this.$emit('changed');
      });
    },
    async remove(material) {
      const childId = this.childId, scope = this.scope;
      try {
        await this.$confirm(`删除《${material.title}》会同时移除本家庭的上架记录和书签。只想从所选孩子书架移除，请使用下架。`,
          '删除阅读资料',{type:'warning'});
      } catch (_) { return; }
      if (this.scope !== scope || this.childId !== childId) return;
      await this.perform(async () => {
        await educationRequest(`/children/${encodeURIComponent(childId)}/books/${material.id}`,'DELETE');
        await this.load();
        if (!this.disposed && childId===this.childId) this.$emit('changed');
      });
    },
    goToShelf() {
      if(this.embedded){this.$emit('shelf');return;}
      const child = this.children.find(child => child.id === this.childId);
      if (child) this.$router.push(mallShelfLocation({ familyId: child.familyId, childId: child.id, ageStage: 'current' }));
    }
  }
};
</script>

<style scoped>
.reading-import-steps{display:flex;align-items:center;gap:12px;padding:12px 14px;border-radius:10px;background:#f3f6fc;color:#78869c;font-size:12px;margin:0 0 23px;flex-wrap:wrap}.reading-import-steps strong{color:#4269d6}.reading-file-picker{display:flex;flex-direction:column;align-items:center;gap:8px;position:relative;padding:26px 15px;border:1px dashed #acbde0;border-radius:12px;background:#f7faff;cursor:pointer;overflow:hidden}.reading-file-picker>i{font-size:34px;color:#7696de}.reading-file-picker strong{font-size:14px;color:#506683;overflow-wrap:anywhere;max-width:100%;line-height:1.6}.reading-file-picker span{font-size:12px;color:#6b7b94}.reading-file-picker input{position:absolute;inset:0;opacity:0;width:100%;height:100%;cursor:pointer}.reading-file-picker:focus-within{outline:2px solid #668df1;outline-offset:3px}.import-requirements{font-size:12px;color:#7b694e;line-height:1.8;margin:14px 0 0}
.knowledge-reading { width: 100%; max-width: 1050px; box-sizing: border-box; margin: 0 auto; padding: 20px; color: #23395d; background: #fff; border-radius: 12px; overflow-y: auto; }
.materials-heading, .material-tools, .material-row, .grade-picker { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.materials-heading { justify-content: space-between; }
.materials-heading h2 { margin: 0; font-size: 21px; }
.materials-heading p, .material-row p, .material-preview p { color: #647897; font-size: 13px; margin: 6px 0; }
.material-tools { margin: 18px 0; }
.material-row { border: 1px solid #dfe7f5; border-radius: 10px; padding: 14px 16px; margin: 10px 0; }
.material-row > div { flex: 1; min-width: 160px; }
.material-error { color: #a62929; }
.material-preview blockquote { margin: 14px 0; background: #f4f7ff; padding: 16px; border-radius: 8px; line-height: 1.9; }
.assignment-form { border-top: 1px solid #dfe7f5; margin-top: 18px; padding-top: 12px; }
.assignment-form .el-form-item { margin-bottom: 6px; }
</style>
