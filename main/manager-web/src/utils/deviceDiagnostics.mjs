export const presenceLabels = { CONNECTING: '语音初始化中', READY: '语音已连接', DISCONNECTED: '语音未连接', STALE: '连接待确认', UNKNOWN: '暂无连接记录', UNAVAILABLE: '暂无法确认' };
export const reasonLabels = { CLIENT_CLOSED: '设备结束连接', NORMAL_CLOSE: '正常结束', USER_ENDED_DIALOGUE: '用户结束对话',
  IDLE_TIMEOUT: '空闲待机', HEARTBEAT_TIMEOUT: '连接心跳超时', INIT_FAILED: '服务初始化失败',
  CONNECTION_LOST: '连接异常中断', SERVER_SHUTDOWN: '服务重启或关闭', INTERNAL_ERROR: '语音服务异常' };
export const faultLabels = { ASR_FAILED: '语音识别失败', ASR_EMPTY: '未识别到有效文字', LLM_FAILED: '模型回复失败', TTS_FAILED: '语音合成失败', NO_AUDIO: '未生成可下发的语音', POLICY_UNAVAILABLE: '陪伴设置校验不可用', REPLY_RECORD_FAILED: '回复记录未确认', INIT_FAILED: '服务初始化失败', HEARTBEAT_TIMEOUT: '连接心跳超时', CONNECTION_LOST: '连接异常中断', INTERNAL_ERROR: '语音服务异常', DIAGNOSTICS_RECOVERED: '诊断上报已恢复' };
export const outcomeLabels = { SENT: '已下发', COMPLETED: '已完成', INTERRUPTED: '被打断', ERROR: '失败',
  DISCONNECTED: '连接结束', NO_AUDIO: '无音频', INPUT_REVIEW_TIMEOUT: '输入审核超时',
  OUTPUT_REVIEW_TIMEOUT: '输出审核超时', FIRST_ANSWER_TIMEOUT: '首答准备超时' };
export function duration(value) { return value == null || !Number.isFinite(Number(value)) ? '—' : `${(Number(value)/1000).toFixed(2)} 秒`; }
export function diagnosticTime(value) { return value ? new Date(Number(value)).toLocaleString('zh-CN', {hour12:false}) : '—'; }
export function presenceType(value) { return value === 'READY' ? 'success' : ['CONNECTING','STALE','UNAVAILABLE'].includes(value) ? 'warning' : 'info'; }
reasonLabels.TURN_TIMEOUT = faultLabels.TURN_TIMEOUT = '本轮处理超时，连接已释放';
faultLabels.DEVICE_COMMAND_FAILED = '设备指令未确认完成';
