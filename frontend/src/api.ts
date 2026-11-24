/** ProofPilot 2.0 Studio API Client */

export interface DemoPreset {
  id: string
  name: string
  repo_url: string
  commit: string
  default_resume: string
  file_count: number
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

export interface ClaimAudit {
  claim: string
  risk_type: 'verified_implementation' | 'ghost_claim' | 'paper_armor' | 'vibe_blindspot' | 'insufficient_evidence'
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
  repository: string
  repo_url: string
  commit: string
  retrieval_mode: string
  risk_summary: {
    ghost_claim: number
    paper_armor: number
    vibe_blindspot: number
    verified_implementation: number
  }
  audits: ClaimAudit[]
  counterfactual_probes: CounterfactualProbe[]
  evidence_graph: { nodes: GraphNode[]; edges: GraphEdge[] }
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
  usage?: Record<string, any>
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

export interface LabRunResult {
  passed: boolean
  execution: string
  feedback: string
  output?: string
  tests: { name: string; passed: boolean; actual_preview?: string; expected_preview?: string }[]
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

export interface BoraCockpitData {
  policy_version: string
  selected: Record<string, any> | null
  alternatives: Record<string, any>[]
  stop_code: string | null
  stop_reason: string | null
  skill_tracks: Record<string, SkillTrack>
  budget_remaining: { minutes: number; tokens: number; executions: number }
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

let authToken = localStorage.getItem('pp_v2_token') || ''

export function setToken(token: string) {
  authToken = token
  localStorage.setItem('pp_v2_token', token)
}

export function getToken(): string {
  return authToken
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...(init.headers as Record<string, string> | undefined),
  }
  if (authToken) {
    headers['Authorization'] = `Bearer ${authToken}`
  }
  const resp = await fetch(path, { ...init, headers })
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: resp.statusText }))
    const msg = typeof err.detail === 'string' ? err.detail : err.message || err.detail?.message || resp.statusText
    throw new Error(msg)
  }
  if (resp.status === 204) return undefined as unknown as T
  return resp.json()
}

export const api = {
  ready: () => request<{ status: string; version: string; database: string; llm_configured: boolean; llm_model: string | null; jiuwen_configured: boolean; sandbox_mode: string }>('/api/system/ready'),
  demoLogin: async () => {
    const res = await request<{ access_token: string; user: { id: number; username: string; display_name: string } }>('/api/auth/demo', { method: 'POST' })
    setToken(res.access_token)
    return res
  },
  listMissions: () => request<any[]>('/api/proofpilot/missions'),
  createMission: (payload: Record<string, any>) =>
    request<any>('/api/proofpilot/missions', { method: 'POST', body: JSON.stringify(payload) }),
  listDemos: () => request<DemoPreset[]>('/api/studio/demos'),
  quickScan: (payload: { resume_text: string; repo_url?: string; demo_preset?: string | null }) =>
    request<QuickScanResult>('/api/studio/quickscan', { method: 'POST', body: JSON.stringify(payload) }),
  evalCounterfactual: (payload: {
    question: string
    answer: string
    unified_diff: string
    deterministic_oracle: string
    expected_reasoning_points: string[]
    evidence_id?: string
  }) => request<VerificationResult>('/api/studio/counterfactual/evaluate', { method: 'POST', body: JSON.stringify(payload) }),
  listLabs: () => request<{ labs: MiniAgentLab[] }>('/api/studio/labs'),
  runLab: (lab_id: string, source: string) =>
    request<LabRunResult>('/api/studio/labs/run', { method: 'POST', body: JSON.stringify({ lab_id, source }) }),
  listReferenceCards: () => request<{ cards: ReferenceCard[] }>('/api/studio/reference-cards'),
  getBoraCockpit: (missionId: string) => request<BoraCockpitData>(`/api/studio/bora/${missionId}`),
  listMemories: (missionId: string) => request<{ memories: MemoryItem[] }>(`/api/studio/memory/${missionId}`),
  addMemory: (missionId: string, category: string, content: string) =>
    request<MemoryItem>(`/api/studio/memory/${missionId}`, { method: 'POST', body: JSON.stringify({ category, content }) }),
  forgetMemory: (missionId: string, memoryId: string) =>
    request<{ forgotten: boolean }>(`/api/studio/memory/${missionId}/${memoryId}`, { method: 'DELETE' }),
}
