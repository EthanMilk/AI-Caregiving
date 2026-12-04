<template>
    <div class="welcome">
        <HeaderBar />
        <div class="main-wrapper">
            <div class="content-panel">
                <div class="content-area">
                    <el-card class="voice-print-card" shadow="never">
                        <div class="operation-header">
                            <h2 class="page-title">{{ $t('voicePrint.pageTitle') }}</h2>
                        </div>
                        <div v-if="ownerEnrollmentPending" class="owner-enrollment" role="status">
                            <span>{{ $t('voicePrint.ownerEnrolled') }}</span>
                            <el-tag size="small" effect="plain" type="warning">{{ $t('voicePrint.pendingAcceptance') }}</el-tag>
                        </div>
                        <S31OwnerComparison v-if="agentId" ref="ownerComparison" :key="agentId" :agent-id="agentId"
                            @owner-profile="ownerProfile = $event" />
                        <CustomTable
                            ref="paramsTable"
                            :data="voicePrintList"
                            :columns="tableColumns"
                            :loading="loading"
                            :loading-text="$t('voicePrint.loading')"
                            :show-operations="true"
                            :operations-width="252"
                            :operations-label="$t('voicePrint.action')"
                            :total="total"
                            :show-pagination="false"
                            :current-page="currentPage"
                            :page-size="pageSize"
                            :page-size-options="pageSizeOptions"
                            @size-change="handlePageSizeChange"
                            @page-change="goToPage"
                        >
                            <template slot="operations" slot-scope="scope">
                                <el-button size="mini" type="text" @click="editVoicePrint(scope.row)">{{ $t('voicePrint.edit') }}</el-button>
                                <el-button size="mini" type="text" @click="deleteVoicePrint(scope.row.id)">{{ $t('voicePrint.delete') }}</el-button>
                                <template v-if="ownerProfile && ownerProfile.speakerId === scope.row.id">
                                    <span v-if="!ownerProfile.enabled" class="paused-voice">{{ profileLabels.bypassed }}</span>
                                    <el-button size="mini" type="text" :loading="changingProfile"
                                        @click="toggleProfile">{{ ownerProfile.enabled ? profileLabels.disable : profileLabels.enable }}</el-button>
                                </template>
                            </template>
                            <template slot="footer-btns">
                                <div class="ctrl_btn">
                                    <CustomButton icon="el-icon-plus" type="add" size="small" @click="showAddDialog">{{ $t('voicePrint.add') }}</CustomButton>
                                </div>
                            </template>
                        </CustomTable>
                    </el-card>
                </div>
            </div>
        </div>

        <!-- 新增/编辑参数对话框 -->
        <voice-print-dialog :title="dialogTitle" :visible.sync="dialogVisible" :agentId="agentId" :form="paramForm"
            :keep-existing-template="keepExistingTemplate"
            @submit="handleSubmit" @cancel="dialogVisible = false" />
        <el-footer>
            <version-footer />
        </el-footer>
    </div>
</template>

<script>
import Api from "@/apis/api";
import HeaderBar from "@/components/HeaderBar.vue";
import VersionFooter from "@/components/VersionFooter.vue";
import VoicePrintDialog from "@/components/VoicePrintDialog.vue";
import S31OwnerComparison from "@/components/S31OwnerComparison.vue";
import CustomButton from "@/components/CustomButton.vue";
import CustomTable from "@/components/CustomTable.vue";

export default {
    components: { HeaderBar, VoicePrintDialog, S31OwnerComparison, VersionFooter, CustomButton, CustomTable },
    data() {
        return {
            voicePrintList: [],
            allVoicePrints: [],
            loading: false,
            dialogVisible: false,
            keepExistingTemplate: false,
            dialogTitle: this.$t('voicePrint.addSpeaker'),
            currentPage: 1,
            pageSize: 10,
            pageSizeOptions: [10, 20, 50, 100],
            total: 0,
            ownerEnrollmentPending: false,
            ownerProfile: null,
            changingProfile: false,
            paramForm: {
                id: null,
                audioId: '',
                sourceName: '',
                introduce: ''
            },
            agentId: null,
            tableColumns: []
        };
    },
    computed: {
        profileLabels() {
            return String(this.$i18n.locale).startsWith('zh')
                ? {enable: '开启问答校验', disable: '关闭问答校验', bypassed: '免声纹'}
                : {enable: 'Require voiceprint', disable: 'Skip voiceprint', bypassed: 'Voiceprint off'};
        }
    },
    created() {
        this.initTableColumns();
    },
    mounted() {
        this.loadAgent(this.$route.query.agentId);
    },
    watch: {
        '$route.query.agentId'(agentId) {
            this.loadAgent(agentId);
        }
    },
    methods: {
        async toggleProfile() {
            if (this.changingProfile || !this.ownerProfile) return;
            const view = this.$refs.ownerComparison;
            this.changingProfile = true;
            try {
                await view.setProfileEnabled(this.ownerProfile, !this.ownerProfile.enabled);
            } catch (error) {
                if (view !== this.$refs.ownerComparison) return;
                this.$message.error(error.message || this.$t('voicePrint.fetchFailed'));
                await view.refresh();
            } finally {
                if (view === this.$refs.ownerComparison) this.changingProfile = false;
            }
        },
        loadAgent(agentId) {
            this.agentId = typeof agentId === 'string' && agentId ? agentId : null;
            this.ownerEnrollmentPending = false;
            this.ownerProfile = null;
            this.changingProfile = false;
            this.allVoicePrints = [];
            this.total = 0;
            this.currentPage = 1;
            this.loading = false;
            this.updatePagedData();
            if (!this.agentId) return;

            Api.agent.getOwnerVoiceprintEnrollment(agentId, (status) => {
                if (this.agentId === agentId) {
                    this.ownerEnrollmentPending = status?.state === 'PENDING_ACCEPTANCE';
                }
            });
            this.fetchVoicePrints();
        },
        initTableColumns() {
            this.tableColumns = [
                { prop: 'sourceName', label: this.$t('voicePrint.name'), align: 'center' },
                { prop: 'introduce', label: this.$t('voicePrint.description'), align: 'center' },
                { prop: 'createDate', label: this.$t('voicePrint.createTime'), align: 'center' }
            ];
        },
        fetchVoicePrints() {
            const { agentId } = this;
            if (!agentId) return;
            this.loading = true;
            Api.agent.getAgentVoicePrintList(agentId,
                ({ data }) => {
                    if (this.agentId !== agentId) return;
                    this.loading = false;
                    if (data.code === 0) {
                        this.allVoicePrints = data.data;
                        this.total = data.data.length;
                        this.currentPage = 1;
                        this.updatePagedData();
                    } else {
                        this.$message.error({
                            message: data.msg || this.$t('voicePrint.fetchFailed'),
                            showClose: true
                        });
                    }
                }
            );
        },
        updatePagedData() {
            const start = (this.currentPage - 1) * this.pageSize;
            this.voicePrintList = this.allVoicePrints.slice(start, start + this.pageSize);
        },
        handlePageSizeChange(val) {
            this.pageSize = val;
            this.currentPage = 1;
            this.updatePagedData();
        },
        goToPage(page) {
            if (page !== this.currentPage) {
                this.currentPage = page;
                this.updatePagedData();
            }
        },
        showAddDialog() {
            if (!this.agentId) return;
            this.dialogTitle = this.$t('voicePrint.addSpeaker');
            this.keepExistingTemplate = false;
            this.paramForm = {
                id: null,
                audioId: '',
                sourceName: '',
                introduce: ''
            };
            this.dialogVisible = true;
        },
        editVoicePrint(row) {
            this.dialogTitle = this.$t('voicePrint.editSpeaker');
            this.keepExistingTemplate = Boolean(row.id && !row.audioId);
            this.paramForm = { ...row };
            this.dialogVisible = true;
        },
        handleSubmit({ form, done }) {
            if (form.id) {
                const { id, sourceName, introduce } = form;
                const changes = this.keepExistingTemplate ? { id, sourceName, introduce } : form;
                Api.agent.updateAgentVoicePrint(changes, ({ data }) => {
                    if (data.code === 0) {
                        this.$message.success({
                            message: this.$t('voicePrint.updateSuccess'),
                            showClose: true
                        });
                        this.dialogVisible = false;
                        this.fetchVoicePrints();
                    }
                    done && done();
                });
            } else {
                Api.agent.addAgentVoicePrint({
                    agentId: this.agentId,
                    audioId: form.audioId,
                    sourceName: form.sourceName,
                    introduce: form.introduce
                }, ({ data }) => {
                    if (data.code === 0) {
                        this.$message.success({
                            message: this.$t('voicePrint.addSuccess'),
                            showClose: true
                        });
                        this.dialogVisible = false;
                        this.fetchVoicePrints();
                    }
                    done && done();
                });
            }
        },
        deleteVoicePrint(id) {
            this.$confirm(this.$t('voicePrint.confirmDelete'), this.$t('voicePrint.warning'), {
                confirmButtonText: this.$t('voicePrint.confirm'),
                cancelButtonText: this.$t('voicePrint.cancel'),
                type: 'warning',
                distinguishCancelAndClose: true
            }).then(() => {
                Api.agent.deleteAgentVoicePrint(id, ({ data }) => {
                    if (data.code === 0) {
                        this.$message.success({
                            message: this.$t('voicePrint.deleteSuccess'),
                            showClose: true
                        });
                        this.fetchVoicePrints();
                    } else {
                        this.$message.error({
                            message: data.msg || this.$t('voicePrint.deleteFailed'),
                            showClose: true
                        });
                    }
                });
            }).catch(action => {
                if (action === 'cancel') {
                    this.$message({
                        type: 'info',
                        message: this.$t('voicePrint.cancelDelete'),
                        duration: 1000
                    });
                } else {
                    this.$message({
                        type: 'info',
                        message: this.$t('voicePrint.closeOperation'),
                        duration: 1000
                    });
                }
            });
        }
    }
};
</script>

<style lang="scss" scoped>
.welcome {
    min-width: 900px;
    min-height: 506px;
    height: 100vh;
    display: flex;
    position: relative;
    flex-direction: column;
    background-size: cover;
    background: #eff4ff;
    -webkit-background-size: cover;
    -o-background-size: cover;
    overflow: hidden;
}

.main-wrapper {
    height: calc(100vh - 63px - 35px);
    padding: 20px 22px 0;
    position: relative;
    display: flex;
    flex-direction: column;
    box-sizing: border-box;
}

.operation-header {
    height: 56px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 0 0 16px 0;
    box-sizing: border-box;
}

.page-title {
    font-weight: 500;
    font-size: 24px;
    margin: 0;
}

.owner-enrollment {
    display: flex;
    align-items: center;
    gap: 12px;
    margin-bottom: 16px;
    padding: 10px 14px;
    border: 1px solid #e8eef9;
    border-radius: 8px;
    background: #f6f9ff;
    color: #263652;
    font-size: 14px;
    font-weight: 500;
}

.content-panel {
    display: flex;
    overflow: hidden;
    height: 100%;
    border-radius: 15px;
    background: transparent;
    border: 1px solid #fff;
}

.content-area {
    flex: 1;
    height: 100%;
    min-width: 600px;
    overflow: auto;
    background-color: white;
    display: flex;
    flex-direction: column;
}

.voice-print-card {
    background: white;
    flex: 1;
    display: flex;
    flex-direction: column;
    border: none;
    box-shadow: none;
    overflow: hidden;

    ::v-deep .el-card__body {
        padding: 14px 20px;
        display: flex;
        flex-direction: column;
        flex: 1;
        overflow: hidden;
    }
}

.ctrl_btn {
    display: flex;
}

:deep(.el-table .el-button--text) {
    color: #7079aa;
}

:deep(.el-table .el-button--text:hover) {
    color: #5a64b5;
}
</style>
