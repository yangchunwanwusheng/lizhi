/** ProofPilot 2.0 Studio API Client (Full Closed-Loop Persistent Edition) */
import type { PlaybackTrace } from './voiceFloor'
import type {
  ProposalRequest,
  VibeQuota,
  PracticeEntry,
  WorkbenchCase,
  WorkbenchChallenge,
  WorkbenchFinish,
  WorkbenchHandback,
  WorkbenchLaunch,
  WorkbenchOperation,
  WorkbenchProposal,
  WorkbenchRun,
  WorkbenchTask,
} from './workbench'

export interface DemoPreset {
  id: string
  name: string
  repo_url: string
  commit: string
  default_resume: string
  file_count: number
}

export interface WorkflowTraceStep {
  node: string
  engine: string
  status: string
  duration_ms: number
  detail: string
}

export interface EvidenceSpan {
  path: string
  symbol: string
  kind: string
  commit: string
  line_start: number
  line_end: number
  excerpt: string
  signature?: string
  calls?: string[]
  call_neighbors?: string[]
  complexity?: number
  score?: number
  matched_terms?: string[]
  url?: string
}

export interface ExampleCheck {
  status: 'matches' | 'differs' | 'unknown'
  summary: string
  actual?: string
  expected?: string
  path?: string
  line?: number
}

export interface ClaimAudit {
  claim: string
  example_check?: ExampleCheck | null
  risk_type: 'source_candidate' | 'verified_implementation' | 'ghost_claim' | 'paper_armor' | 'vibe_blindspot' | 'insufficient_evidence'
  severity: 'low' | 'medium' | 'high'
  headline: string
  findings: string[]
  paper_armor_signals: string[]
  expanded_terms: string[]
  evidence: EvidenceSpan[]
}

export interface CounterfactualProbe {
  assessment_snapshot?:string
  lab_id?: string
  lab_prompt?: string
  input_facts?: string[]
  probe_id: string
  mutation_type: string
  mutation_label: string
  path: string
  symbol: string
  line_start: number
  line_end: number
  before_code: string
  after_code: string
  unified_diff: string
  question: string
  deterministic_oracle: string
  expected_reasoning_points: string[]
  skill_domain: string
  ast_verified?: boolean
  mutation_killed_tests?: boolean | null
}

export interface GraphNode {
  id: string
  label: string
  type: 'claim' | 'file' | 'symbol' | 'probe'
  status: string
  meta: Record<string, any>
}

export interface GraphEdge {
  source: string
  target: string
  relation: string
  label: string
}

export interface QuickScanResult {
  scan_id?: string
  read_scope?: { scope: string; scanned_files: number; candidate_files: number; truncated?: boolean; unread_files?: { path: string; reason: string }[] }
  evidence_origin?: 'repository' | 'file' | 'example' | 'none' | 'legacy'
  source_file_sha256?: string
  repository: string
  repo_url: string
  commit: string
  retrieval_mode: string
  risk_summary: {
    ghost_claim: number
    paper_armor: number
    vibe_blindspot: number
    source_candidate: number
    insufficient_evidence: number
    verified_implementation: number
  }
  audits: ClaimAudit[]
  counterfactual_probes: CounterfactualProbe[]
  evidence_graph: { nodes: GraphNode[]; edges: GraphEdge[] }
  workflow_trace?: WorkflowTraceStep[]
  recommended_labs: { id: string; title: string; skill: string; difficulty: string }[]
}

export interface NewInputCheck {
  run_id?: string
  original_snapshot?: string
  call: string
  predicted: string
  actual?: string
  matched?: boolean
  execution: string
  check_snapshot: string
  separated?: number
  survivors?: number
  contrast?: string
  confirmed_rule?: string
  source_turn?: string
}

export interface RuleOffer {
  mode?: 'explicit'
  call?: string
  original_snapshot?: string
  quote: string
  expression: string
  input: number | string
  confirmation: string
  selection?: {
    eligible_inputs: number
    behaviors: number
    max_remaining: number
    separated_pairs: number
    nearest_remaining: number
  }
}

export interface CaseDecision {
  action: 'verify_boundary' | 'explain_revision' | 'clarify_value' | 'discuss_boundary'
  call: string
  predicted: string
  reason: string
  source_turn: string
  original_snapshot: string
}

export interface VerificationResult {
  new_input_check?: NewInputCheck
  verdict: string
  premise_status: string
  summary: string
  strengths: string[]
  gaps: string[]
  rejected_false_gaps: { gap: string; reason: string }[]
  quote_alignments: { claim: string; covered: boolean; matched_quote: string }[]
  evidence_ids: string[]
  uncertainty: string
  next_step: string
  followup_question?: string
  reference_points?: string[]
  verify_prompt?: { question: string; choices: { id: string; label: string }[] } | null
  evidence_decision?: {
    action: string; reason: string; condition?: string
    deliveries?: [number, string, string][]
    origin?: 'candidate' | 'interviewer'
  }
  observation_receipt?: {
    source: 'controlled_retry_model'
    selected_condition: string
    runs: { condition: string; description: string; stable_keys: string[]; stable_count: number; fresh_keys: string[]; fresh_count: number }[]
  }
  workflow_trace?: WorkflowTraceStep[]
  usage?: Record<string, any>
}

export type PracticeMode = 'code' | 'vibe'
export type InterviewMode = 'text' | 'voice' | 'video'
export type SessionOperation = 'start' | 'pause' | 'resume' | 'resize' | 'next' | 'finish'

export interface InterviewProfile {
  role: string
  company: string
  jd: string
  contribution: string
  goal: string
  experience: 'campus' | 'junior' | 'senior'
  difficulty: 'basic' | 'adaptive' | 'advanced'
  track: 'full' | 'technical' | 'defense' | 'hr' | 'rounds'
  interviewer: 'technical' | 'lead' | 'hr' | 'panel'
  style: 'formal' | 'coaching' | 'pressure'
  language: 'zh' | 'mixed' | 'en'
  use_history: boolean
}
export interface LiveFormat {
  kind: 'full'|'challenge'|'sprint'
  focus: 'balanced'|'project'|'design'|'communication'
  practice: 'auto'|'code'|'vibe'|'oral'
  round: 'technical'|'lead'|'hr'
}
export type InterviewContext =
  | {mode:'fresh'}
  | {mode:'branch'}
  | {mode:'practice'; goal_id:string; version:number}
  | {mode:'continuation'; source_session:string; turns:string[]}
export interface PlanRequest { evidence_mode?: 'direct' | 'bounded'; priority_preview?: string; context?:InterviewContext; review_from?:string; live?: LiveFormat; dossier_id?: string; profile: InterviewProfile; minutes: number; scan_id?: string }
export interface StageChoice { id: string; minutes: number; project_index?: number }
export interface ConfirmedPlan extends PlanRequest { stages: StageChoice[]; proposal_id?: string; revisit?: string[]; slip?: boolean; check?: boolean }
export interface PlanProbes {
  revisits: { gap_id: string; kind: 'code' | 'claim' | 'retell'; title: string; thought: string; stages: string[] }[]
  slip: { available: boolean; reason: string; stages: string[]; min_minutes: number }
  check?: { available: boolean; reason: string; most: number }
}
/** 面试里说的一句话，后台真跑之后的结论。一致的没有情形和结果。 */
export interface LiveCheck {
  id: string; kind: 'holds' | 'fails' | 'partial'; text: string; when: string[]; observed: string; scene: string; outcome: string
  duel_id: string; board_id: string; entry?: string; altered?: boolean; quote?: string; turn_id?: string
}
export interface ReportCheck extends LiveCheck { part_id?: string; told: boolean; verdict: '' | 'right' | 'wrong' | 'unclear'; said: string; answer_turn?: string; assisted?: boolean; basis_note?: string }
/** 面试间旁边那一小行用的。面试官说出来之前，这里没有结论。 */
export interface CheckProgress {
  items: { id: string; text: string; turn_id: string; entry?: string; state: 'running' | 'done' | 'quiet' | 'told' }[]
  listening: boolean; most: number
}
export interface InterviewStage {
  objective_ref?: { label: string; source: 'jd' | 'role' | 'priority'; quote: string; signal: string; start?: number }
  project_id?: string; project_name?: string
  weight?:number; min_minutes?:number; max_minutes?:number; entry_turn_id?:string
  probe?:Pick<CounterfactualProbe,'mutation_type'|'assessment_snapshot'|'lab_prompt'|'probe_id'|'question'|'symbol'|'skill_domain'|'path'|'line_start'|'unified_diff'|'before_code'|'after_code'>
  origin_turn_id?:string
  id: string; title: string; host: string; round?: string; reason: string; opening: string
  lead_in?: string
  lab_id?: string; lab_title?: string; task_summary?: string
}
export type Rehearsal = {branch?:boolean;turn_id:string;session_id:string;stage_id:string;question:string}
export interface InterviewMaterial {
  rehearsal?:Rehearsal
  scan_id?: string; origin: string; repository: string; commit: string; claim: string
  previous?: { session_id: string; turn_id: string; gap: string }
  // 本场冻结的档案项目。顺序即服务端项目目录的编号，换项目时按此下标选择。
  dossier?: { links?: string[]; projects: { id?: string; name: string; contribution: string; stack?: string; result?: string; quote?: string }[] }
}
/** 这一场要先试试的一条新问法。notice是整句，直接显示。 */
export interface TryoutNotice { id: string; line: string; notice?: string }
export interface PlanPreview {
  tryout?: TryoutNotice | null
  material: InterviewMaterial; options: InterviewStage[]; stages: StageChoice[]; ai_available: boolean
  proposal_id?: string; focus?: string; workflow_trace?: WorkflowTraceStep[]
  probes?: PlanProbes
}
export interface SessionPlan {
  evidence_mode?: 'direct' | 'bounded'
  context_selection?: InterviewContext
  live?: LiveFormat
  profile: InterviewProfile; material: InterviewMaterial; stages: (InterviewStage & StageChoice)[]
  session_id: string; proposal_id?: string
}
export interface StageRecord { execution_turn_id?:string; id: string; seconds: number; turns: number; status: 'completed' | 'skipped' }
export interface InterviewAgenda {
  plan: SessionPlan; index: number; spent_seconds: number; budget_seconds: number; advice: string; history: StageRecord[]
}
export type SourcePrediction={consent:true;prediction:'pass'|'fail';snapshot:string}
export type SourceObservation=Omit<SourcePrediction,'consent'>&{
  source_hash:string;matches_prediction:boolean|null;execution:string;feedback:string;passed_count:number|null;total_count:number
  tests:{name:string;passed:boolean;actual_preview?:string;expected_preview?:string}[]
}
export type BoundaryChoice = { action: 'verify' | 'discuss' | 'correct'; source_turn: string; prediction?: string; consent: boolean }
export interface StageAnswer {
  boundary_choice?: BoundaryChoice
  source_check?:SourcePrediction
  concise_questions?:boolean
  final_segment_chars?: number
  client_submission_id?: string
  session_id: string; expected_revision: number; answer: string; interaction_mode: InterviewMode; correction_of?: string
  // 把刚才被当成现场操作的那句话改回作答。
  reclaim_of?: string
  // 交卷后又接着说：接的是哪一答，正文是说完的整段。改动过前半句时另外标明。
  continues?: string
  revised?: true
  oral_only?: boolean
  board?: string; voice_playbacks?: PlaybackTrace[]; speech_uncertain_words?: string[]
}
// 面试间的显式控制事件：按钮走确定性路径，不含回答正文，不计有效答。
export type StageControlAction =
  | 'clarify_scope' | 'clarify_goal' | 'repeat' | 'rephrase'
  | 'correct_role' | 'switch_project' | 'use_repository' | 'wait' | 'change_topic' | 'dispute'
  | 'hint' | 'easier' | 'harder'
export interface StageControl {
  session_id: string; expected_revision: number; client_submission_id: string
  action: StageControlAction; interaction_mode: InterviewMode
  question_id?: string; ownership?: 'teammate' | 'excluded'; project_index?: number; responsibility?: string; repository_scan?: string
  voice_playbacks?: PlaybackTrace[]
}
export interface CodingAdvice { explanation: string; proposed_code: string; code_issue?: string; workflow_trace: WorkflowTraceStep[] }

export interface InterviewSession {
  agenda?: InterviewAgenda
  challenge?: { workbench?: boolean; id: string; lab_id: string; turn_id: string; mode?: PracticeMode; stage_id?: string; probe_index: number | null; scan_id: string | null; source?: string; goal?: string; project_lab?: MiniAgentLab } | null
  session_id: string
  revision: number
  status: 'running' | 'paused' | 'finished'
  duration_minutes: number
  elapsed_seconds: number
  as_of: string
  tempo?: { gear: Gear; why?: string } | null
  replans?: Replan[]
  /** 本场开始时定下的面法，结束前不变。 */
  approaches?: { id: string; line: string }[]
  tryout?: TryoutNotice | null
  outlook?: { index: number; total: number; minutes_left: number; next?: string | null } | null
  pacing: { kind: 'probe' | 'advance' | 'focus' | 'close'; label: string; probe_index: number | null }
}

export interface InterviewObservation {
  name: string
  passed: boolean
  actual_preview?: string
  expected_preview?: string
}
export interface InterviewReceipt {
  attempt_id: string
  session_id?: string
  question: string
  hinted: boolean
  mode?: PracticeMode
  assistance?: string[]
  verdict?: string; passed_count?: number; total_count?: number; hidden_summary?:{passed:number;total:number}
  practice_seconds?: number
  trial_count?: number
  source_excerpt?: string
  run_snapshot?: string
  contrast?: { input: number | string }
  suite_passed?: boolean | null
  observations?: InterviewObservation[]
  focus_test?: InterviewObservation
  focused_case?: { call: string; predicted: string }
}
export interface InterviewTurn extends VerificationResult {
  /** 给过提示之后才答的，记下提示到了第几级。 */
  assisted?: { level: number } | null
  asked_only?: boolean
  review_note?: string
  /** 面试官在这一轮说出来的当场核对。 */
  live_check?: LiveCheck
  premise_slip?: boolean
  boundary_of?: string
  boundary_status?: string
  boundary_call?: string
  boundary_prediction?: string
  answer_position?: number | null
  suggestion?: {lab_id:string; title:string; stage_id:string; original:string}
  decision?: StageDecision
  reply_source?: 'posting'|'company'|'hypothetical'|'unknown'
  followup_topic?: string
  client_submission_id?: string
  assessment_snapshot?: string
  allow_prediction_invitation?: boolean
  retry_topics?: Record<string,string>
  stage_id?: string
  session_revision?: number
  stage_title?: string
  host?: string
  board?: string
  correction_of?: string
  move_to?: string
  challenge_mode?: PracticeMode
  challenge_left?: boolean
  oral_only?: boolean
  next_action?: string
  // 现场按钮产生的控制轮次：没有候选人发言，界面显示 control_label。
  control?: boolean
  control_label?: string
  // 本人当时的原话。按钮产生的记录没有。
  control_text?: string
  question_id?: string
  next_question_id?: string
  /** 这一问是从哪道题换小、换说法得来的：最初那道题的题号和原文。 */
  origin?: { question_id: string; text: string }
  heard_chars?: number
  reason?: string
  engine?: string
  interaction_mode?: InterviewMode
  answer_seconds?: number
  rule_offer?: RuleOffer
  case_decision?: CaseDecision
  rule_response?: 'confirm' | 'correct' | 'unconfirmed'
  static_review?: { model_verdict: string; checked: number; failed: number }
  retracted?: boolean
  /** 本人在案卷里停用或撤回了这一答，复盘不评。撤回的再带withdrawn，正文是空的。 */
  muted?: boolean
  withdrawn?: boolean
  /** 本人在案卷里更正过这一答：answer是新说法，这里是当时的原话。 */
  first_said?: string
  retained_quote?: string
  previous_assessment_review?: { turn_id: string; prior_verdict: string; receipt_id: string; change: 'retract' | 'confirm' | 'unresolved'; reason: string }
  challenge_goal?: string
  challenge_declined?: boolean
  source_check?:SourceObservation
  challenge_receipt?: InterviewReceipt
  session_id?: string | null
  turn_id?: string
  scan_id?: string
  probe_index?: number
  probe_id: string
  question: string
  answer: string
}

export type GoalState = { stage: string; project_id?: string; target: string; label: string; state: string;
  attempts: number; turn_id?: string; source?: string; basis?: string; minutes?: number; level?: number; run_id?: string };
export interface QuestionBasis {
  /** 这一问的由来：哪份材料的哪句原话。追问没有。reason可能为空。 */
  because?: { title: string; quote: string; reason?: string }
  goals?: GoalState[]
  trace?: { mode?: string; stop_reason?: string; available?: string[]; read?: string[]; direct_ids?: string[]; not_read?: string[]; cited?: string[]; tool_calls?: number; excluded_project_turns?: number }
  question_id: string
  project: { id: string; name: string; ownership: string; contribution: string; version?: string; repository?: string; scan_id?: string } | null
  goal: string
  reason: string
  scope: string
  sources: { kind: string; label: string; text: string }[]
  remaining: string[]
  discussed: string[]
  policy: string
}
/** 节奏档位，和换档的依据。 */
export type Gear = 'slow' | 'steady' | 'deep'
export type CaseRef = { id: string; kind: string; title: string }
/** 环节交界处重排时间的一次记录。at是开场后的秒数。 */
export interface Replan {
  at?: number; stage_id?: string; why: string
  changes: { id: string; title: string; from: number; to: number }[]
}
export interface StageDecision {
  /** 面试官给的提示：第几级，是不是本人开口要的。 */
  help?: {
    level: number; asked?: boolean; let_go?: boolean
    /** 这个环节到点了，多留一轮把话说完。 */
    last?: boolean
    /** 来不及再带他想，先把关键的一步告诉他，再换环节。 */
    told?: boolean
  }
  /** 这句话里先回应他的那部分，后面才是问句。 */
  reply?: string
  /** 面试官在解释，不是提问。 */
  explain?: { kind: 'term' | 'check' | 'method' | 'which' | 'usual' | 'past' | 'other' | 'employer'; source?: 'general' | 'material' | 'run' | 'none' }
  /** 换了话题时是pivot。 */
  probe?: string
  tempo?: { gear: Gear; why?: string; changed?: boolean }
  /** 他要求慢一点、简单一点或难一点。 */
  pace?: string
  /** 这一问有没有照正在试的新问法问。 */
  tryout?: { used?: boolean }
  /** 这一问参考了哪些条目。 */
  case_refs?: CaseRef[]
  supplement_of?: string
  /** 答到一半停下来想时，停下之前说的那部分。 */
  unfinished?: string
  interaction?: string
  context_summary?: { mode?: string; available?: string[]; read?: string[]; direct_ids?: string[]; not_read?: string[]; cited?: string[]; tool_calls?: number }
  target_label?: string; policy_version?: string; remaining_targets?: string[];
  asked_target?: string; next_target?: string; difficulty?: number; covered_targets?: string[]; reason?: string; project_id?: string; project_switch?: { project_id: string; ownership?: string; responsibility?: string }
  intent: string
  need: string
  gate: string
  link?: 'continues'|'addressed'
  reference?: string
  previous_gap?: string
  comparison?: { turn_id: string; stage_title: string; quote: string }
  coverage?: { trigger: string; effect: string; check: string }
}

export interface FailedInterviewAnswer {
  question: string
  parentTurnId?: string
  sessionId?: string
  scanId?: string
  probeIndex?: number
  probeId: string
  answer: string
  message: string
}

export interface MiniAgentLab {
  id: string
  title: string
  skill: string
  skill_id: string
  family_id: string
  split: 'train' | 'retest'
  difficulty: string
  expected_minutes: number
  independent_retest: boolean
  prompt: string
  starter: string
  hint: string
  test_count: number
}

export interface SkillTrack {
  skill_id: string
  label: string
  coaching_score: number
  cert_mean: number
  cert_ci: [number, number]
  sprt_llr: number
  sprt_bounds: [number, number]
  clean_correct: number
  clean_incorrect: number
  contaminated_count: number
  status: 'certified' | 'needs_remediation' | 'in_progress' | 'unobserved'
  dag_leverage: number
  prereq_ready: boolean
}

export interface LabRunResult {
  passed: boolean
  execution: string
  feedback: string
  output?: string
  tests: { name: string; passed: boolean; actual_preview?: string; expected_preview?: string }[]
  skill_track_update?: SkillTrack | null
}

export interface ReferenceCard {
  origin?: 'local_example'
  digest_type?: 'sha256'
  reference_url?: string
  line_start?: number
  line_end?: number
  id: string
  project: string
  commit: string
  license: string
  skill_id: string
  title: string
  design_question: string
  path: string
  excerpt: string
  tradeoffs: string[]
  comparison_prompts: string[]
}

export interface BoraCockpitData {
  policy_version: string
  selected: {
    action_type: string
    title: string
    reason: string
    minutes: number
    score: number
    voi: number
    task_id: string | null
    metadata?: { card_id?: string }
  } | null
  alternatives: Record<string, any>[]
  stop_code: string | null
  stop_reason: string | null
  skill_tracks: Record<string, SkillTrack>
  budget_day: string
  budget_remaining: { minutes: number; tokens: number | null; executions: number }
  decision_trace: Record<string, any>[]
}

export interface MemoryItem {
  id: string
  mission_id: string
  category: string
  content: string
  source_ref: string
  status: string
  created_at: string
  backend: string
}

export interface StudioState {
  mission: { id: string; title: string; role: string; jd: string; daily_minutes: number }
  scan_result: QuickScanResult | null
  counterfactual_turns: InterviewTurn[]
  interview_session: InterviewSession | null
  reference_evals: Record<string, any>[]
  lab_attempts: Record<string, any>[]
  passed_lab_ids: string[]
  passed_probes: string[]
  bora: BoraCockpitData
  memories: MemoryItem[]
  latest_trace: WorkflowTraceStep[]
}

export interface ReviewAttempt extends LabRunResult {
  provided_advice?: number
  run_id?: string; case_scope_id?: string; task_version?: string; counts_for_growth?: boolean
  provided_proposals?: number
  applied_proposals?: number
  human_post_edit_diff?:string
  vibe_trace?:{proposal_id:string; provider_status:string; summary:string;unified_diff:string}[]
  total_count?:number; passed_count?:number; hidden_summary?:{total:number;passed:number}
  id: string
  title?: string
  task_id?: string
  status?: string
  review_phase: 'practice' | 'guided' | 'independent' | 'retest_practice'
  submitted_source?: string
}

export interface ReviewTurn {
  turn_id: string
  source_diff: string | null
  sources?: { claim?: string; path: string; excerpt: string; line_start?: number; line_end?: number; url?: string }[]
  practice_prompt: string
  answers: { id: string; answer: string; question: string; interaction_mode?:InterviewMode }[]
  attempts: ReviewAttempt[]
  elective_retests?: { id: string; title: string }[]
  lab_choices: { id: string; title: string; independent: boolean }[]
}

/** 复盘眼里的这一轮：回答的是哪道原题，作答之前提示到第几级。asked是这一次实际的问法，和原题一样时没有。 */
export interface AskedQuestion { question_id: string; question: string; hint: number; asked?: string }
export type ReviewOriginalTurn = Partial<InterviewTurn> & {
  root?: AskedQuestion
  turn_id: string
  session_id?: string
  question: string
  answer: string
}

export interface CoachingInsight {
  kind: 'advance' | 'distinguish' | 'amend' | 'clarify' | 'boundary' | 'retain' | 'correct'
  focus_quote: string
  support_turn: string | null
  support_quote: string | null
  effect: string | null
  source_receipt_bound?: boolean
}
export interface CoachingNotes {
  insight?: CoachingInsight | null
  schema_version?: string
  prompt_version?:string
  session_id:string; retry_id?:string; reviewed_turns:string[]; strength_turn:string|null; priority_turn:string
  strength_quote?:string; strength_offset?:number
  strength:string|null; priority:string; next_step:string; example:string|null
  related_turns?:string[]
  coverage?: {complete:boolean;total:number;read:number;omitted_turns:string[];partial_turns:string[]}
}
// 逐轮讲评：位置已由服务端换成本人原话，回读时只保留仍在原位的条目。
/** 讲评的一条对应一道题。旧讲评没有这几项，一条只说一次回答。 */
export interface FeedbackScope {
  question?: string; question_id?: string; turn_ids?: string[]
  answers?: { turn_id: string; position?: number; hint: number }[]
  assisted?: { level: number }
}
export interface FeedbackTurn extends FeedbackScope {
  /** 当场跑出来和他说的不一样，说明已经写在note里。 */
  ran_against?: boolean
  /** 复核后撤下过一条缺口。 */
  withdrawn?: boolean
  /** 够不上要补的一处，还可以多说的那句。 */
  more?: string
  turn_id: string; quote: string; offset: number
  grade: 'clear' | 'partial' | 'missing' | 'unsure' | 'void'
  skill: string; note: string; label?: string; stage?: string; amended_by?: string
}
export interface FeedbackPoint extends FeedbackScope {
  checked?: boolean
  turn_id: string; quote: string; offset: number; excerpt: string
  kind: 'keep' | 'gap'; note: string; practice: string; label?: string; stage?: string
  know: string; say: string; variant: string
  drill?: { id: string; title: string } | null
}
export interface Conclusion {
  level: 'ready' | 'close' | 'risk' | 'short' | 'none'; headline: string; basis: string
  counts: Record<'clear' | 'partial' | 'missing' | 'unsure' | 'void', number>
}
export interface SessionFeedback {
  session_id: string; version: string
  // 旧版讲评没有结论，也没有后来才加的几项。
  turns: FeedbackTurn[]; points: FeedbackPoint[]; conclusion: Conclusion | null; outdated?: boolean
  // check：缺口没复核成，讲评还在。
  failures: { turns: string[]; reason: string; status?: number; check?: boolean }[]
  /** 面试官当场没敢说准、说好复盘再对的几句。verdict为空是还没对成。 */
  owed?: { turn_id: string; said: string; verdict: 'right' | 'wrong' | 'unclear' | ''; text: string }[]
  usage?: { calls?: number; input_tokens?: number; output_tokens?: number }
}
export type DemoResult = {
  example: 'shipping' | 'stock'; version: string; run_version?: string | null; hypothesis: string;
  value: number | null; candidates: number[]; boundary: number; samples: [number, boolean][];
  predicted: boolean | null; observed: boolean | null; executed: boolean; receipt_id?: string | null;
  review: 'retract' | 'confirm' | 'unresolved' | 'unavailable'; reason: string;
  implementation: 'original' | 'alternative'; condition: 'matched' | 'different_version' | 'missing_receipt';
  recorded_at?: string;
}
export interface ReadingCard {
  topic?: string
  turn_id?: string; position?: number; stage: string; title: string; question: string; quote?: string
  project?: string; duty?: string; corrected?: boolean; example?: boolean
  amendment?: { turn_id: string; quote: string } | null
  note?: string; tip?: string; basis: string; reason: string; short: string; detail: string
  variant: string; solution: string; next_step?: string
}
export type DutyRevision = { scope?: string; ownership?: 'confirmed' | 'teammate' | 'excluded'; project_id: string; name: string; duty: string; source_id?: string; position: number };
export interface ReviewEvidence {
  mode?: string
  history: { turn_id: string; position: number }[]
  code: { path: string; line?: number; excerpt: string; version: string }[]
  objective?: { label: string; quote: string; source: string; start?: number }
  project?: { name: string; position: number; ownership: string; duty: string; corrected: boolean }
  receipt?: { run_id: string; task_version: string; case_scope_id: string; passed_count: number; total_count: number; help_kind: string }
}
export interface SessionReading {
  next_practice?: { kind: 'inspect' | 'independent' | 'stop'; turn_id?: string; task_id?: string; reason: string }
  boundary_checks?: { source_turn: string; quote: string; expression: string; position: number; call: string;
    status: string; label: string; result: string; question: string; receipt?: NewInputCheck }[]
  control_history?: { turn_id: string; label: string; original?: string; reply?: string }[]
  evidence?: Record<string, ReviewEvidence>
  claims?: { position: number; name: string; duty: string; conservative: string; corrected: boolean; gaps: string[] }[]
  goals?: GoalState[]
  corrections?: DutyRevision[]
  role: string; priority: string; cards: ReadingCard[]; markdown: string
  sessions_answered: number; controls: number; questions: number; events: number
  feedback_count: number; unfinished: boolean
}
export interface SessionProbes {
  revisits: { gap: import('./product/mind').Gap; question: string; turn_id: string; said: string; verdict: 'right' | 'wrong' | 'unclear' }[]
  slip?: { asked: boolean; caught?: boolean; turn_id?: string; claim?: string; fact?: string; conditions?: string[]; observed?: string; board_id?: string; said?: string }
  checks?: ReportCheck[]
}
/** 删掉一场之前，会一起删掉的东西各有多少。 */
export interface SessionRemoval {
  blocked: string; unfinished: boolean
  answers: number; submissions: number; retries: number; saved: number; retells: number; gaps: number
  corrections: string[]; others: number; followed: number
}
export interface StudioReport {
  probes?: Record<string, SessionProbes>
  session_readings?: Record<string, SessionReading>
  session_notes?:CoachingNotes[]
  historical_session_notes?:CoachingNotes[]
  retry_notes?:CoachingNotes[]
  session_feedback?:SessionFeedback[]
  session_markdown?:Record<string,string>
  session_titles?:Record<string,string>
  transfer_forecasts: Array<{
    session_id: string; event_id: string; title: string; lab_id: string; n: number
    digest: string; policy: string; outcome_id?: string
    status: 'pending' | 'observed' | 'expired' | 'exposed' | 'changed' | 'incomplete' | 'unlinked' | 'intervened' | 'invalid'
    passed?: boolean; probability?: number; brier?: number
    evidence?: { turn_id: string; receipt_id: string; scope: string; matched: boolean }[]
  }>
  interview_timelines: { observations?: DemoResult[]; session_id: string; status?:string; plan?: SessionPlan; stage_history?: StageRecord[]; started_at?: string; finished_at?: string; events: {
    event_id: string; stage: string; title: string; recorded_at: string; stage_id?: string; stage_title?: string; host?: string
    summary?: string; gaps?: string[]; correction_of?: string; corrected_by?: string; board?: string; mode?: PracticeMode; assistance?: string[]; oral_only?: boolean; decision?:StageDecision
    question?: string; answer?: string; reason?: string; lab_id?: string; lab_title?: string
    previous_change?: string; result_summary?: string; hinted?: boolean
    retracted?: boolean; verdict?: string; withdrawn_summary?: string
    rule_offer?: RuleOffer; rule_response?: 'confirm' | 'correct' | 'unconfirmed'
    case_decision?: CaseDecision
    evidence_decision?: { action: string; condition?: string; reason: string; test?: string; steps?: number }
    focus_test?: { name: string; passed: boolean }
    static_review?: { model_verdict: string; checked: number; failed: number }
    static_summary?: string
    new_input_check?: NewInputCheck
    origin?: 'interviewer' | 'candidate'; goal?: string; source_sha256?: string; source_excerpt?: string
    execution?: string; trial_count?: number; receipt_id?: string; practice_seconds?:number
    voice_playbacks?: PlaybackTrace[]
    next_question?: string
  }[] }[]
  mission: { id: string; title: string; role: string }
  source_review: {
    origin: NonNullable<QuickScanResult['evidence_origin']>
    source_file_sha256?: string
    filename?: string
    commit: string
    practice_choices?: { id: string; title: string }[]
    claims: {
      claim: string
      example_check?: ExampleCheck | null
      evidence: { path: string; excerpt: string; line_start?: number; line_end?: number; url?: string }[]
      /** 本人停用或撤回了几段，不再列出。 */
      held_back?: number
    }[]
  } | null
  summary: {
    certified_skills: string[]
    counterfactual_rounds: number
    false_gaps_intercepted: number
    sandbox_attempts: number
    sandbox_passed: number
    reference_comparisons: number
  }
  resume_rewrites: { original: string; issue: string; suggestion: string }[]
  bora: BoraCockpitData
  turns: (ReviewOriginalTurn & Record<string, any>)[]
  attempts: Record<string, any>[]
  interview_review: { turns: ReviewTurn[]; other_attempts: ReviewAttempt[] }
  reference_evals: Record<string, any>[]
  markdown: string
}

export interface StudioUser {
  is_guest?:boolean
  id: number
  username: string
  display_name: string
  is_admin: boolean
}

export type MaterialCategory = 'resume' | 'project' | 'jd' | 'company'

export interface PrepSegment {
  kind: 'paragraph' | 'page'
  number: number
  start: number
  end: number
}

/** 材料里可以单独选取的一行；kind 与 number 指它原来所在的段或页，纯标题行不是经历。 */
export interface PrepUnit extends PrepSegment {
  heading: boolean
}

export interface PrepMaterial {
  id: string
  category: MaterialCategory | 'other'
  name: string
  sha256: string
  size_bytes: number
  parser: { adapter: string; version: string; engine: string } | null
  warnings: string[]
  /** 文件里做成超链接的仓库地址，正文里看不到。 */
  links?: string[]
  text: string
  /** 项目材料登记的公开仓库地址；其他类别为 null。 */
  repo_url: string | null
  evidence: PrepEvidence[]
  evidence_state: 'code' | 'self_only'
}

/** 读取公开仓库得到的一处代码位置；候选位置，不代表代码出自用户之手。 */
export interface PrepEvidence {
  id: string
  source_id: string | null
  path: string
  commit: string | null
  line_start: number
  line_end: number
  url: string
  symbol: string
  kind: string
  excerpt: string
}

/** 一次“读取仓库”的进度或结局；status 为 pending/running 时页面轮询等待。 */
export interface PrepRepositoryRead {
  job_id: string
  url: string
  repository: string | null
  commit: string | null
  status: 'pending' | 'running' | 'success' | 'failed' | 'cancelled'
  message: string
  material_ids: string[]
  source_id: string | null
  evidence_count: number
  review_status: 'draft' | 'reviewed' | 'rejected' | 'legacy' | null
  supports_evidence: boolean
}


export interface PrepSkillMention {
  skill_id: string
  name: string
  quote: string
  start: number
  end: number
}

/** 招聘说明里的一条要求：按原文顺序列出，带出处和其中提到的岗位技能词。 */
export interface PrepRequirement {
  id: string
  material_id: string
  material_name: string
  quote: string
  start: number
  end: number
  segments: PrepSegment[]
  skills: PrepSkillMention[]
}

/** 系统的建议：要求和经历都提到了同一项岗位技能词，经用户确认后才算关联。 */

export interface PrepRole {
  role_id: string
  profile_revision: string
  title: string
  status: string
  content_ready: boolean
  summary: string
  skills: { skill_id: string; name: string }[]
}

/** 面试前准备的交接包：用户确认过的经历、出处与材料版本号，供面试官与复盘读取。 */
export interface PreparationPack {
  uploaded_id?: string | null
  schema_version: string
  mission: { id: string; title: string; status: string; mode: string; material_revision: number }
  role: PrepRole | null
  role_text: string
  mission_jd: string
  confirmed: { revision: number; current: boolean } | null
  materials: PrepMaterial[]
  requirements: PrepRequirement[]
  /** 超过条数上限而没有列出的要求数量，为 0 表示全部列出。 */
  omitted: { requirements: number }
  repository_reads: PrepRepositoryRead[]
  vocabulary: { source: 'role_package' | 'legacy' | 'unavailable'; role_id: string | null; profile_revision: string | null }
  open_items: { id: string; text: string; reason: string }[]
  limitations: string[]
}

export const tokenKey = 'pp_v2_token'
let authToken = localStorage.getItem(tokenKey) || ''

export function clearSession() {
  authToken = ''
  localStorage.removeItem(tokenKey)
}
const EXPIRED = 'pp_expired'
/** 不是本人退出的，是登录过期了。页面会重新打开，到那时说一声。 */
function expire() {
  clearSession()
  try { sessionStorage.setItem(EXPIRED, '1') } catch { /* 说不了就算了 */ }
}
/** 刚才是不是登录过期了。只答一次。 */
export function sessionExpired() {
  try {
    const expired = !!sessionStorage.getItem(EXPIRED)
    sessionStorage.removeItem(EXPIRED)
    return expired
  } catch { return false }
}

export class HttpError extends Error {
  constructor(
    readonly status: number, message: string, readonly preparationState?: 'missing' | 'failed',
    readonly vibeQuota?: VibeQuota, readonly code?: string,
  ) { super(message) }

  get workbenchClosed() {
    return this.status === 409 && (this.code === 'workbench_closed' ||
      (!this.code && /挑战已结束|任务已归档/.test(this.message)))
  }
}

const REQUEST_LIMIT = 180_000
/** 请求没有拿到答复时只说原因和下一步，手上的内容在哪由发起操作的页面补充。 */
function unreachable(slow: boolean, upload: boolean) {
  if (!navigator.onLine) return '网络断开了，连上后再试一次。'
  if (slow) return '等了很久还没有回应，过一会儿再试一次。'
  // 服务拒绝超大文件时会提前断开连接，浏览器分不清它和服务没启动。
  if (upload) return '文件没传上去。确认它不超过20MB、砺知服务还开着，再传一次。'
  return '连不上砺知服务，确认它已经启动后再试一次。'
}

export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = {
    ...(init.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }),
    ...(init.headers as Record<string, string> | undefined),
  }
  if (authToken) {
    headers['Authorization'] = `Bearer ${authToken}`
  }
  let resp: Response
  const limit = init.signal ? undefined : AbortSignal.timeout(REQUEST_LIMIT)
  try {
    resp = await fetch(path, { ...init, signal: init.signal ?? limit, headers })
  } catch {
    throw new HttpError(0, unreachable(!!limit?.aborted, init.body instanceof FormData))
  }
  if (!resp.ok) {
    if (resp.status === 401 && headers.Authorization && !path.startsWith('/api/auth/')
        && headers.Authorization === `Bearer ${localStorage.getItem(tokenKey)}`) {
      expire()
      window.location.reload()
    }
    const err = await resp.json().catch(() => ({ detail: resp.statusText }))
    const validation = Array.isArray(err?.detail) ? err.detail[0] : undefined
    if (validation && resp.status === 422) {
      const field = validation.loc?.at?.(-1)
      const name = ({answer:'回答',username:'用户名',password:'密码',url:'链接',role:'岗位'} as Record<string,string>)[field] || '输入内容'
      const max = validation.ctx?.max_length
      const min = validation.ctx?.min_length
      const message = max ? name+'最多允许'+max+'个字符。' : min ? name+'至少需要'+min+'个字符。'
        : validation.type === 'missing' ? '请填写'+name+'。' : name+'格式不正确，请核对后重试。'
      throw new HttpError(resp.status, message)
    }
    if (resp.status === 413) throw new HttpError(413, '文件超过20MB，压缩或拆开后再传。')
    const msg = typeof err.detail === 'string' && err.detail !== resp.statusText ? err.detail : err.message || err.detail?.message
      || (resp.status >= 502 ? '服务暂时没有回应。过一会儿再试一次。' : resp.statusText)
    const preparation = resp.headers.get('X-Preparation-State')
    throw new HttpError(resp.status, msg, preparation === 'missing' || preparation === 'failed' ? preparation : undefined,
      err.code === 'vibe_prompt_limit' ? err.vibe_quota : undefined, err.code)
  }
  if (resp.status === 204) return undefined as unknown as T
  if (init.headers && (headers.Accept === 'audio/wav'||headers.Accept==='audio/mpeg')) return await resp.arrayBuffer() as T
  return resp.json()
}

type SignInMethod = 'login' | 'register' | 'demo' | 'claim'

export async function signIn(method: SignInMethod, credentials?: { username: string; password: string }) {
  const res = await request<{ access_token: string; user: StudioUser }>(`/api/auth/${method}`, {
    method: 'POST',
    body: credentials && JSON.stringify(credentials),
  })
  localStorage.setItem(tokenKey, res.access_token)
  authToken = res.access_token
  return res.user
}

export async function restoreUser() {
  if (!authToken) return null
  const savedToken = authToken
  try {
    return await request<StudioUser>('/api/auth/me')
  } catch (error) {
    if (!(error instanceof HttpError) || error.status !== 401) throw error
    if (localStorage.getItem(tokenKey) === savedToken) expire()
    else window.location.reload()
    return null
  }
}

export const api = {
  practiceLibrary:()=>request<{items:PracticeEntry[]}>('/api/workbench/library'),
  workbenchTasks: () => request<{ tasks: WorkbenchTask[] }>('/api/workbench/tasks'),
  registerWorkbench: (payload: WorkbenchLaunch) =>
    request<WorkbenchChallenge>('/api/workbench/challenges', { method: 'POST', body: JSON.stringify(payload) }),
  workbenchChallenge: (missionId: string, id: string) =>
    request<WorkbenchChallenge>(`/api/workbench/challenges/${encodeURIComponent(id)}?${new URLSearchParams({ mission_id: missionId })}`),
  openWorkbenchPractices: (missionId: string) =>
    request<{ challenges: WorkbenchChallenge[] }>(`/api/workbench/challenges?${new URLSearchParams({ mission_id: missionId })}`),
  interviewWorkbenchChallenges: (missionId: string, sessionId: string) =>
    request<{ challenges: WorkbenchChallenge[] }>(`/api/workbench/challenges?${new URLSearchParams({ mission_id: missionId, interview_session_id: sessionId })}`),
  workbenchSubmissions: (missionId: string, filters: Record<string, string> = {}) =>
    request<{ submissions: WorkbenchHandback[] }>(`/api/workbench/submissions?${new URLSearchParams({ ...filters, mission_id: missionId })}`),
  runWorkbench: (payload: WorkbenchOperation & { source: string; custom_cases?: WorkbenchCase[] }) =>
    request<WorkbenchRun>('/api/workbench/run', { method: 'POST', body: JSON.stringify(payload) }),
  proposeWorkbench: (payload: ProposalRequest) =>
    request<WorkbenchProposal>('/api/workbench/vibe/propose', { method: 'POST', body: JSON.stringify(payload) }),
  submitWorkbench: (payload: WorkbenchFinish) =>
    request<WorkbenchHandback>('/api/workbench/submit', { method: 'POST', body: JSON.stringify(payload) }),
  skipWorkbench: (payload: WorkbenchFinish) =>
    request<WorkbenchHandback>('/api/workbench/skip', { method: 'POST', body: JSON.stringify(payload) }),
  ready: () =>
    request<{
      status: string
      version: string
      database: string
      llm_configured: boolean
      llm_model: string | null
      jiuwen_configured: boolean
      sandbox_mode: string
    }>('/api/system/ready'),
  listMissions: () => request<any[]>('/api/proofpilot/missions'),
  createMission: (payload: Record<string, any>) =>
    request<any>('/api/proofpilot/missions', { method: 'POST', body: JSON.stringify(payload) }),
  listDemos: () => request<DemoPreset[]>('/api/studio/demos'),
  getStudioState: (missionId: string) => request<StudioState>(`/api/studio/state/${missionId}`),
  planInterview: (missionId: string, payload: PlanRequest, personalize = false) =>
    request<PlanPreview>(`/api/studio/interview-plan/${missionId}?personalize=${personalize}`, { method: 'POST', body: JSON.stringify(payload) }),
  answerStage: (missionId: string, payload: StageAnswer, options?: {requirePrepared?:boolean}) =>
    request<InterviewTurn>(`/api/studio/interview-session/${missionId}/answer`, {
      method: 'POST', body: JSON.stringify(payload),
      ...(options?.requirePrepared ? {headers:{'X-Require-Prepared':'1'}} : {}),
    }),
  questionBasis: (missionId: string, sessionId: string, revision: number) =>
    request<QuestionBasis>(`/api/studio/interview-session/${missionId}/basis?session_id=${encodeURIComponent(sessionId)}&expected_revision=${revision}`),
  interviewChecks: (missionId: string, sessionId: string) =>
    request<CheckProgress>(`/api/interview-checks/${missionId}/${encodeURIComponent(sessionId)}`),
  stageControl: (missionId: string, payload: StageControl) =>
    request<InterviewTurn>(`/api/studio/interview-session/${missionId}/control`, { method: 'POST', body: JSON.stringify(payload) }),
  prepareAnswer: (missionId: string, payload: StageAnswer) =>
    request<{prepared:boolean}>(`/api/studio/interview-session/${missionId}/prepare-answer`, { method: 'POST', body: JSON.stringify(payload) }),
  cancelPreparedAnswer: (missionId: string, payload: {session_id:string; expected_revision:number; client_submission_id:string}) =>
    request<{cancelled:boolean}>(`/api/studio/interview-session/${missionId}/prepare-answer/cancel`, { method: 'POST', body: JSON.stringify(payload), keepalive: true }),
  codingHelp: (missionId: string, payload: { challenge_id: string; source: string; prompt: string; expected_revision: number }) =>
    request<CodingAdvice>(`/api/studio/interview-session/${missionId}/coding-help`, { method: 'POST', body: JSON.stringify(payload) }),
  interviewSession: (missionId: string, payload: { operation: SessionOperation; session_id?: string; duration_minutes?: number; expected_revision: number; plan?: ConfirmedPlan; adapt_from?:string }) =>
    request<InterviewSession>(`/api/studio/interview-session/${missionId}`, { method: 'POST', body: JSON.stringify(payload) }),
  openChallenge: (missionId: string, turn_id: string, expected_revision: number, decision: 'enter' | 'decline' = 'enter', mode?: PracticeMode) =>
    request<InterviewSession>(`/api/studio/interview-session/${missionId}/challenge`, { method: 'POST', body: JSON.stringify({ turn_id, expected_revision, decision, mode }) }),
  videoOffer: (missionId: string, sessionId: string, sdp: string, portrait: 'teal' | 'auburn' | 'studio') =>
    request<RTCSessionDescriptionInit>(`/api/studio/interview-session/${missionId}/${sessionId}/video`, { method: 'POST', body: JSON.stringify({ sdp, portrait }) }),
  videoConfig: (missionId: string, sessionId: string) =>
    request<RTCConfiguration>(`/api/studio/interview-session/${missionId}/${sessionId}/ice`),
  uploadResume: async (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return request<{ filename: string; char_count: number; text: string; extracted_claims: string[]; parser: string }>(
      '/api/studio/upload-resume',
      { method: 'POST', body: fd },
    )
  },
  quickScan: (payload: { material_ids?: string[]; model_terms?: boolean; resume_text: string; repo_url?: string; demo_preset?: string | null; mission_id?: string | null; source_file?: { name: string; text: string } }) =>
    request<QuickScanResult>('/api/studio/quickscan', { method: 'POST', body: JSON.stringify(payload) }),
  evalCounterfactual: (payload: {
    client_submission_id?: string
    retry_topic?: string
    expected_revision?: number
    mission_id?: string | null
    scan_id?: string
    probe_index?: number
    session_id?: string
    probe_id: string
    skill_domain?: string
    question: string
    answer: string
    contrast_prediction?: string
    contrast_mode?: 'direct' | 'adaptive'
    allow_retry_invitation?: boolean
    allow_prediction_invitation?: boolean
    rule_response?: 'confirm' | 'correct'
    speech_uncertain_words?: string[]
    interaction_mode?: InterviewMode
    voice_playbacks?: PlaybackTrace[]
    unified_diff: string
    deterministic_oracle: string
    expected_reasoning_points: string[]
    evidence_id?: string
    history?: Record<string, any>[]
  }) => request<VerificationResult & { turn_id?: string }>('/api/studio/counterfactual/evaluate', { method: 'POST', body: JSON.stringify(payload) }),
  speechVoices: () => request<import('./questionVoice').VoiceOptions>('/api/studio/speech/voices'),
  renderQuestion: (text: string, signal: AbortSignal, voice:import('./questionVoice').QuestionVoice='native',speed:'normal'|'slow'|'fast'='normal') => request<ArrayBuffer>('/api/studio/speech/render', {
    method: 'POST', headers: { Accept: 'audio/wav' }, body: JSON.stringify({ text, voice, speed }), signal,
  }),
  relisten: (pcm: Blob, signal: AbortSignal) => request<{ text: string }>('/api/studio/speech/relisten', {
    method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: pcm, signal,
  }),
  listLabs: () => request<{ labs: MiniAgentLab[] }>('/api/studio/labs'),
  runLab: (lab_id: string, source: string, mission_id?: string | null, hinted = false, challenge_id?: string, complete_challenge = true, review_turn_id?: string, request_id?:string, elective_retest?:boolean) =>
    request<LabRunResult>('/api/studio/labs/run', { method: 'POST', body: JSON.stringify({ lab_id, source, mission_id, hinted, challenge_id, complete_challenge, review_turn_id, request_id, elective_retest }) }),
  listReferenceCards: () => request<{ cards: ReferenceCard[] }>('/api/studio/reference-cards'),
  evalReference: (payload: { mission_id?: string | null; card_id: string; user_snippet: string; question: string; answer: string }) =>
    request<VerificationResult>('/api/studio/reference/evaluate', { method: 'POST', body: JSON.stringify(payload) }),
  getBoraCockpit: (missionId: string) => request<BoraCockpitData>(`/api/studio/bora/${missionId}`),
  getStudioReport: (missionId: string) => request<StudioReport>(`/api/studio/report/${missionId}`, { cache: 'no-store' }),
  renameSession: (missionId: string, sid: string, title: string) =>
    request<{ title: string }>(`/api/studio/report/${missionId}/sessions/${sid}`, { method: 'PATCH', body: JSON.stringify({ title }) }),
  sessionRemoval: (missionId: string, sid: string) => request<SessionRemoval>(`/api/studio/report/${missionId}/sessions/${sid}/removal`),
  removeSession: (missionId: string, sid: string) => request<void>(`/api/studio/report/${missionId}/sessions/${sid}`, { method: 'DELETE' }),
  saveReviewAnswer: (missionId: string, turnId: string, answer: string) =>
    request<{ saved: boolean }>(`/api/studio/report/${missionId}/turns/${turnId}/practice`, { method: 'POST', body: JSON.stringify({ answer }) }),
  listMemories: (missionId: string) => request<{ memories: MemoryItem[] }>(`/api/studio/memory/${missionId}`),
  addMemory: (missionId: string, category: string, content: string) =>
    request<MemoryItem>(`/api/studio/memory/${missionId}`, { method: 'POST', body: JSON.stringify({ category, content }) }),
  forgetMemory: (missionId: string, memoryId: string) =>
    request<{ forgotten: boolean }>(`/api/studio/memory/${missionId}/${memoryId}`, { method: 'DELETE' }),
  listRoles: () =>
    request<{ revision: string; roles: PrepRole[] }>('/api/proofpilot/roles'),
  missionCommand: (missionId: string, payload: { request_id: string; action: string; payload?: Record<string, unknown> }) =>
    // 调用方只关心是否成功，随后的状态一律重新读取交接包，所以不声明响应正文的结构。
    request<unknown>(`/api/proofpilot/missions/${missionId}/commands`, { method: 'POST', body: JSON.stringify(payload) }),
  readRepository: (missionId: string, url: string, experienceId: string, requestId: string) =>
    request<unknown>(`/api/proofpilot/missions/${missionId}/commands`, {
      method: 'POST',
      body: JSON.stringify({
        request_id: requestId,
        action: 'repository',
        payload: { url, claim_ids: [experienceId], source_kind: 'user_project' },
      }),
    }),
  confirmSource: (missionId: string, sourceId: string, requestId: string) =>
    request<unknown>(`/api/proofpilot/missions/${missionId}/commands`, {
      method: 'POST',
      body: JSON.stringify({ request_id: requestId, action: 'confirm_source', payload: { record_id: sourceId } }),
    }),
  getPreparation: (missionId: string) => request<PreparationPack>(`/api/preparation/${missionId}`),
  uploadPrepMaterial: (missionId: string, file: Blob, filename: string, category: MaterialCategory, requestId: string) => {
    const fd = new FormData()
    fd.append('file', file, filename)
    return request<PreparationPack>(`/api/preparation/${missionId}/materials?category=${category}&request_id=${requestId}`, { method: 'POST', body: fd })
  },
  setMaterialRepo: (missionId: string, recordId: string, url: string, requestId: string) =>
    request<PreparationPack>(`/api/preparation/${missionId}/materials/${recordId}/repo`, {
      method: 'POST',
      body: JSON.stringify({ request_id: requestId, url }),
    }),
  confirmPreparation: (missionId: string, requestId: string) =>
    request<PreparationPack>(`/api/preparation/${missionId}/confirm`, { method: 'POST', body: JSON.stringify({ request_id: requestId }) }),
}
