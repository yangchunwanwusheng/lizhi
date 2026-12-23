import type { SESSION_KINDS } from './sessionIndex';
import { stageTurns } from './reviewTurns';
import {
  api,
  request,
  type LiveFormat,
  type InterviewProfile,
  type InterviewSession,
  type InterviewTurn,
  type QuickScanResult,
} from '../api';
export type Project = { id?: string; material_ids?: string[]; repository_url?: string; repository_scan?: string | null; exclusions?: string; shared?: string; unstated?: string; name: string; contribution: string; stack: string; result: string; quote: string; basis?: string; likely?: string; hint?: string };
export type SearchReference = { original: string; urls: string[]; text: string; kind: 'search' };
export type Dossier = {
  example?: boolean;
  search_references?: SearchReference[];
  priority?: string;
  exclusions?: string;
  company_context?: string;
  role: string;
  company: string;
  jd: string;
  education: string;
  skills: string;
  projects: Project[];
  links: string[];
  sources: string[];
  material_ids?: string[];
  scan_id?: string | null;
};
/** 投递列表里的一场，新的在前。 */
export type PastSession = {
  id: string;
  kind: keyof typeof SESSION_KINDS;
  title: string;
  status: string;
  started_at: string;
};
export type Target = {
  sessions?: PastSession[];
  status?: string;
  latest?: string;
  last_finished?: string;
  finished?: number;
  saved_at?: string;
  practiced_at?: string;
  id: string;
  mission: string;
  title: string;
  profile: Dossier;
};
export type Unfiled = { mission: string; files: { id: string; name: string; category: string }[] }
export type Index = { bounded_evidence?: boolean; unfiled?: Unfiled[]; search_provider?: string | null; items: Target[]; ai: boolean; voice: boolean; organize: boolean };
export const empty = (): Dossier => ({
  example: false, search_references: [], scan_id: null, exclusions: '', priority: '', company_context: '',
  role: '',
  company: '',
  jd: '',
  education: '',
  skills: '',
  projects: [],
  links: [],
  sources: [], material_ids: [],
});
export const project = (): Project => ({ id: uid(), name: '', contribution: '', stack: '', result: '', quote: '' });
export const uid = () => crypto.randomUUID().replaceAll('-', '');
export const errText = (e: unknown) => (e instanceof Error ? e.message : '连接中断，请重试');
export const post = <T>(path: string, data: unknown, method = 'POST') =>
  request<T>(path, { method, body: JSON.stringify(data) });
export const index = () => request<Index>('/api/studio/dossiers');
export const sample = (): Dossier => ({
  ...empty(), example: true,
  role: 'AI应用开发工程师',
  company: '星海科技（示例）',
  education: '计算机科学与技术 · 应届生',
  skills: 'Python · FastAPI · PostgreSQL · Redis',
  jd: '负责智能体工具调用、异步任务调度与失败恢复，保障高并发下订单状态一致性。',
  projects: [
    {
      id: uid(), name: '智能订单助手',
      contribution: '我负责订单工具的超时重试和幂等处理，避免重复创建订单。',
      stack: 'Python / FastAPI / ARQ',
      result: '在响应丢失后，重复请求仍只创建一笔订单。',
      quote: '负责工具调用重试与订单去重。',
    },
  ],
  sources: ['砺知示例 · 订单智能体'],
  links: [],
});
export type Path = 'challenge' | 'sprint' | 'full';
export function profileFor(d: Dossier, format: LiveFormat) {
  const profile: InterviewProfile = {
    role: d.role,
    company: d.company,
    jd: d.jd,
    contribution: d.projects.find(p => p.contribution?.trim())?.contribution || '',
    goal:
      d.priority ||
      {
        balanced: '',
        project: '解释项目中的具体决策',
        design: '系统设计与故障边界',
        communication: '合作、分歧与个人职责',
      }[format.focus],
    experience: 'campus',
    difficulty: 'adaptive',
    track: 'rounds',
    interviewer: 'panel',
    style: 'formal',
    language: 'zh',
    use_history: false,
  };
  return profile;
}

export function current(session: InterviewSession, turns: InterviewTurn[]) {
  const agenda = session.agenda!;
  const stage = agenda.plan.stages[agenda.index];
  const relevant = turns.filter(
    (t) => t.session_id === session.session_id && !t.retracted && t.stage_id === stage.id,
  );
  const view = stageTurns(relevant, stage.id);
  const entry = stage.entry_turn_id
    ? turns.find((t) => t.session_id === session.session_id && t.turn_id === stage.entry_turn_id)
    : undefined;
  // 题面取自最近一条承载题目的轮次（换方向的控制轮带新题面）；更正与实战状态只认真实回答。
  const carrier = view.carrier || entry;
  const last = view.last || entry;
  return {
    stage,
    question: carrier?.followup_question || stage.opening,
    last,
    waiting: view.latest?.next_action === 'wait' ? view.latest.followup_question : undefined,
    number: view.answered + 1,
    control: view.control,
    questionId: carrier?.next_question_id || carrier?.question_id || carrier?.turn_id || 'opening:' + stage.id,
  };
}
export async function scanProject(
  mid: string,
  dossier: Dossier,
  demo: boolean,
  repo: string,
  file?: File,
  checks: string[] = [],
): Promise<QuickScanResult | undefined> {
  if (!demo && !repo && !file) return;
  const text = dossier.projects.map((p) => p.contribution || p.name).join('\n') || dossier.role + ' 的项目实现';
  const result = await api.quickScan({
    mission_id: mid,
    model_terms: false,
    material_ids: demo ? [] : dossier.material_ids,
    resume_text: (file && checks.length ? [...checks, text].join('\n') : text).slice(0, 20000),
    repo_url: repo,
    demo_preset: demo ? 'demo-agent-platform' : undefined,
    source_file: file ? { name: file.name, text: await file.text() } : undefined,
  });
  if (!result.scan_id) throw new Error('项目分析未保存，请重试。');
  dossier.scan_id = result.scan_id;
  return result;
}
