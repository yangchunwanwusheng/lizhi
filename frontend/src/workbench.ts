import type { InjectionKey, ShallowRef } from 'vue';

export type WorkbenchMode = 'code' | 'vibe';

export interface WorkbenchTask {
  id: string;
  title: string;
  input_description?: string;
  output_description?: string;
  prompt: string;
  starter: string;
  function: string;
  expected_minutes: number;
  offline_demo_available: boolean;
  examples: { name: string; input: unknown[]; expected: unknown }[];
  practice_examples?: { name: string; input: unknown[]; expected: unknown }[];
}

export interface WorkbenchLineage {
  parent_attempt_id?: string;
  source_turn_id?: string;
  source_report_id?: string;
  source_feedback_id?: string;
}

export interface WorkbenchLaunch extends WorkbenchLineage {
  mission_id: string;
  challenge_id: string;
  task_id: string;
  entry_source: 'home' | 'report';
  mode: WorkbenchMode;
  mode_locked?: boolean;
}

export interface WorkbenchContext extends Omit<WorkbenchLaunch, 'entry_source'> {
  entry_source: 'home' | 'interview' | 'report';
  mode_locked: boolean;
  interview_session_id?: string;
  stage_id?: string;
  challenge_brief?: string;
  return_to: { tab: 'workbench' | 'counterfactual' | 'report'; anchor?: string };
}

export interface PracticeEntry {
  mission_id: string;
  challenge_id: string;
  task_id: string;
  mode: WorkbenchMode;
  updated: string;
  title: string;
  passed: boolean | null;
  assisted: boolean;
  status: 'open' | 'submitted' | 'skipped';
}

export interface VibeQuota {
  limit: number;
  used: number;
  remaining: number;
}

interface JudgeScope {
  task_version?: string;
  case_scope_id?: string;
}

interface JudgeRun extends JudgeScope {
  run_id?: string;
  source_sha256?: string;
}

export interface WorkbenchChallenge extends WorkbenchContext, JudgeScope {
  vibe_quota?: VibeQuota;
  available_seconds?: number;
  opened_at?: string;
  server_time?: string;
  created_at: string;
  task: WorkbenchTask;
  result: WorkbenchHandback | null;
}

export interface WorkbenchCase {
  name?: string;
  input: unknown[];
  expected?: unknown;
}

export interface WorkbenchRun extends JudgeRun {
  verdict?: 'AC' | 'WA' | 'CE' | 'RE' | 'TLE' | 'OLE' | 'OK';
  passed_count?: number;
  total_count?: number;
  custom?: boolean;
  custom_results?: (WorkbenchCase & {
    actual: unknown;
    has_expected: boolean;
    actual_truncated?: boolean;
    passed: boolean | null;
  })[];
  passed: boolean;
  execution: string;
  feedback: string;
  tests: { name: string; passed: boolean; not_run?: boolean; actual_preview?: string; expected_preview?: string }[];
  hidden_summary: { total: number; passed: number };
}

export interface WorkbenchHandback extends WorkbenchContext, JudgeRun {
  vibe_trace?: { proposal_id: string }[];
  provided_advice?: number;
  provided_proposals?: number;
  applied_proposals?: number;
  record_id: string;
  request_id: string;
  status: 'submitted' | 'skipped';
  created_at: string;
  ai_assisted: boolean;
  reason?: string | null;
  source?: string;
  starter_diff?: string;
  human_post_edit_diff?: string;
  run_result?: WorkbenchRun;
  feedback?: string;
  title?: string;
  passed?: boolean;
}

export type WorkbenchOperation = Pick<WorkbenchContext, 'mission_id' | 'challenge_id' | 'mode'>;
export type WorkbenchFinish = WorkbenchOperation & {
  request_id: string;
  source?: string;
  accepted_proposal_ids?: string[];
};
export type WorkbenchExchange = { instruction: string; summary: string };

export type ProposalIntent = 'code' | 'advice';

export interface ProposalRequest extends WorkbenchOperation {
  request_id: string;
  source: string;
  instruction: string;
  intent?: ProposalIntent;
  allow_offline_demo: boolean;
  history: WorkbenchExchange[];
  last_run_result?: { feedback: string; failed_public_tests: string[] };
}

export interface WorkbenchProposal {
  vibe_quota?: VibeQuota;
  status: string;
  provider_status: 'llm_live' | 'offline_demo' | 'unconfigured';
  message?: string;
  ast_valid?: boolean;
  proposal_id?: string;
  advice_id?: string;
  source?: string;
  base_source?: string;
  unified_diff?: string;
  summary?: string;
}

export interface InterviewUtterance {
  id: string;
  text: string;
  timestamp: string;
}

export interface InterviewCallBridge {
  active: boolean;
  status: 'idle' | 'connecting' | 'connected' | 'reconnecting' | 'ended';
  muted: boolean;
  latestInterviewerUtterance: InterviewUtterance | null;
  candidateDraft?: string;
  recentUtterances: (InterviewUtterance & { speaker: 'interviewer' | 'candidate' })[];
  prepareVoice?: () => void;
  toggleMute: () => void;
}

export interface InterviewWorkbench {
  setCallBridge: (sessionId: string, call: InterviewCallBridge | null) => void;
  refreshChallenges: () => Promise<void>;
  lastHandback: Readonly<ShallowRef<WorkbenchHandback | null>>;
}

export const interviewWorkbenchKey: InjectionKey<InterviewWorkbench> = Symbol('interview-workbench');
export function workbenchProposalDraftKey(missionId: string, challengeId: string) {
  return `pp_wb_proposal:${missionId}:${challengeId}`;
}

export const repPracticeTask = 'wb-ticket-retry-timeout-retest';

export function workbenchResultLabel(result: WorkbenchHandback) {
  if (result.status === 'skipped') return '已跳过';
  if (result.passed) return '测试通过';
  return '测试未通过';
}

export const taskDescriptions: Record<string, [string, string]> = {
  'wb-ticket-retry-idempotency': [
    '按 [requests, gateway_outcomes] 传入两个参数。\nrequests 按到达顺序列出 [幂等键, 内容]。\ngateway_outcomes 把每个键映射到依次调用的结果序列。',
    '返回 [statuses, gateway_calls]。\nstatuses 与请求一一对应，取值为 created、reused、conflict 或 failed。\ngateway_calls 按顺序记录每次实际消费网关结果的键。',
  ],
  'wb-ticket-retry-timeout-retest': [
    'pending_calls 按顺序列出 [幂等键, 内容, 已尝试次数]。\nledger_records 将已入账的键映射到内容。',
    '返回与请求顺序一致的状态列表，取值为 confirmed、conflict、retry、manual 或 deferred。',
  ],
  'python-boundary': [
    'xs 为整数列表，可以为空。测试输入为 [xs]。',
    '返回列表中的最大值。空列表返回 None，对应 JSON 的 null。',
  ],
  'agent-python-idempotent-deliveries': [
    'records 为按到达顺序排列的 [任务 ID, 请求 ID, 内容指纹] 列表。',
    '返回 [决策列表, 副作用列表]。决策按输入顺序排列，副作用只记录首次接受的三元组。',
  ],
  'lab-py-tool-guard-train': [
    'session_user 是当前用户 ID。\nallowed_tools 是允许的工具名列表。\ncalls 的每一项为 [调用 ID, 工具名, 目标用户 ID, 参数字典]。',
    '按顺序返回每次调用的 [调用 ID, allowed 或 denied, 授权用户 ID 或拒绝原因]。',
  ],
  'lab-py-rag-closure-train': [
    'owner_id 是当前用户 ID。\nchunks 的每一项为 [片段 ID, 所有者, 状态]。\nread_ids 和 draft_citations 分别是已读与拟引用的片段 ID 列表。',
    '返回 [authorized_chunk_ids, valid_citations]。前者保留授权片段原顺序，后者按首次引用顺序去重。',
  ],
  'lab-py-eval-audit-train': [
    'attempts 为作答记录列表，每项为 [任务 ID, 阶段, 执行状态, 是否通过, 是否有提示]。',
    '返回字典，分别以 clean_passed、clean_total、infra_failed、contaminated 记录四项计数。',
  ],
};

export function customInput(input: string, expected: string): WorkbenchCase {
  let args: unknown;
  try {
    args = JSON.parse(input);
  } catch {
    throw new Error('输入样例 JSON 格式有误');
  }
  if (!Array.isArray(args)) throw new Error('输入参数应为 JSON 数组');
  const sample: WorkbenchCase = { name: '自定义用例', input: args };
  if (expected.trim()) {
    try {
      sample.expected = JSON.parse(expected);
    } catch {
      throw new Error('期望输出 JSON 格式有误');
    }
  }
  return sample;
}
