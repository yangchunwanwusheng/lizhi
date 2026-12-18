import { latestStageAnswer } from './reviewTurns';
import {
  api,
  request,
  type LiveFormat,
  type InterviewProfile,
  type InterviewSession,
  type InterviewTurn,
  type QuickScanResult,
} from '../api';
export type Project = { name: string; contribution: string; stack: string; result: string; quote: string };
export type Dossier = {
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
  scan_id?: string | null;
};
export type Target = {
  status?: string;
  latest?: string;
  last_finished?: string;
  finished?: number;
  id: string;
  mission: string;
  title: string;
  profile: Dossier;
};
export type Index = { items: Target[]; ai: boolean; voice: boolean; organize: boolean };
export const empty = (): Dossier => ({
  role: '',
  company: '',
  jd: '',
  education: '',
  skills: '',
  projects: [],
  links: [],
  sources: [],
});
export const project = (): Project => ({ name: '', contribution: '', stack: '', result: '', quote: '' });
export const uid = () => crypto.randomUUID().replaceAll('-', '');
export const errText = (e: unknown) => (e instanceof Error ? e.message : '连接中断，请重试');
export const post = <T>(path: string, data: unknown, method = 'POST') =>
  request<T>(path, { method, body: JSON.stringify(data) });
export const index = () => request<Index>('/api/studio/dossiers');
export const sample = (): Dossier => ({
  role: 'AI应用开发工程师',
  company: '星海科技（示例）',
  education: '计算机科学与技术 · 应届生',
  skills: 'Python · FastAPI · PostgreSQL · Redis',
  jd: '负责智能体工具调用、异步任务调度与失败恢复，保障高并发下订单状态一致性。',
  projects: [
    {
      name: '智能订单助手',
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
    contribution: d.projects[0]?.contribution || '',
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
  const latest = relevant.at(-1);
  const waiting = latest?.next_action === 'wait' ? latest.followup_question : undefined;
  const last =
    latestStageAnswer(relevant, stage.id) ||
    (stage.entry_turn_id
      ? turns.find((t) => t.session_id === session.session_id && t.turn_id === stage.entry_turn_id)
      : undefined);
  const question = last?.followup_question || stage.opening;
  return { stage, question, last, waiting, number: relevant.filter(t => t.next_action !== 'wait').length + 1 };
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
    resume_text: (file && checks.length ? [...checks, text].join('\n') : text).slice(0, 20000),
    repo_url: repo,
    demo_preset: demo ? 'demo-agent-platform' : undefined,
    source_file: file ? { name: file.name, text: await file.text() } : undefined,
  });
  if (!result.scan_id) throw new Error('项目分析未保存，请重试。');
  dossier.scan_id = result.scan_id;
  return result;
}
