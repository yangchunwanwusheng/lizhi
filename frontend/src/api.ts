/** ProofPilot 2.0 Studio API Client (Full Closed-Loop Persistent Edition) */
import type { PlaybackTrace } from './voiceFloor'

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

export interface VerificationResult {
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
  evidence_decision?: { action: string; reason: string; condition?: string }
  observation_receipt?: {
    source: 'controlled_retry_model'
    selected_condition: string
    runs: { condition: string; description: string; stable_keys: string[]; stable_count: number; fresh_keys: string[]; fresh_count: number }[]
  }
  workflow_trace?: WorkflowTraceStep[]
  usage?: Record<string, any>
}

export interface InterviewSession {
  challenge?: { id: string; lab_id: string; turn_id: string; probe_index: number; scan_id: string } | null
  session_id: string
  revision: number
  status: 'running' | 'paused' | 'finished'
  duration_minutes: number
  elapsed_seconds: number
  as_of: string
  pacing: { kind: 'probe' | 'advance' | 'focus' | 'close'; label: string; probe_index: number | null }
}

export interface InterviewTurn extends VerificationResult {
  retained_quote?: string
  previous_assessment_review?: { turn_id: string; prior_verdict: string; receipt_id: string; change: 'retract' | 'confirm' | 'unresolved'; reason: string }
  challenge_goal?: string
  challenge_receipt?: { question: string; hinted: boolean; attempt_id: string }
  session_id?: string | null
  turn_id?: string
  scan_id?: string
  probe_index?: number
  probe_id: string
  question: string
  answer: string
}

export interface FailedInterviewAnswer {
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
  mission: { id: string; title: string; role: string; daily_minutes: number }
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

export interface StudioReport {
  interview_timelines: { session_id: string; started_at?: string; finished_at?: string; events: {
    event_id: string; stage: string; title: string; recorded_at: string
    question?: string; answer?: string; reason?: string; lab_id?: string; lab_title?: string
    previous_change?: string; result_summary?: string; hinted?: boolean
    voice_playbacks?: PlaybackTrace[]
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
  turns: Record<string, any>[]
  attempts: Record<string, any>[]
  reference_evals: Record<string, any>[]
  markdown: string
}

export interface StudioUser {
  id: number
  username: string
  display_name: string
  is_admin: boolean
}

export const tokenKey = 'pp_v2_token'
let authToken = localStorage.getItem(tokenKey) || ''

export function clearSession() {
  authToken = ''
  localStorage.removeItem(tokenKey)
}

class HttpError extends Error {
  constructor(readonly status: number, message: string) { super(message) }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = {
    ...(init.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }),
    ...(init.headers as Record<string, string> | undefined),
  }
  if (authToken) {
    headers['Authorization'] = `Bearer ${authToken}`
  }
  const resp = await fetch(path, { ...init, headers })
  if (!resp.ok) {
    if (resp.status === 401 && headers.Authorization && !path.startsWith('/api/auth/')
        && headers.Authorization === `Bearer ${localStorage.getItem(tokenKey)}`) {
      clearSession()
      window.location.reload()
    }
    const err = await resp.json().catch(() => ({ detail: resp.statusText }))
    const msg = typeof err.detail === 'string' ? err.detail : err.message || err.detail?.message || resp.statusText
    throw new HttpError(resp.status, msg)
  }
  if (resp.status === 204) return undefined as unknown as T
  return resp.json()
}

type SignInMethod = 'login' | 'register' | 'demo'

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
    if (localStorage.getItem(tokenKey) === savedToken) clearSession()
    else window.location.reload()
    return null
  }
}

export const api = {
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
  interviewSession: (missionId: string, payload: { operation: 'start' | 'pause' | 'resume' | 'resize' | 'finish'; duration_minutes?: number; expected_revision: number }) =>
    request<InterviewSession>(`/api/studio/interview-session/${missionId}`, { method: 'POST', body: JSON.stringify(payload) }),
  openChallenge: (missionId: string, turn_id: string, expected_revision: number) =>
    request<InterviewSession>(`/api/studio/interview-session/${missionId}/challenge`, { method: 'POST', body: JSON.stringify({ turn_id, expected_revision }) }),
  videoOffer: (missionId: string, sessionId: string, sdp: string) =>
    request<RTCSessionDescriptionInit>(`/api/studio/interview-session/${missionId}/${sessionId}/video`, { method: 'POST', body: JSON.stringify({ sdp }) }),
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
  quickScan: (payload: { resume_text: string; repo_url?: string; demo_preset?: string | null; mission_id?: string | null; source_file?: { name: string; text: string } }) =>
    request<QuickScanResult>('/api/studio/quickscan', { method: 'POST', body: JSON.stringify(payload) }),
  evalCounterfactual: (payload: {
    mission_id?: string | null
    scan_id?: string
    probe_index?: number
    session_id?: string
    probe_id: string
    skill_domain?: string
    question: string
    answer: string
    speech_uncertain_words?: string[]
    interaction_mode?: 'text' | 'voice'
    voice_playbacks?: PlaybackTrace[]
    unified_diff: string
    deterministic_oracle: string
    expected_reasoning_points: string[]
    evidence_id?: string
    history?: Record<string, any>[]
  }) => request<VerificationResult & { turn_id?: string }>('/api/studio/counterfactual/evaluate', { method: 'POST', body: JSON.stringify(payload) }),
  relisten: (pcm: Blob, signal: AbortSignal) => request<{ text: string }>('/api/studio/speech/relisten', {
    method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: pcm, signal,
  }),
  listLabs: () => request<{ labs: MiniAgentLab[] }>('/api/studio/labs'),
  runLab: (lab_id: string, source: string, mission_id?: string | null, hinted = false, challenge_id?: string, complete_challenge = true) =>
    request<LabRunResult>('/api/studio/labs/run', { method: 'POST', body: JSON.stringify({ lab_id, source, mission_id, hinted, challenge_id, complete_challenge }) }),
  listReferenceCards: () => request<{ cards: ReferenceCard[] }>('/api/studio/reference-cards'),
  evalReference: (payload: { mission_id?: string | null; card_id: string; user_snippet: string; question: string; answer: string }) =>
    request<VerificationResult>('/api/studio/reference/evaluate', { method: 'POST', body: JSON.stringify(payload) }),
  getBoraCockpit: (missionId: string) => request<BoraCockpitData>(`/api/studio/bora/${missionId}`),
  getStudioReport: (missionId: string) => request<StudioReport>(`/api/studio/report/${missionId}`),
  listMemories: (missionId: string) => request<{ memories: MemoryItem[] }>(`/api/studio/memory/${missionId}`),
  addMemory: (missionId: string, category: string, content: string) =>
    request<MemoryItem>(`/api/studio/memory/${missionId}`, { method: 'POST', body: JSON.stringify({ category, content }) }),
  forgetMemory: (missionId: string, memoryId: string) =>
    request<{ forgotten: boolean }>(`/api/studio/memory/${missionId}/${memoryId}`, { method: 'DELETE' }),
}
