<template>
  <div class="role-page">
    <HeaderBar class="role-header" />
    <main class="role-main">
      <header class="workspace-head">
        <div class="role-frame">
          <nav class="role-crumb" :aria-label="$t('roleConfig.title')">
            <i class="el-icon-menu" aria-hidden="true" /><router-link to="/home">{{ $t('header.smartManagement') }}</router-link>
            <i class="el-icon-arrow-right" aria-hidden="true" /><span aria-current="page">{{ $t('roleConfig.title') }}</span>
          </nav>
          <div class="role-toolbar">
            <div class="role-heading"><h1>{{ $t('roleConfig.title') }}</h1>
              <span v-if="displayVersionNo != null" class="version-badge" :title="$t('roleConfig.currentVersion', {version: 'V' + displayVersionNo})">V{{ displayVersionNo }}</span>
            </div>
            <div class="toolbar-actions">
              <button type="button" class="role-btn history-action" :aria-label="$t('roleConfig.snapshotHistory')" :title="$t('roleConfig.snapshotHistory')"
                :disabled="!$route.query.agentId" @click="showSnapshotDialog = true">
                <i class="el-icon-time" aria-hidden="true" /><span>{{ $t('roleConfig.snapshotHistory') }}</span>
              </button>
              <button type="button" class="role-btn save-action" :disabled="configInteractionBlocked" @click="saveConfig">
                <i :class="roleSaving ? 'el-icon-loading' : 'el-icon-check'" aria-hidden="true" />{{ $t('roleConfig.saveConfig') }}
              </button>
            </div>
          </div>
          <div class="role-tabs" role="tablist" :aria-label="$t('roleConfig.title')">
            <button v-for="tab in editorTabs" :id="'tab-' + tab.id" :key="tab.id" type="button" role="tab"
              :aria-controls="'panel-' + tab.id" :aria-selected="activePanel === tab.id" :tabindex="activePanel === tab.id ? 0 : -1"
              @click="selectPanel(tab.id)" @keydown="navigatePanels($event, tab.id)">
              <i :class="tab.icon" aria-hidden="true" /><span>{{ $t(tab.label) }}</span>
              <span v-if="tab.id === 'devices' && deviceVoiceConfig && !deviceVoiceConfigFailed" class="tab-count">{{ deviceVoiceConfig.devices.length }}</span>
            </button>
          </div>
        </div>
      </header>
      <el-form ref="form" v-loading="agentReloading" class="role-form role-frame" :model="form" label-position="top" @submit.native.prevent>
        <section v-show="activePanel === 'basic'" id="panel-basic" class="role-pane basic-pane" role="tabpanel" aria-labelledby="tab-basic">
          <article class="role-card identity-card">
            <header class="card-head"><i class="section-icon sage el-icon-postcard" aria-hidden="true" /><h2>{{ $t('roleConfig.editor.identity') }}</h2></header>
            <div class="card-inner">
              <fieldset class="field"><legend>{{ $t('roleConfig.roleTemplate') }}</legend>
                <div class="template-options">
                  <button v-for="template in templates" :key="template.id" type="button" class="template-choice"
                    :aria-pressed="activeTemplate === template" :disabled="!agentConfigLoaded || loadingTemplate || roleSaving" @click="selectTemplate(template)">
                    <i v-if="activeTemplate === template" class="el-icon-check" aria-hidden="true" />{{ template.agentName }}
                  </button>
                </div>
              </fieldset>
              <div class="field"><label for="role-name">{{ $t('roleConfig.deviceVoice.roleName') }}</label>
                <el-input id="role-name" v-model="form.agentName" maxlength="64" :title="$t(companionName ? 'roleConfig.deviceVoice.roleNameHint' : 'roleConfig.tooltip.agentName')" />
              </div>
              <div class="field introduction"><div class="field-top"><label for="role-introduction">{{ $t('roleConfig.roleIntroduction') }}</label>
                <span class="field-count">{{ (form.systemPrompt || '').length }} / 2000</span></div>
                <el-input id="role-introduction" v-model="form.systemPrompt" type="textarea" :rows="6" resize="vertical" maxlength="2000" :placeholder="$t('roleConfig.pleaseEnterContent')" />
              </div>
            </div>
          </article>
          <div class="side-stack">
            <article class="role-card sound-card">
              <header class="card-head"><i class="section-icon peach el-icon-headset" aria-hidden="true" /><h2>{{ $t('roleConfig.editor.sound') }}</h2>
                <button type="button" class="text-action" @click="openTtsAdvancedSettings"><i class="el-icon-set-up" aria-hidden="true" />{{ $t('roleConfig.layout.soundSettings') }}</button>
              </header>
              <div class="card-inner">
                <div class="field"><label for="role-language">{{ $t('roleConfig.editor.language') }}</label>
                  <el-select id="role-language" v-model="selectedLanguage" :disabled="voiceOptionsLoading" :placeholder="$t('roleConfig.selectLanguage')" @change="handleLanguageChange">
                    <el-option v-for="lang in languageOptions" :key="lang.value" :label="lang.label" :value="lang.value" />
                  </el-select>
                </div>
                <div class="field"><label for="role-voice">{{ $t('roleConfig.editor.voice') }}</label>
                  <div class="voice-row"><el-select id="role-voice" v-model="form.ttsVoiceId" filterable :disabled="voiceOptionsLoading" :placeholder="$t('roleConfig.pleaseSelect')" @change="handleVoiceChange">
                    <el-option v-for="item in voiceOptions" :key="item.value" :label="item.label" :value="item.value">
                      <div class="voice-option"><span>{{ item.label }}</span>
                        <button v-if="hasAudioPreview(item)" type="button" class="voice-option-play"
                          :aria-label="$t('roleConfig.layout.listen') + ' · ' + item.label" @click.stop="toggleAudioPlayback(item.value)">
                          <i :class="playingVoice && !isPaused && currentPlayingVoiceId === item.value ? 'el-icon-video-pause' : 'el-icon-video-play'" aria-hidden="true" />
                        </button>
                      </div>
                    </el-option>
                  </el-select>
                  <button type="button" class="role-btn preview-action" :disabled="!canPreviewSelected || voiceOptionsLoading" :aria-pressed="selectedVoicePlaying"
                    @click="toggleAudioPlayback(form.ttsVoiceId)">
                    <i :class="selectedVoicePlaying ? 'el-icon-video-pause' : 'el-icon-video-play'" aria-hidden="true" />
                    {{ $t(selectedVoicePlaying ? 'roleConfig.editor.pause' : 'roleConfig.layout.listen') }}
                  </button></div>
                </div>
                <div class="sample-panel">
                  <img src="@/assets/role/reading-companion.webp" alt="" class="sample-portrait" />
                  <div class="sample-details">
                    <div class="sample-meta"><span>{{ $t('roleConfig.layout.sample') }}</span>
                      <span v-if="sampleDuration">{{ $t('roleConfig.layout.seconds', {seconds: sampleDuration.toFixed(1)}) }}</span></div>
                    <p v-if="sampleMetadata">{{ sampleMetadata.caption }}</p>
                    <p v-else-if="hasAudioPreview(previewVoice)">{{ previewVoice.name }}</p>
                    <p v-else-if="agentConfigLoaded && !voiceOptionsLoading">{{ $t(form.ttsVoiceId ? 'roleConfig.noPreviewAudio' : 'roleConfig.selectVoiceFirst') }}</p>
                    <div v-if="sampleMetadata" class="waveform" aria-hidden="true">
                      <b v-for="(height, index) in sampleMetadata.peaks" :key="index" :style="{height:height + 'px'}"
                        :class="{played: sampleProgress > index / sampleMetadata.peaks.length}" />
                    </div>
                    <progress v-else-if="sampleDuration && currentPlayingVoiceId" class="sample-progress" :value="sampleProgress" max="1" :aria-label="$t('roleConfig.layout.sample')" />
                  </div>
                </div>
                <audio ref="voicePlayer" preload="none" hidden />
              </div>
            </article>
            <aside v-if="$route.query.agentId" class="device-strip">
              <i class="device-icon el-icon-monitor" aria-hidden="true" />
              <div class="device-summary"><span class="device-label">{{ $t('roleConfig.editor.devices') }}</span>
                <span v-if="deviceVoiceConfigFailed">{{ $t('roleConfig.deviceVoice.unavailable') }}</span>
                <span v-else-if="!deviceVoiceConfig">{{ $t('roleConfig.deviceVoice.loading') }}</span>
                <span v-else-if="!deviceVoiceConfig.devices.length">{{ $t('roleConfig.deviceVoice.noDevice') }}</span>
                <template v-else><div v-for="device in deviceVoiceConfig.devices" :key="device.id" class="device-line">
                  <strong>{{ device.alias || device.board }}</strong>
                  <span class="presence" :class="{connected: device.presence === 'READY'}">{{ $t('roleConfig.deviceVoice.connection.' + device.presence) }}</span>
                </div></template>
              </div>
              <button type="button" class="text-action" @click="selectPanel('devices', true)">{{ $t('roleConfig.layout.viewDevices') }}<i class="el-icon-arrow-right" aria-hidden="true" /></button>
            </aside>
          </div>
        </section>
        <section v-show="activePanel === 'models'" id="panel-models" class="role-pane models-pane" role="tabpanel" aria-labelledby="tab-models">
          <article v-for="group in modelGroups" :key="group.id" class="role-card">
            <header class="card-head"><i class="section-icon" :class="group.icon" aria-hidden="true" /><h2>{{ $t('roleConfig.layout.' + group.id) }}</h2></header>
            <div class="model-list"><div v-for="model in group.models" :key="model.key" class="model-row">
              <el-tooltip :content="$t('roleConfig.tooltip.' + model.type.toLowerCase())" placement="top" effect="light">
                <label :for="'role-model-' + model.type">{{ $t('roleConfig.layout.' + model.type.toLowerCase()) }}<small>{{ model.type }}</small></label>
              </el-tooltip>
              <el-select :id="'role-model-' + model.type" v-model="form.model[model.key]" filterable
                :disabled="model.type === 'TTS' && voiceOptionsLoading" :placeholder="$t('roleConfig.pleaseSelect')" @change="handleModelChange(model.type, $event)">
                <el-option v-for="item in modelOptions[model.type === 'SLM' ? 'LLM' : model.type]" :key="item.value" :label="item.label" :value="item.value" />
              </el-select>
            </div></div>
          </article>
          <article class="role-card intent-card">
            <header class="card-head"><i class="section-icon teal el-icon-connection" aria-hidden="true" /><h2>{{ $t('roleConfig.layout.tools') }}</h2>
              <button type="button" class="text-action" :disabled="!functionsEnabled || agentReloading || !agentFunctionsLoaded" @click="openFunctionDialog">
                <i class="el-icon-edit-outline" aria-hidden="true" />{{ $t('roleConfig.editFunctions') }}</button>
            </header>
            <div class="tools-body"><div class="field">
              <el-tooltip :content="$t('roleConfig.tooltip.intent')" placement="top" effect="light"><label for="role-intent">{{ $t('roleConfig.layout.intent') }} <small>Intent</small></label></el-tooltip>
              <el-select id="role-intent" v-model="form.model.intentModelId" filterable :placeholder="$t('roleConfig.pleaseSelect')" @change="handleModelChange('Intent', $event)">
                <el-option v-for="item in visibleIntents" :key="item.value" :label="item.label" :value="item.value" />
              </el-select>
            </div>
            <div class="capabilities"><div class="field-top"><strong>{{ $t('roleConfig.layout.enabledTools') }}</strong>
              <span v-if="agentFunctionsLoaded" class="field-count">{{ $t('roleConfig.layout.count', {count: functionsEnabled ? currentFunctions.length : 0}) }}</span></div>
              <ul v-if="functionsEnabled && currentFunctions.length" class="tool-tags">
                <li v-for="func in currentFunctions" :key="func.id || func.name"><i class="el-icon-check" aria-hidden="true" /><span>{{ func.name || func.id }}</span></li>
              </ul>
            </div></div>
          </article>
        </section>
        <section v-show="activePanel === 'memory'" id="panel-memory" class="role-pane memory-pane" role="tabpanel" aria-labelledby="tab-memory">
          <article class="role-card"><header class="card-head"><i class="section-icon sage el-icon-notebook-2" aria-hidden="true" /><h2>{{ $t('roleConfig.layout.roleMemory') }}</h2></header>
            <div class="card-inner"><div class="field">
              <el-tooltip :content="$t('roleConfig.tooltip.memory')" placement="top" effect="light"><label for="role-memory-model">{{ $t('roleConfig.memory') }}</label></el-tooltip>
              <el-select id="role-memory-model" v-model="form.model.memModelId" filterable :placeholder="$t('roleConfig.pleaseSelect')" @change="handleModelChange('Memory', $event)">
                <el-option v-for="item in modelOptions.Memory" :key="item.value" :label="item.label" :value="item.value" />
              </el-select>
            </div>
            <fieldset v-if="form.model.memModelId !== 'Memory_nomem'" class="field"><legend>{{ $t('home.chatHistory') }}</legend>
              <el-radio-group v-model="form.chatHistoryConf" @change="updateChatHistoryConf">
                <el-radio :label="1">{{ $t('roleConfig.reportText') }}</el-radio><el-radio :label="2">{{ $t('roleConfig.reportTextVoice') }}</el-radio>
              </el-radio-group>
            </fieldset>
            <div class="field"><label for="role-memory">{{ $t('roleConfig.memoryHis') }}</label>
              <el-input id="role-memory" v-model="form.summaryMemory" type="textarea" :rows="4" resize="vertical" maxlength="2000" show-word-limit
                :disabled="form.model.memModelId !== 'Memory_mem_local_short'" />
            </div></div>
          </article>
          <div class="memory-stack">
            <article class="role-card"><header class="card-head"><i class="section-icon teal el-icon-link" aria-hidden="true" /><h2>{{ $t('roleConfig.contextProvider') }}</h2>
              <button type="button" class="text-action" @click="openContextProviderDialog">{{ $t('roleConfig.editContextProvider') }}</button></header>
              <div class="card-inner"><p>{{ $t('roleConfig.contextProviderSuccess', {count: currentContextProviders.length}) }}</p>
                <a class="doc-link" href="https://github.com/xinnan-tech/xiaozhi-esp32-server/blob/main/docs/context-provider-integration.md" target="_blank" rel="noopener noreferrer">
                  {{ $t('roleConfig.contextProviderDocLink') }} <i class="el-icon-top-right" aria-hidden="true" /></a></div>
            </article>
            <article class="role-card"><header class="card-head"><i class="section-icon peach el-icon-price-tag" aria-hidden="true" /><h2>{{ $t('roleConfig.editor.tags') }}</h2></header>
              <div class="card-inner tag-row">
                <el-tag v-for="tag in dynamicTags" :key="tag.id" closable :disable-transitions="true" @close="handleClose(tag.id)">{{ tag.tagName }}</el-tag>
                <el-input v-if="inputVisible" ref="saveTagInput" v-model="inputValue" size="small" maxlength="20" :label="$t('roleConfig.addTag')" @keyup.enter.native="handleInputConfirm" @blur="handleInputConfirm" />
                <button v-else type="button" class="text-action" @click="showInput"><i class="el-icon-plus" aria-hidden="true" />{{ $t('roleConfig.addTag') }}</button>
              </div>
            </article>
          </div>
        </section>
        <section v-if="$route.query.agentId" v-show="activePanel === 'devices'" id="panel-devices" class="role-pane" role="tabpanel" aria-labelledby="tab-devices">
          <article class="role-card"><header class="card-head"><i class="section-icon sage el-icon-monitor" aria-hidden="true" /><h2>{{ $t('roleConfig.editor.devices') }}</h2></header>
            <div class="card-inner device-detail">
              <p v-if="companionName" class="bound-role">{{ companionName }} · {{ $t('roleConfig.deviceVoice.boundRole', {name: deviceVoiceConfig.roleName}) }}</p>
              <DeviceVoiceConfigPanel :config="deviceVoiceConfig" :failed="deviceVoiceConfigFailed" />
            </div>
          </article>
        </section>
        <div class="form-foot"><p><i class="el-icon-info" aria-hidden="true" />{{ $t('roleConfig.restartNotice') }}</p>
          <button type="button" class="text-action" :disabled="configInteractionBlocked" @click="resetConfig">{{ $t('roleConfig.reset') }}</button></div>
      </el-form>
    </main>
    <function-dialog
      v-model="showFunctionDialog"
      :functions="currentFunctions"
      :all-functions="allFunctions"
      :agent-id="$route.query.agentId"
      @update-functions="handleUpdateFunctions"
      @dialog-closed="handleDialogClosed"
    />
    <context-provider-dialog
      :visible.sync="showContextProviderDialog"
      :providers="currentContextProviders"
      @confirm="handleUpdateContext"
    />
    <tts-advanced-settings
      :visible.sync="showTtsAdvancedDialog"
      :settings="ttsSettings"
      :checked-replacement-word-ids="checkedReplacementWordIds"
      @save="handleTtsSettingsSave"
    />
      <agent-snapshot-dialog
        v-if="$route.query.agentId"
        :visible.sync="showSnapshotDialog"
        :agent-id="$route.query.agentId"
        :current-version-no="currentVersionNo"
        @restored="handleSnapshotRestored"
      />
    <footer class="role-footer"><version-footer /></footer>
  </div>
</template>

<script>
import Api from "@/apis/api";
import { getServiceUrl } from "@/apis/api";
import RequestService from "@/apis/httpRequest";
import FunctionDialog from "@/components/FunctionDialog.vue";
import ContextProviderDialog from "@/components/ContextProviderDialog.vue";
import TtsAdvancedSettings from "@/components/TtsAdvancedSettings.vue";
import AgentSnapshotDialog from "@/components/AgentSnapshotDialog.vue";
import HeaderBar from "@/components/HeaderBar.vue";
import i18n from "@/i18n";
import featureManager from "@/utils/featureManager"; 
import VersionFooter from "@/components/VersionFooter.vue";
import DeviceVoiceConfigPanel from "@/components/DeviceVoiceConfigPanel.vue";
import { getDeviceVoiceConfig } from "@/apis/module/deviceDiagnostics";
import voiceSamples from "@/assets/role/voice-samples.json";

export default {
  name: "RoleConfigPage",
  components: { HeaderBar, FunctionDialog, ContextProviderDialog, TtsAdvancedSettings, AgentSnapshotDialog,
    VersionFooter, DeviceVoiceConfigPanel },
  data() {
    return {
      activePanel: 'basic',
      showContextProviderDialog: false,
      showTtsAdvancedDialog: false,
      showSnapshotDialog: false,
      ttsSettings: {
        volume: 0,
        speed: 0,
        pitch: 0
      },
      tempSummaryMemory: "",
      form: {
        agentCode: "",
        agentName: "",
        ttsVoiceId: "",
        ttsVolume: null,
        ttsRate: null,
        ttsPitch: null,
        chatHistoryConf: 0,
        systemPrompt: "",
        summaryMemory: "",
        langCode: "",
        language: "",
        sort: "",
        model: {
          ttsModelId: "",
          vadModelId: "",
          asrModelId: "",
          llmModelId: "",
          slmModelId: "",
          vllmModelId: "",
          memModelId: "",
          intentModelId: "",
        },
      },
      models: [
        { key: "vadModelId", type: "VAD", group: "speech", feature: "vad" },
        { key: "asrModelId", type: "ASR", group: "speech", feature: "asr" },
        { key: "llmModelId", type: "LLM", group: "dialog" },
        { key: "slmModelId", type: "SLM", group: "dialog" },
        { key: "vllmModelId", type: "VLLM", group: "dialog" },
        { key: "intentModelId", type: "Intent" },
        { key: "memModelId", type: "Memory" },
        { key: "ttsModelId", type: "TTS", group: "speech" },
      ],
      llmModeTypeMap: new Map(),
      modelOptions: {},
      templates: [],
      loadingTemplate: false,
      voiceOptions: [],
      voiceDetails: {}, // 保存完整的音色信息
      showFunctionDialog: false,
      currentVersionNo: null,
      deviceVoiceConfig: null,
      deviceVoiceConfigFailed: false,
      deviceVoiceConfigRequest: 0,
      deviceVoiceConfigTimer: null,
      currentFunctions: [],
      currentContextProviders: [],
      allFunctions: [],
      originalFunctions: [],
      playingVoice: false,
      isPaused: false,
      previewRequest: 0,
      previewPosition: 0,
      mediaDuration: 0,
      currentPlayingVoiceId: null,
      // 语言筛选相关状态
      languageOptions: [], // 语言选项列表
      selectedLanguage: '', // 当前选中的语言
      ttsLanguageTouched: false,
      ttsVoiceTouched: false,
      voiceFetchSeq: 0,
      voiceOptionsLoading: false,
      lastValidTtsDraft: null,
      agentReloading: false,
      agentReloadSeq: 0,
      agentConfigFetchSeq: 0,
      agentTagsFetchSeq: 0,
      currentVersionFetchSeq: 0,
      agentConfigLoaded: false,
      savedRoleFields: {},
      roleSaving: false,
      agentFunctionsLoaded: false,
      agentTagsLoaded: false,
      currentVersionLoaded: false,
      pluginMetadataReady: false,
      pluginMetadataLoading: null,
      // 功能状态
      featureStatus: {
        vad: false, // 语言检测活动功能状态
        asr: false, // 语音识别功能状态
      },
      dynamicTags: [],
      originalTagNames: [],
      inputVisible: false,
      inputValue: '',
      checkedReplacementWordIds: []
    };
  },
  computed: {
    editorTabs() {
      const tabs = [
        {id: 'basic', label: 'roleConfig.layout.basic', icon: 'el-icon-user'},
        {id: 'models', label: 'roleConfig.layout.models', icon: 'el-icon-set-up'},
        {id: 'memory', label: 'roleConfig.layout.memory', icon: 'el-icon-collection'}
      ];
      if (this.$route.query.agentId) tabs.push({id: 'devices', label: 'roleConfig.editor.devices', icon: 'el-icon-monitor'});
      return tabs;
    },
    modelGroups() {
      return [
        {id: 'dialogModels', icon: 'sage el-icon-chat-dot-round', models: this.models.filter(model => model.group === 'dialog')},
        {id: 'speechModels', icon: 'peach el-icon-microphone', models: this.models.filter(model => model.group === 'speech' && (!model.feature || this.featureStatus[model.feature]))}
      ];
    },
    visibleIntents() {
      return (this.modelOptions.Intent || []).filter(option => !option.isHidden);
    },
    functionsEnabled() {
      return this.form.model.intentModelId !== 'Intent_nointent';
    },
    companionName() {
      return this.deviceVoiceConfig?.companionName || '';
    },
    previewVoice() {
      return this.voiceDetails[this.currentPlayingVoiceId || this.form.ttsVoiceId];
    },
    sampleMetadata() {
      const voice = this.previewVoice;
      if (!voice || voice.isClone) return null;
      const url = voice.voiceDemo || voice.voice_demo;
      return typeof url === 'string' && url.startsWith('/voice-samples/') ? voiceSamples[url] || null : null;
    },
    sampleDuration() {
      return this.sampleMetadata?.duration || (this.currentPlayingVoiceId ? this.mediaDuration : 0);
    },
    sampleProgress() {
      return this.sampleDuration ? Math.min(1, this.previewPosition / this.sampleDuration) : 0;
    },
    activeTemplate() {
      const prompt = this.form.systemPrompt;
      const matches = this.templates.filter(template => template.systemPrompt
        ? template.systemPrompt === prompt : template.agentName === this.form.agentName);
      return matches.find(template => template.agentName === this.form.agentName) || matches[0] || null;
    },
    canPreviewSelected() {
      return this.hasAudioPreview(this.voiceDetails[this.form.ttsVoiceId]);
    },
    selectedVoicePlaying() {
      return this.playingVoice && !this.isPaused && this.currentPlayingVoiceId === this.form.ttsVoiceId;
    },
    displayVersionNo() {
      return this.deviceVoiceConfig?.savedVersion ?? this.currentVersionNo;
    },
    configInteractionBlocked() {
      return this.roleSaving || this.agentReloading
        || this.voiceOptionsLoading
        || !this.agentConfigLoaded
        || !this.agentFunctionsLoaded
        || !this.agentTagsLoaded;
    }
  },
  watch: {
    'form.ttsVoiceId'() { this.stopVoicePreview(); },
    'form.model.ttsModelId'() { this.stopVoicePreview(); },
    '$route.query.agentId'(agentId) {
      this.activePanel = 'basic';
      this.stopVoicePreview();
      this.deviceVoiceConfig = null;
      this.deviceVoiceConfigFailed = false;
      if (agentId) {
        this.reloadAgentPage(agentId, { closeEditors: true });
      } else {
        this.refreshDeviceVoiceConfig(agentId);
      }
    }
  },
  methods: {
    selectPanel(id, focusTab = false) {
      if (id !== 'basic' && this.activePanel === 'basic') this.stopVoicePreview();
      this.activePanel = id;
      this.$nextTick(() => {
        if (focusTab) this.$el.querySelector('#tab-' + id)?.focus({preventScroll: true});
        const top = this.$el.querySelector('.role-main').getBoundingClientRect().top;
        if (top < 0) window.scrollBy(0, top);
      });
    },
    navigatePanels(event, id) {
      const tabs = this.editorTabs;
      const index = tabs.findIndex(tab => tab.id === id);
      const next = {ArrowLeft: (index + tabs.length - 1) % tabs.length, ArrowRight: (index + 1) % tabs.length, Home: 0, End: tabs.length - 1}[event.key];
      if (next === undefined) return;
      event.preventDefault();
      this.selectPanel(tabs[next].id, true);
    },
    async refreshDeviceVoiceConfig(agentId) {
      const request = ++this.deviceVoiceConfigRequest;
      clearTimeout(this.deviceVoiceConfigTimer);
      if (!agentId) return;
      const isCurrent = () => request === this.deviceVoiceConfigRequest && this.$route.query.agentId === agentId;
      try {
        const config = await getDeviceVoiceConfig(agentId);
        if (isCurrent()) {
          this.deviceVoiceConfig = config;
          this.deviceVoiceConfigFailed = false;
        }
      } catch {
        if (isCurrent()) this.deviceVoiceConfigFailed = true;
      } finally {
        if (isCurrent()) {
          this.deviceVoiceConfigTimer = setTimeout(() => this.refreshDeviceVoiceConfig(agentId), 8000);
        }
      }
    },
    goToHome() {
      this.$router.push("/home");
    },
    normalizeFunctionParams(params, fallback = {}) {
      if (params === null || params === undefined || params === '') {
        return { ...fallback };
      }
      if (typeof params === 'string') {
        try {
          const parsed = JSON.parse(params);
          return parsed && typeof parsed === 'object' && !Array.isArray(parsed)
            ? parsed
            : { ...fallback };
        } catch (error) {
          return { ...fallback };
        }
      }
      if (typeof params === 'object' && !Array.isArray(params)) {
        return { ...params };
      }
      return { ...fallback };
    },
    editableRoleFields() {
      return {
        agentCode: this.form.agentCode,
        agentName: this.form.agentName,
        asrModelId: this.form.model.asrModelId,
        vadModelId: this.form.model.vadModelId,
        llmModelId: this.form.model.llmModelId,
        slmModelId: this.form.model.slmModelId,
        vllmModelId: this.form.model.vllmModelId,
        ttsModelId: this.form.model.ttsModelId,
        chatHistoryConf: this.form.chatHistoryConf,
        memModelId: this.form.model.memModelId,
        intentModelId: this.form.model.intentModelId,
        systemPrompt: this.form.systemPrompt,
        summaryMemory: this.form.summaryMemory,
        langCode: this.form.langCode,
        language: this.form.language,
        sort: this.form.sort,
        functions: this.currentFunctions.map((item) => {
          return {
            pluginId: item.id,
            paramInfo: this.normalizeFunctionParams(item.params),
          };
        }),
        contextProviders: this.currentContextProviders,
        correctWordFileIds: this.checkedReplacementWordIds,
        ttsVolume: this.form.ttsVolume,
        ttsRate: this.form.ttsRate,
        ttsPitch: this.form.ttsPitch,
      };
    },
    async saveConfig() {
      if (this.configInteractionBlocked) {
        return;
      }
      const configData = {};
      for (const [field, value] of Object.entries(this.editableRoleFields())) {
        if (value != null && JSON.stringify(value) !== JSON.stringify(this.savedRoleFields[field])) {
          configData[field] = value;
        }
      }
      const tagNames = this.dynamicTags.map(tag => tag.tagName);
      const tagsChanged = !this.isSameStringList(tagNames, this.originalTagNames);
      if (tagsChanged) {
        configData.tagNames = tagNames;
      }
      if (this.shouldSubmitTtsLanguage()) {
        configData.ttsLanguage = this.selectedLanguage;
      }
      if (this.ttsVoiceTouched && this.form.ttsVoiceId !== null && this.form.ttsVoiceId !== undefined) {
        configData.ttsVoiceId = this.form.ttsVoiceId;
      }
      const submittedTtsLanguageTouched = this.ttsLanguageTouched;
      const submittedTtsVoiceTouched = this.ttsVoiceTouched;
      const submittedTtsLanguage = configData.ttsLanguage;
      const submittedTtsVoiceId = configData.ttsVoiceId;
      const submittedVoiceFetchSeq = this.voiceFetchSeq;

      const submittedFields = JSON.parse(JSON.stringify(configData));
      const agentId = this.$route.query.agentId;
      const saveFailed = (messageKey) => {
        this.roleSaving = false;
        if (this.$route.query.agentId === agentId) this.$message.error(i18n.t(messageKey));
      };
      this.roleSaving = true;
      Api.agent.updateAgentConfig(agentId, configData, ({ data }) => {
        if (this.$route.query.agentId !== agentId) {
          this.roleSaving = false;
          return;
        }
        if (data.code === 0) {
          this.savedRoleFields = { ...this.savedRoleFields, ...submittedFields };
          const afterSave = () => {
            this.roleSaving = false;
            if (this.$route.query.agentId !== agentId) return;
            if (tagsChanged) {
              this.originalTagNames = [...tagNames];
            }
            if (submittedVoiceFetchSeq === this.voiceFetchSeq
              && submittedTtsLanguageTouched
              && this.selectedLanguage === submittedTtsLanguage) {
              this.form.ttsLanguage = submittedTtsLanguage;
              this.ttsLanguageTouched = false;
            }
            if (submittedVoiceFetchSeq === this.voiceFetchSeq
              && submittedTtsVoiceTouched
              && this.form.ttsVoiceId === submittedTtsVoiceId) {
              this.ttsVoiceTouched = false;
            }
            if (submittedVoiceFetchSeq === this.voiceFetchSeq) {
              this.lastValidTtsDraft = this.captureTtsDraft();
            }
            this.$message.success({
              message: i18n.t("roleConfig.saveSuccess"),
              showClose: true,
            });
            this.fetchCurrentVersion(agentId);
            this.deviceVoiceConfig = null;
            this.deviceVoiceConfigFailed = false;
            this.refreshDeviceVoiceConfig(agentId);
          };
          if (submittedTtsVoiceId) {
            Api.agent.getDeviceConfig(agentId, ({ data: readback }) => {
              if (readback?.code === 0 && readback.data?.ttsVoiceId === submittedTtsVoiceId) afterSave();
              else saveFailed("roleConfig.saveFailed");
            }, () => saveFailed("roleConfig.fetchConfigFailed"));
          } else {
            afterSave();
          }
        } else {
          this.roleSaving = false;
          this.$message.error({
            message: data.msg || i18n.t("roleConfig.saveFailed"),
            showClose: true,
          });
        }
      }, () => saveFailed("roleConfig.saveFailed"));
      
    },
    async reloadAgentPage(agentId, options = {}) {
      if (!agentId) {
        return false;
      }
      const requestSeq = ++this.agentReloadSeq;
      this.agentReloading = true;
      this.deviceVoiceConfig = null;
      this.deviceVoiceConfigFailed = false;
      this.refreshDeviceVoiceConfig(agentId);
      if (options.closeEditors) {
        this.showSnapshotDialog = false;
        this.showFunctionDialog = false;
        this.showContextProviderDialog = false;
        this.showTtsAdvancedDialog = false;
        this.inputVisible = false;
      }

      const results = await Promise.all([
        this.fetchAgentConfig(agentId, { showError: false }),
        this.getAgentTags(agentId, { showError: false }),
        this.fetchCurrentVersion(agentId, { showError: false })
      ]);
      if (requestSeq !== this.agentReloadSeq) {
        return false;
      }

      this.agentReloading = false;
      if (!this.pluginMetadataReady && this.agentConfigLoaded) {
        this.$message.error(i18n.t("roleConfig.fetchPluginsFailed"));
      } else if (!results.every(Boolean)) {
        this.$message.error(i18n.t("roleConfig.fetchConfigFailed"));
      }
      return results.every(Boolean);
    },
    handleSnapshotRestored() {
      const agentId = this.$route.query.agentId;
      if (agentId) {
        this.reloadAgentPage(agentId, { closeEditors: true });
      }
    },
    fetchCurrentVersion(agentId, options = {}) {
      const requestSeq = ++this.currentVersionFetchSeq;
      this.currentVersionLoaded = false;
      if (!agentId) {
        this.currentVersionNo = null;
        this.currentVersionLoaded = true;
        return Promise.resolve(true);
      }

      return new Promise((resolve) => {
        const handleFailure = (error) => {
          if (requestSeq !== this.currentVersionFetchSeq) {
            resolve(false);
            return;
          }
          this.currentVersionLoaded = false;
          if (options.showError !== false) {
            this.$message.error(error?.data?.msg || i18n.t("roleConfig.fetchConfigFailed"));
          }
          resolve(false);
        };
        Api.agent.getDeviceConfig(agentId, ({ data }) => {
          if (requestSeq !== this.currentVersionFetchSeq) {
            resolve(false);
            return;
          }
          if (data?.code === 0) {
            this.currentVersionNo = data.data?.currentVersionNo || null;
            this.currentVersionLoaded = true;
            resolve(true);
          } else {
            handleFailure(data);
          }
        }, handleFailure);
      });
    },
    resetConfig() {
      this.$confirm(i18n.t("roleConfig.confirmReset"), i18n.t("message.info"), {
        confirmButtonText: i18n.t("button.ok"),
        cancelButtonText: i18n.t("button.cancel"),
        type: "warning",
      })
        .then(() => {
          this.selectedLanguage = "";
          this.ttsLanguageTouched = true;
          this.ttsVoiceTouched = true;
          this.form = {
            agentCode: "",
            agentName: "",
            ttsVoiceId: "",
            ttsLanguage: "",
            chatHistoryConf: 0,
            systemPrompt: "",
            summaryMemory: "",
            langCode: "",
            language: "",
            sort: "",
            model: {
              ttsModelId: "",
              vadModelId: "",
              asrModelId: "",
              llmModelId: "",
              slmModelId: "",
              vllmModelId: "",
              memModelId: "",
              intentModelId: "",
            },
          };
          this.fetchVoiceOptions("");
          this.dynamicTags = [];
          this.currentFunctions = [];
          this.$message.success({
            message: i18n.t("roleConfig.resetSuccess"),
            showClose: true,
          });
        })
        .catch(() => {});
    },
    fetchTemplates() {
      Api.agent.getAgentTemplate(({ data }) => {
        if (data.code === 0) {
          this.templates = data.data;
        } else {
          this.$message.error(data.msg || i18n.t("roleConfig.fetchTemplatesFailed"));
        }
      });
    },
    selectTemplate(template) {
      if (this.loadingTemplate || !this.agentConfigLoaded || this.roleSaving) return;
      this.stopVoicePreview();
      this.loadingTemplate = true;
      try {
        this.applyTemplateData(template);
        this.$message.success({
          message: `${template.agentName}${i18n.t("roleConfig.templateApplied")}`,
          showClose: true,
        });
      } catch (error) {
        this.$message.error({
          message: i18n.t("roleConfig.applyTemplateFailed"),
          showClose: true,
        });
        console.error("应用模板失败:", error);
      } finally {
        this.loadingTemplate = false;
      }
    },
    applyTemplateData(templateData) {
      const rollbackState = this.cloneTtsDraft(this.lastValidTtsDraft) || this.captureTtsDraft();
      const currentLanguage = this.selectedLanguage;
      this.form = {
        ...this.form,
        agentName: templateData.agentName || this.form.agentName,
        ttsVoiceId: templateData.ttsVoiceId || this.form.ttsVoiceId,
        chatHistoryConf: templateData.chatHistoryConf ?? this.form.chatHistoryConf,
        systemPrompt: templateData.systemPrompt || this.form.systemPrompt,
        summaryMemory: templateData.summaryMemory || this.form.summaryMemory,
        langCode: templateData.langCode || this.form.langCode,
        model: {
          ttsModelId: templateData.ttsModelId || this.form.model.ttsModelId,
          vadModelId: templateData.vadModelId || this.form.model.vadModelId,
          asrModelId: templateData.asrModelId || this.form.model.asrModelId,
          llmModelId: templateData.llmModelId || this.form.model.llmModelId,
          slmModelId: templateData.slmModelId || this.form.model.slmModelId,
          vllmModelId: templateData.vllmModelId || this.form.model.vllmModelId,
          memModelId: templateData.memModelId || this.form.model.memModelId,
          intentModelId: templateData.intentModelId || this.form.model.intentModelId,
        },
      };
      if (templateData.ttsLanguage) {
        this.selectedLanguage = templateData.ttsLanguage;
      }
      if (templateData.ttsModelId || templateData.ttsVoiceId || templateData.ttsLanguage) {
        this.fetchVoiceOptions(this.form.model.ttsModelId, {
          autoSelectVoice: true,
          preferredLanguage: templateData.ttsLanguage || (templateData.ttsVoiceId ? "" : currentLanguage),
          preferredVoiceId: templateData.ttsVoiceId || "",
          rollbackState,
          markTouched: true
        });
      }
    },
    buildCurrentFunctions(savedMappings) {
      if (!Array.isArray(savedMappings)) {
        throw new TypeError("Invalid agent function mappings");
      }
      return savedMappings.map((mapping) => {
        const pluginId = mapping.pluginId || mapping.id;
        const meta = this.pluginMetadataReady
          ? this.allFunctions.find((item) => item.id === pluginId)
          : null;
        return {
          id: pluginId,
          name: meta?.name || mapping.name || pluginId,
          params: this.normalizeFunctionParams(mapping.paramInfo ?? mapping.params, meta?.params || {}),
          fieldsMeta: meta?.fieldsMeta || []
        };
      }).filter((item) => item.id);
    },
    enrichCurrentFunctionsWithMetadata() {
      if (!this.agentFunctionsLoaded || !this.pluginMetadataReady) {
        return;
      }
      this.currentFunctions = this.currentFunctions.map((item) => {
        const meta = this.allFunctions.find((candidate) => candidate.id === item.id);
        if (!meta) {
          return {
            ...item,
            params: this.normalizeFunctionParams(item.params),
            fieldsMeta: item.fieldsMeta || []
          };
        }
        return {
          ...item,
          name: meta.name || item.name || item.id,
          params: this.normalizeFunctionParams(item.params, meta.params),
          fieldsMeta: meta.fieldsMeta || []
        };
      });
      this.originalFunctions = JSON.parse(JSON.stringify(this.currentFunctions));
    },
    fetchAgentConfig(agentId, options = {}) {
      const requestSeq = ++this.agentConfigFetchSeq;
      this.agentConfigLoaded = false;
      this.agentFunctionsLoaded = false;
      this.voiceFetchSeq += 1;
      this.voiceOptionsLoading = false;

      return new Promise((resolve) => {
        const handleFailure = (error) => {
          if (requestSeq !== this.agentConfigFetchSeq) {
            resolve(false);
            return;
          }
          this.agentConfigLoaded = false;
          this.agentFunctionsLoaded = false;
          if (options.showError !== false) {
            this.$message.error(error?.data?.msg || i18n.t("roleConfig.fetchConfigFailed"));
          }
          resolve(false);
        };

        Api.agent.getDeviceConfig(agentId, ({ data }) => {
          if (requestSeq !== this.agentConfigFetchSeq) {
            resolve(false);
            return;
          }
          if (data?.code !== 0 || !data.data) {
            handleFailure(data);
            return;
          }

          try {
            const agentData = data.data;
            if (agentData.functions != null && !Array.isArray(agentData.functions)) {
              throw new TypeError("Invalid agent function mappings");
            }
            if (agentData.contextProviders != null && !Array.isArray(agentData.contextProviders)) {
              throw new TypeError("Invalid context providers");
            }
            if (agentData.correctWordFileIds != null && !Array.isArray(agentData.correctWordFileIds)) {
              throw new TypeError("Invalid correct-word mappings");
            }
            this.tempSummaryMemory = "";
            this.ttsLanguageTouched = false;
            this.ttsVoiceTouched = false;
            this.form = {
              ...this.form,
              ...agentData,
              model: {
                ttsModelId: agentData.ttsModelId,
                vadModelId: agentData.vadModelId,
                asrModelId: agentData.asrModelId,
                llmModelId: agentData.llmModelId,
                slmModelId: agentData.slmModelId,
                vllmModelId: agentData.vllmModelId,
                memModelId: agentData.memModelId,
                intentModelId: agentData.intentModelId,
              },
            };
            this.selectedLanguage = agentData.ttsLanguage || "";
            this.voiceOptions = [];
            this.voiceDetails = {};
            this.languageOptions = [];
            this.lastValidTtsDraft = this.captureTtsDraft();
            this.fetchVoiceOptions(agentData.ttsModelId, {
              preferredLanguage: agentData.ttsLanguage,
              preferredVoiceId: agentData.ttsVoiceId
            });

            this.ttsSettings = {
              volume: this.form.ttsVolume || 0,
              speed: this.form.ttsRate || 0,
              pitch: this.form.ttsPitch || 0
            };
            this.checkedReplacementWordIds = agentData.correctWordFileIds || [];
            this.currentContextProviders = agentData.contextProviders || [];
            this.currentFunctions = this.buildCurrentFunctions(agentData.functions || []);
            this.originalFunctions = JSON.parse(JSON.stringify(this.currentFunctions));
            this.savedRoleFields = JSON.parse(JSON.stringify(this.editableRoleFields()));
            this.agentFunctionsLoaded = true;
            this.agentConfigLoaded = true;

            const metadataPromise = this.pluginMetadataReady
              ? Promise.resolve(true)
              : this.fetchAllFunctions({ showError: options.showError });
            metadataPromise.then((metadataReady) => {
              if (requestSeq === this.agentConfigFetchSeq && metadataReady) {
                this.enrichCurrentFunctionsWithMetadata();
                this.updateIntentOptionsVisibility();
              }
              resolve(true);
            }).catch(handleFailure);
          } catch (error) {
            handleFailure(error);
          }
        }, handleFailure);
      });
    },
    fetchModelOptions() {
      this.models.forEach((model) => {
        if (model.type != "LLM") {
          Api.model.getModelNames(model.type, "", ({ data }) => {
            if (data.code === 0) {
              this.$set(
                this.modelOptions,
                model.type,
                data.data.map((item) => ({
                  value: item.id,
                  label: item.modelName,
                  isHidden: false,
                }))
              );

              // 如果是意图识别选项，需要根据当前LLM类型更新可见性
              if (model.type === "Intent") {
                this.updateIntentOptionsVisibility();
              }
            } else {
              this.$message.error(data.msg || i18n.t("roleConfig.fetchModelsFailed"));
            }
          });
        } else {
          Api.model.getLlmModelCodeList("", ({ data }) => {
            if (data.code === 0) {
              let LLMdata = [];
              data.data.forEach((item) => {
                LLMdata.push({
                  value: item.id,
                  label: item.modelName,
                  isHidden: false,
                });
                this.llmModeTypeMap.set(item.id, item.type);
              });
              this.$set(this.modelOptions, model.type, LLMdata);
            } else {
              this.$message.error(data.msg || i18n.t("roleConfig.fetchModelsFailed"));
            }
          });
        }
      });
    },
    fetchVoiceOptions(modelId, options = {}) {
      const requestSeq = ++this.voiceFetchSeq;
      if (!modelId) {
        this.voiceOptionsLoading = false;
        this.voiceOptions = [];
        this.voiceDetails = {};
        this.languageOptions = [];
        this.selectedLanguage = '';
        this.lastValidTtsDraft = this.captureTtsDraft();
        return;
      }
      this.voiceOptionsLoading = true;
      Api.model.getModelVoices(modelId, "", ({ data }) => {
        if (requestSeq !== this.voiceFetchSeq) {
          return;
        }
        const draft = data.code === 0
          ? this.buildTtsDraft(modelId, data.data, options)
          : null;
        if (!draft) {
          this.handleVoiceOptionsFailure(requestSeq, options.rollbackState);
          return;
        }
        this.applyTtsDraft(draft, options);
        this.voiceOptionsLoading = false;
        this.lastValidTtsDraft = this.captureTtsDraft();
      }, () => {
        this.handleVoiceOptionsFailure(requestSeq, options.rollbackState);
      });
    },
    cloneTtsDraft(draft) {
      return draft ? JSON.parse(JSON.stringify(draft)) : null;
    },
    captureTtsDraft() {
      return {
        modelId: this.form.model.ttsModelId,
        language: this.selectedLanguage,
        storedLanguage: this.form.ttsLanguage,
        voiceId: this.form.ttsVoiceId,
        languageTouched: this.ttsLanguageTouched,
        voiceTouched: this.ttsVoiceTouched,
        voiceOptions: this.cloneTtsDraft(this.voiceOptions) || [],
        voiceDetails: this.cloneTtsDraft(this.voiceDetails) || {},
        languageOptions: this.cloneTtsDraft(this.languageOptions) || []
      };
    },
    restoreTtsDraft(draft) {
      const restored = this.cloneTtsDraft(draft);
      if (!restored) {
        return false;
      }
      this.form.model.ttsModelId = restored.modelId;
      this.selectedLanguage = restored.language;
      this.form.ttsLanguage = restored.storedLanguage;
      this.form.ttsVoiceId = restored.voiceId;
      this.ttsLanguageTouched = restored.languageTouched;
      this.ttsVoiceTouched = restored.voiceTouched;
      this.voiceOptions = restored.voiceOptions;
      this.voiceDetails = restored.voiceDetails;
      this.languageOptions = restored.languageOptions;
      this.lastValidTtsDraft = restored;
      return true;
    },
    splitVoiceLanguages(voice) {
      return voice && voice.languages
        ? voice.languages.split(/[、；;,，]/).map(lang => lang.trim()).filter(Boolean)
        : [];
    },
    buildTtsDraft(modelId, voices, options = {}) {
      if (!Array.isArray(voices) || voices.length === 0) {
        return null;
      }
      const voiceDetails = voices.reduce((result, voice) => {
        if (voice && voice.id) {
          result[voice.id] = voice;
        }
        return result;
      }, {});
      const validVoices = Object.values(voiceDetails);
      if (validVoices.length === 0) {
        return null;
      }

      const allLanguages = new Set();
      validVoices.forEach((voice) => {
        this.splitVoiceLanguages(voice).forEach((language) => allLanguages.add(language));
      });
      const languageOptions = Array.from(allLanguages).map((language) => ({
        value: language,
        label: language
      }));
      const languageExists = (language) => language
        && languageOptions.some((option) => option.value === language);
      const preferredVoiceId = options.preferredVoiceId || this.form.ttsVoiceId;
      const preferredVoiceLanguage = this.splitVoiceLanguages(voiceDetails[preferredVoiceId])[0] || "";
      const languageCandidates = [
        options.preferredLanguage,
        preferredVoiceLanguage,
        this.form.ttsLanguage,
        this.selectedLanguage,
        languageOptions[0]?.value
      ];
      const preferredVoiceHasNoLanguage = Boolean(
        voiceDetails[preferredVoiceId]
        && this.splitVoiceLanguages(voiceDetails[preferredVoiceId]).length === 0
      );
      let language = options.preferredLanguage === "" && preferredVoiceHasNoLanguage
        ? ""
        : languageCandidates.find(languageExists) || "";
      const filterVoices = (targetLanguage) => validVoices.filter((voice) => {
        const languages = this.splitVoiceLanguages(voice);
        return languages.length === 0 || languages.includes(targetLanguage);
      });
      let filteredVoices = filterVoices(language);
      if (filteredVoices.length === 0) {
        const fallbackVoice = validVoices.find((voice) => this.splitVoiceLanguages(voice).length > 0);
        if (fallbackVoice) {
          language = this.splitVoiceLanguages(fallbackVoice)[0];
          filteredVoices = filterVoices(language);
        } else {
          filteredVoices = validVoices;
        }
      }
      if (filteredVoices.length === 0) {
        return null;
      }

      const preferredVoice = filteredVoices.find((voice) => voice.id === preferredVoiceId);
      const voice = preferredVoice || (options.autoSelectVoice ? filteredVoices[0] : null);
      return {
        modelId,
        language,
        voiceId: voice?.id || preferredVoiceId || "",
        voiceDetails,
        languageOptions,
        voiceOptions: filteredVoices.map((item) => ({
          value: item.id,
          label: item.name,
          voiceDemo: item.voiceDemo,
          voice_demo: item.voice_demo,
          isClone: Boolean(item.isClone),
          train_status: item.trainStatus
        }))
      };
    },
    applyTtsDraft(draft, options = {}) {
      this.form.model.ttsModelId = draft.modelId;
      this.voiceDetails = draft.voiceDetails;
      this.languageOptions = draft.languageOptions;
      this.voiceOptions = draft.voiceOptions;
      this.selectedLanguage = draft.language;
      this.form.ttsLanguage = draft.language;
      this.form.ttsVoiceId = draft.voiceId;
      if (options.markTouched) {
        this.ttsLanguageTouched = true;
        this.ttsVoiceTouched = true;
      }
      this.ttsSettings = {
        volume: this.form.ttsVolume !== null && this.form.ttsVolume !== undefined ? this.form.ttsVolume : 0,
        speed: this.form.ttsRate !== null && this.form.ttsRate !== undefined ? this.form.ttsRate : 0,
        pitch: this.form.ttsPitch !== null && this.form.ttsPitch !== undefined ? this.form.ttsPitch : 0
      };
    },
    handleVoiceOptionsFailure(requestSeq, rollbackState) {
      if (requestSeq !== this.voiceFetchSeq) {
        return;
      }
      this.voiceOptionsLoading = false;
      if (!this.restoreTtsDraft(rollbackState)) {
        this.voiceOptions = [];
        this.voiceDetails = {};
        this.languageOptions = [];
      }
      this.$message.error(i18n.t("ttsModel.fetchVoicesFailed"));
    },
    getVoiceDefaultLanguage(voiceId) {
      if (!voiceId || !this.voiceDetails || !this.voiceDetails[voiceId]?.languages) {
        return "";
      }
      const languages = this.voiceDetails[voiceId].languages
        .split(/[、；;,，]/)
        .map(lang => lang.trim())
        .filter(Boolean);
      return languages[0] || "";
    },
    
    // 根据语言筛选音色
    filterVoicesByLanguage(options = {}) {
      if (!this.voiceDetails || Object.keys(this.voiceDetails).length === 0) {
        this.voiceOptions = [];
        return;
      }

      const allVoices = Object.values(this.voiceDetails);

      // 根据选中的语言筛选音色
      const filteredVoices = allVoices.filter(voice => {
        const languagesArray = this.splitVoiceLanguages(voice);
        if (languagesArray.length === 0) {
          // 未声明语言的合法音色由 provider 自行解释，不在前端强制过滤。
          return true;
        }
        return languagesArray.includes(this.selectedLanguage);
      });

      this.voiceOptions = filteredVoices.map((voice) => ({
        value: voice.id,
        label: voice.name,
        voiceDemo: voice.voiceDemo,
        voice_demo: voice.voice_demo,
        isClone: Boolean(voice.isClone),
        train_status: voice.trainStatus,
      }));

      // 检查当前选中的音色是否支持当前语言，如果不支持则选择第一个
      const currentVoiceSupportsLanguage = this.form.ttsVoiceId &&
        filteredVoices.some(voice => voice.id === this.form.ttsVoiceId);

      if (!currentVoiceSupportsLanguage && options.autoSelectVoice) {
        this.form.ttsVoiceId = filteredVoices.length > 0 ? filteredVoices[0].id : '';
        this.ttsVoiceTouched = true;
      }

      // 同步到ttsSettings（如果值为null，使用0作为显示默认值，但不修改form中的值）
      this.ttsSettings = {
        volume: this.form.ttsVolume !== null && this.form.ttsVolume !== undefined ? this.form.ttsVolume : 0,
        speed: this.form.ttsRate !== null && this.form.ttsRate !== undefined ? this.form.ttsRate : 0,
        pitch: this.form.ttsPitch !== null && this.form.ttsPitch !== undefined ? this.form.ttsPitch : 0
      };
    },
    handleLanguageChange() {
      this.ttsLanguageTouched = true;
      this.form.ttsLanguage = this.selectedLanguage;
      this.filterVoicesByLanguage({ autoSelectVoice: true });
      if (this.form.ttsVoiceId) {
        this.lastValidTtsDraft = this.captureTtsDraft();
      }
    },
    handleVoiceChange() {
      this.ttsVoiceTouched = true;
      if (this.selectedLanguage) {
        this.form.ttsLanguage = this.selectedLanguage;
        this.ttsLanguageTouched = true;
      }
      if (this.form.ttsVoiceId) {
        this.lastValidTtsDraft = this.captureTtsDraft();
      }
    },
    shouldSubmitTtsLanguage() {
      return this.ttsLanguageTouched;
    },

    handleModelChange(type, value) {
      if (type === "Intent" && value !== "Intent_nointent") {
        this.fetchAllFunctions().then((metadataReady) => {
          if (metadataReady) {
            this.enrichCurrentFunctionsWithMetadata();
          }
        });
      }
      if (type === "Memory") {
        if (value === "Memory_nomem") {
          // 无记忆功能的模型，默认不记录聊天记录
          this.form.chatHistoryConf = 0;
        } else {
          // 有记忆功能的模型，默认记录文本和语音
          this.form.chatHistoryConf = 2;
        }
        if (value === "Memory_nomem" || value === "Memory_mem_report_only") {
          this.tempSummaryMemory = this.form.summaryMemory;
          this.form.summaryMemory = "";
        } else if (this.tempSummaryMemory !== "" && this.form.summaryMemory === "") {
          this.form.summaryMemory = this.tempSummaryMemory;
          this.tempSummaryMemory = "";
        }
      }
      if (type === "LLM") {
        // 当LLM类型改变时，更新意图识别选项的可见性
        this.updateIntentOptionsVisibility();
      }
      if (type === "TTS") {
        const rollbackState = this.cloneTtsDraft(this.lastValidTtsDraft);
        this.fetchVoiceOptions(value, {
          autoSelectVoice: true,
          preferredLanguage: rollbackState?.language || this.selectedLanguage,
          rollbackState,
          markTouched: true
        });
      }
    },
    parsePluginFields(fields) {
      if (Array.isArray(fields)) {
        return fields;
      }
      if (typeof fields !== "string" || !fields.trim()) {
        return [];
      }
      try {
        const parsed = JSON.parse(fields);
        return Array.isArray(parsed) ? parsed : [];
      } catch (error) {
        return [];
      }
    },
    fetchAllFunctions(options = {}) {
      if (this.pluginMetadataReady) {
        return Promise.resolve(true);
      }
      if (this.pluginMetadataLoading) {
        return this.pluginMetadataLoading;
      }

      this.pluginMetadataLoading = new Promise((resolve) => {
        let settled = false;
        const finish = (ready, error) => {
          if (settled) {
            return;
          }
          settled = true;
          this.pluginMetadataReady = ready;
          if (!ready && options.showError !== false) {
            this.$message.error(error?.data?.msg || error?.msg || i18n.t("roleConfig.fetchPluginsFailed"));
          }
          resolve(ready);
        };

        Api.model.getPluginFunctionList(null, ({ data }) => {
          if (data?.code !== 0) {
            finish(false, data);
            return;
          }
          try {
            this.allFunctions = (data.data || []).map((item) => {
              const fieldsMeta = this.parsePluginFields(item.fields);
              const params = fieldsMeta.reduce((result, field) => {
                if (field?.key) {
                  result[field.key] = field.default;
                }
                return result;
              }, {});
              return { ...item, fieldsMeta, params };
            });
            finish(true);
          } catch (error) {
            finish(false, error);
          }
        }, (error) => finish(false, error));
      }).finally(() => {
        this.pluginMetadataLoading = null;
      });

      return this.pluginMetadataLoading;
    },
    openFunctionDialog() {
      if (this.agentReloading || !this.agentFunctionsLoaded) {
        return;
      }
      if (this.pluginMetadataReady) {
        this.enrichCurrentFunctionsWithMetadata();
        this.showFunctionDialog = true;
        return;
      }
      this.fetchAllFunctions().then((metadataReady) => {
        if (metadataReady) {
          this.enrichCurrentFunctionsWithMetadata();
          this.showFunctionDialog = true;
        }
      });
    },
    openContextProviderDialog() {
      this.showContextProviderDialog = true;
    },
    openTtsAdvancedSettings() {
      this.showTtsAdvancedDialog = true;
    },
    handleTtsSettingsSave(settings) {
      const { replacementWordIds, changedTtsFields = [], ...ttsSettings } = settings;
      this.checkedReplacementWordIds = replacementWordIds;
      // 保存TTS设置
      this.ttsSettings = ttsSettings;
      const changedFields = new Set(changedTtsFields);
      if (changedFields.has("volume")) {
        this.form.ttsVolume = ttsSettings.volume;
      }
      if (changedFields.has("speed")) {
        this.form.ttsRate = ttsSettings.speed;
      }
      if (changedFields.has("pitch")) {
        this.form.ttsPitch = ttsSettings.pitch;
      }
    },
    handleUpdateContext(providers) {
      this.currentContextProviders = providers;
    },
    handleUpdateFunctions(selected) {
      this.currentFunctions = selected;
    },
    handleDialogClosed(saved) {
      if (!saved) {
        this.currentFunctions = JSON.parse(JSON.stringify(this.originalFunctions));
      } else {
        this.originalFunctions = JSON.parse(JSON.stringify(this.currentFunctions));
      }
      this.showFunctionDialog = false;
    },
    updateIntentOptionsVisibility() {
      // 根据当前选择的LLM类型更新意图识别选项的可见性
      const currentLlmId = this.form.model.llmModelId;
      if (!currentLlmId || !this.modelOptions["Intent"]) return;

      const llmType = this.llmModeTypeMap.get(currentLlmId);
      if (!llmType) return;

      this.modelOptions["Intent"].forEach((item) => {
        if (item.value === "Intent_function_call") {
          // 如果llmType是openai或ollama，允许选择function_call
          // 否则隐藏function_call选项
          if (llmType === "openai" || llmType === "ollama") {
            item.isHidden = false;
          } else {
            item.isHidden = true;
          }
        } else {
          // 其他意图识别选项始终可见
          item.isHidden = false;
        }
      });

      // 如果当前选择的意图识别是function_call，但LLM类型不支持，则设置为可选的第一项
      if (
        this.form.model.intentModelId === "Intent_function_call" &&
        llmType !== "openai" &&
        llmType !== "ollama"
      ) {
        // 找到第一个可见的选项
        const firstVisibleOption = this.modelOptions["Intent"].find(
          (item) => !item.isHidden
        );
        if (firstVisibleOption) {
          this.form.model.intentModelId = firstVisibleOption.value;
        } else {
          // 如果没有可见选项，设置为Intent_nointent
          this.form.model.intentModelId = "Intent_nointent";
        }
      }
    },
    hasAudioPreview(voice) {
      return Boolean(voice && (voice.isClone || (voice.voiceDemo || voice.voice_demo || '').trim()));
    },
    stopVoicePreview() {
      this.previewRequest++;
      this.previewPosition = 0;
      this.mediaDuration = 0;
      const player = this.$refs.voicePlayer;
      if (player) {
        player.ontimeupdate = null;
        player.onloadedmetadata = null;
        player.onended = null;
        player.onerror = null;
        player.pause();
        if (player.hasAttribute('src')) {
          player.removeAttribute('src');
          player.load();
        }
      }
      this.playingVoice = false;
      this.isPaused = false;
      this.currentPlayingVoiceId = null;
    },
    async toggleAudioPlayback(voiceId) {
      const player = this.$refs.voicePlayer;
      if (this.currentPlayingVoiceId !== voiceId || !this.playingVoice) {
        return this.playVoicePreview(voiceId);
      }
      if (!player.paused) {
        player.pause();
        this.isPaused = true;
        return;
      }
      const request = this.previewRequest;
      try {
        await player.play();
        if (request === this.previewRequest) this.isPaused = false;
      } catch {
        if (request === this.previewRequest) {
          this.stopVoicePreview();
          this.$message.warning(this.$t('roleConfig.cannotResumeAudio'));
        }
      }
    },
    clonePreviewUrl(id) {
      return new Promise((resolve, reject) => {
        RequestService.sendRequest()
          .url(getServiceUrl() + '/voiceClone/audio/' + encodeURIComponent(id))
          .method('POST')
          .success(({ data }) => {
            if (data.code === 0 && data.data) resolve(getServiceUrl() + '/voiceClone/play/' + encodeURIComponent(data.data));
            else reject(new Error('Voice sample unavailable'));
          })
          .networkFail(reject).send();
      });
    },
    async playVoicePreview(voiceId = this.form.ttsVoiceId) {
      const voice = this.voiceDetails[voiceId];
      this.stopVoicePreview();
      if (!this.hasAudioPreview(voice)) {
        this.$message.warning(this.$t(voiceId ? 'roleConfig.noPreviewAudio' : 'roleConfig.selectVoiceFirst'));
        return;
      }
      const request = this.previewRequest;
      const player = this.$refs.voicePlayer;
      this.currentPlayingVoiceId = voiceId;
      const failed = () => {
        if (request !== this.previewRequest) return;
        this.stopVoicePreview();
        this.$message.warning(this.$t(voice.isClone ? 'roleConfig.cloneAudioPlayFailed' : 'roleConfig.audioPlayFailed'));
      };
      try {
        const url = voice.isClone ? await this.clonePreviewUrl(voice.id) : (voice.voiceDemo || voice.voice_demo).trim();
        if (request !== this.previewRequest) return;
        player.onloadedmetadata = () => {
          if (request === this.previewRequest && Number.isFinite(player.duration)) this.mediaDuration = player.duration;
        };
        player.ontimeupdate = () => {
          if (request === this.previewRequest && this.currentPlayingVoiceId === voiceId) this.previewPosition = player.currentTime;
        };
        player.onended = () => {
          if (request !== this.previewRequest) return;
          this.previewPosition = 0;
          this.playingVoice = false;
          this.isPaused = false;
          this.currentPlayingVoiceId = null;
        };
        player.onerror = failed;
        player.src = url;
        await player.play();
        if (request === this.previewRequest && !player.ended) this.playingVoice = true;
      } catch {
        failed();
      }
    },
    updateChatHistoryConf() {
      if (this.form.model.memModelId === "Memory_nomem") {
        this.form.chatHistoryConf = 0;
      }
    },
    // 加载功能状态
    async loadFeatureStatus() {
      try {
        // 确保featureManager已初始化完成
        await featureManager.waitForInitialization();
        const config = featureManager.getConfig();
        this.featureStatus.voiceprintRecognition = config.voiceprintRecognition || false;
        this.featureStatus.vad = config.vad || false;
        this.featureStatus.asr = config.asr || false;
      } catch (error) {
        console.error("加载功能状态失败:", error);
      }
    },
    handleClose(id) {
      this.dynamicTags = this.dynamicTags.filter((item) => item.id !== id);
    },

    showInput() {
      this.inputVisible = true;
      this.$nextTick(_ => {
        this.$refs.saveTagInput.$refs.input.focus();
      });
    },

    handleInputConfirm() {
      let inputValue = this.inputValue;
      if (inputValue) {
        const tag = { id: `tmp-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`, tagName: inputValue };
        this.dynamicTags.push(tag);
      }
      this.inputVisible = false;
      this.inputValue = '';
    },
    getAgentTags(agentId, options = {}) {
      const requestSeq = ++this.agentTagsFetchSeq;
      this.agentTagsLoaded = false;
      if (!agentId) {
        this.dynamicTags = [];
        this.originalTagNames = [];
        this.agentTagsLoaded = true;
        return Promise.resolve(true);
      }

      return new Promise((resolve) => {
        const handleFailure = (error) => {
          if (requestSeq !== this.agentTagsFetchSeq) {
            resolve(false);
            return;
          }
          this.agentTagsLoaded = false;
          if (options.showError !== false) {
            this.$message.error(error?.data?.msg || i18n.t("roleConfig.fetchConfigFailed"));
          }
          resolve(false);
        };
        Api.agent.getAgentTags(agentId, ({ data }) => {
          if (requestSeq !== this.agentTagsFetchSeq) {
            resolve(false);
            return;
          }
          if (data?.code === 0) {
            try {
              this.dynamicTags = Array.isArray(data.data) ? data.data : [];
              this.originalTagNames = this.dynamicTags.map(tag => tag.tagName);
              this.agentTagsLoaded = true;
              resolve(true);
            } catch (error) {
              handleFailure(error);
            }
          } else {
            handleFailure(data);
          }
        }, handleFailure);
      });
    },
    isSameStringList(left, right) {
      if (!Array.isArray(left) || !Array.isArray(right) || left.length !== right.length) {
        return false;
      }
      return left.every((value, index) => value === right[index]);
    },
    handleSaveAgentTags(agentId, tagNames = this.dynamicTags.map(tag => tag.tagName)) {
      return new Promise((resolve, reject) => {
        Api.agent.saveAgentTags(agentId, { tagNames }, ({ data }) => {
          if (data.code === 0) {
            this.originalTagNames = [...tagNames];
            resolve();
          } else {
            reject(data.msg);
          }
        });
      });
    }
  },
  beforeDestroy() {
    this.stopVoicePreview();
    this.deviceVoiceConfigRequest += 1;
    clearTimeout(this.deviceVoiceConfigTimer);
    this.agentReloadSeq += 1;
    this.agentConfigFetchSeq += 1;
    this.agentTagsFetchSeq += 1;
    this.currentVersionFetchSeq += 1;
    this.voiceFetchSeq += 1;
  },
  async mounted() {
    this.lastValidTtsDraft = this.captureTtsDraft();
    const agentId = this.$route.query.agentId;
    if (agentId) {
      this.reloadAgentPage(agentId);
    }
    this.fetchModelOptions();
    this.fetchTemplates();
    // 加载功能状态，确保featureManager已初始化
    await this.loadFeatureStatus();
  },
};
</script>

<style lang="scss" scoped src="./roleConfig.scss"></style>
