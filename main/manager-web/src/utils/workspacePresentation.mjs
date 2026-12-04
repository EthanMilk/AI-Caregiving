export function needsChildSelection(children = [], childId = '', agentId = '') {
  if (!children.length) return false;
  if (children.length !== 1) return true;
  const child = children[0];
  return child.id !== childId || !child.agentId || child.agentId !== agentId;
}

const actions = {
  FAMILY_CREATED:'建立资料空间', INVITE_CREATED:'生成成员邀请', INVITE_ACCEPTED:'接受成员邀请', MEMBER_REMOVED:'移除成员',
  CHILD_CREATED:'添加孩子资料', AGENT_BOUND:'绑定专属宠物', CONSENT_GRANTED:'确认或调整授权', CONSENT_WITHDRAWN:'暂停授权',
  AGE_STAGE_UPDATED:'更新年龄段备注', CHAT_VIEWED:'查看聊天原文', EVIDENCE_VIEWED:'查看对话依据', EVIDENCE_CORRECTED:'修订对话依据',
  PLAN_DRAFTED:'保存陪伴计划草稿', PLAN_PUBLISHED:'发布陪伴计划', PLAN_PAUSED:'暂停陪伴计划', FEEDBACK_ADDED:'记录亲子反馈',
  REPORT_REQUESTED:'申请生成报告', PROFILE_DELETED:'删除孩子资料', DATA_ERASED:'清除观察数据', CHILD_PAUSED:'孩子暂停记录',
  SESSION_RESUMED:'恢复对话会话', WAKE_START:'唤醒后开始对话', CHILD_ASSENT:'确认开始陪伴'
};
export function operationLabel(action) { return actions[action] || '其他操作'; }
export function memberRoleLabel(role) { return {OWNER:'资料管理者',GUARDIAN:'监护成员',VIEWER:'只读成员'}[role] || '未知权限'; }
