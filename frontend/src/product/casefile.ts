/** 面试官知道的全部上下文：一条条列出来，能停用、更正、撤回，也能在这里补。 */
import type { InjectionKey, Ref } from 'vue';
import { request } from '../api';
import { post } from './model';
import { publicUrl } from './sourceLinks';

export type CaseItem = {
  id: string; title: string; text: string; state: string; at?: string; editable?: boolean;
  /** 这一条能做什么，由服务给。没给时按状态推断。 */
  actions?: Choice[]; note?: string;
  source?: string | { label?: string; title?: string; name?: string; url?: string } | null;
};
export type CaseGroup = { kind: string; title: string; items: CaseItem[] };
export type CaseFile = { groups: CaseGroup[]; budget?: { limit: number; used: number } };
export type Choice = 'mute' | 'use' | 'correct' | 'forget';
export const caseChanges: InjectionKey<{ revision: Ref<number>; announce: (mission: string) => void }> = Symbol();

const path = (mission: string) => '/api/casefile/' + encodeURIComponent(mission);
export const casefile = {
  read: (mission: string, session?: string) => request<CaseFile>(path(mission) + (session ? '?session_id=' + encodeURIComponent(session) : '')),
  choose: (mission: string, item_id: string, action: Choice, text?: string, init: RequestInit = {}) =>
    request<CaseItem>(path(mission) + '/choice', { ...init, method: 'POST', body: JSON.stringify({ item_id, action, ...(text === undefined ? {} : { text }) }) }),
  note: (mission: string, text: string) => post<CaseItem>(path(mission) + '/notes', { text }),
};

export type Standing = 'on' | 'next' | 'muted' | 'corrected' | 'withdrawn' | 'outside';
const STATES: Record<Standing, string[]> = {
  on: ['on', 'use', 'active', 'available', ''],
  next: ['next'],
  muted: ['muted', 'mute', 'off', 'paused', 'skipped'],
  corrected: ['corrected', 'superseded', 'replaced'],
  withdrawn: ['withdrawn', 'forgotten', 'revoked', 'forget', 'deleted'],
  outside: ['outside', 'out', 'out_of_scope', 'excluded'],
};
/** 认不出的状态按“面试官看不到”处理，宁可少说，不谎称可用。 */
export const standing = (state = ''): Standing =>
  (Object.keys(STATES) as Standing[]).find((key) => STATES[key].includes(state)) || 'outside';
export const STANDING: Record<Standing, string> = { on: '', next: '下一场开始用', muted: '已停用', corrected: '已更正', withdrawn: '已撤回', outside: '这场用不到' };

/** 停用之后总能再打开。 */
export function can(item: CaseItem, action: Choice) {
  if (item.actions) return item.actions.includes(action) || (action === 'use' && item.actions.includes('mute'));
  return ['on', 'muted', 'corrected'].includes(standing(item.state)) && (action !== 'correct' || !!item.editable);
}
/** 怎么面这个人另有开关，不在材料里重复列。 */
export const materials = (groups: CaseGroup[]) => groups
  .filter((g) => !['approach', 'approaches'].includes(g.kind))
  .map((g) => ({ ...g, items: g.items.filter((i) => !i.id.startsWith('approach:')) }))
  .filter((g) => g.items.length);

/** 在这一页或面试里更正过的分工，按项目编号。档案里还留着旧说法，再读仓库时要照新的来。 */
export const duties = (groups: CaseGroup[]) => Object.fromEntries(groups.flatMap((g) => g.items)
  .filter((i) => i.id.startsWith('project:p-') && /^按你(的更正|更正后)/.test(i.note || ''))
  .map((i) => [i.id.slice('project:p-'.length), i.text]));

/** 停用或撤回了的项目，按名字找。有同名的，要全都停了才算，分不清就不标。 */
export function hushedProjects(groups: CaseGroup[]): Record<string, 'muted' | 'withdrawn'> {
  const states = new Map<string, Standing[]>();
  for (const item of groups.flatMap((g) => g.items)) if (item.id.startsWith('project:')) states.set(item.title, [...(states.get(item.title) || []), standing(item.state)]);
  return Object.fromEntries([...states].filter(([, all]) => all.every((s) => s === 'muted' || s === 'withdrawn'))
    .map(([name, all]) => [name, all.every((s) => s === 'withdrawn') ? 'withdrawn' : 'muted']));
}

/** 往期的总开关是单独一条，其余按场次收好。关着时也列，想单独打开或撤回哪一段都找得到；单独打开过的放在最前。 */
export type Part = { key: string; title: string; items: CaseItem[] };
export function pastOf(items: CaseItem[], role = ''): { master?: CaseItem; open: boolean; count: number; parts: Part[] } {
  const master = items.find((i) => i.id === 'past'), rest = items.filter((i) => i !== master);
  if (!master) return { open: true, count: rest.length, parts: [{ key: '', title: '', items: rest }] };
  const open = standing(master.state) === 'on';
  const alone = open ? [] : rest.filter((i) => standing(i.state) === 'on'), others = rest.filter((i) => !alone.includes(i));
  const gaps = others.filter((i) => i.id.startsWith('gap:')), talks = others.filter((i) => !gaps.includes(i));
  const starts = [...new Set(talks.map((i) => i.at || ''))].sort().reverse(), days = starts.map((at) => day(at));
  const parts = starts.map((at, n) => ({
    key: at || 'undated', items: talks.filter((i) => (i.at || '') === at),
    // 同一天面了两场，加上时刻才分得开。
    title: [days[n] && days.filter((d) => d === days[n]).length > 1 ? days[n] + clock(at) : days[n] || '更早的一场', role].filter(Boolean).join(' · '),
  }));
  return { master, open, count: rest.length, parts: [...(alone.length ? [{ key: 'alone', title: '你单独打开的', items: alone }] : []), ...parts, ...(gaps.length ? [{ key: 'gaps', title: '以前想错的', items: gaps }] : [])] };
}
const clock = (at: string) => new Date(at).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false });

export function sourceText(item: Pick<CaseItem, 'source' | 'at'>) {
  const from = typeof item.source === 'string' ? item.source : item.source?.label || item.source?.title || item.source?.name || '';
  return [from, day(item.at)].filter(Boolean).join(' · ');
}
export function day(at?: string) {
  const date = at ? new Date(at) : undefined;
  return date && !Number.isNaN(+date) ? date.toLocaleDateString('zh-CN', { month: 'long', day: 'numeric' }) : '';
}
/** 能打开的只有公开网页，别的不做成链接。 */
export function sourceUrl(item: Pick<CaseItem, 'source'>) {
  const url = typeof item.source === 'object' ? item.source?.url : undefined;
  try { return url ? publicUrl(url) : undefined; } catch { return undefined; }
}

export type Pasted = { kind: 'empty' } | { kind: 'repo' | 'page'; url: string } | { kind: 'text'; use: 'jd' | 'company' | 'note' } | { kind: 'wrong'; why: string };
const HOSTS = /^(github|gitcode|atomgit|gitee)\.com$/i;
/** 贴进来的是仓库、网页还是一段话。仓库里的某个文件也认成这个仓库。 */
export function recognize(raw: string): Pasted {
  const text = raw.trim();
  if (!text) return { kind: 'empty' };
  const words = text.split(/\s+/), links = words.filter((w) => /^https?:\/\//i.test(w) || /^(www\.)?(github|gitcode|atomgit|gitee)\.com\/\S+$/i.test(w));
  if (links.length > 1 && links.length === words.length) return { kind: 'wrong', why: '一次先贴一个链接，读完再贴下一个。' };
  if (links.length !== 1 || words.length > 1) {
    const jd = /岗位职责|工作职责|职位描述|任职要求|任职资格|岗位要求|职位要求/.test(text);
    return { kind: 'text', use: jd ? 'jd' : /公司介绍|公司简介|关于我们|企业介绍/.test(text) ? 'company' : text.length > 200 ? 'jd' : 'note' };
  }
  let link: URL;
  try {
    link = new URL(publicUrl(links[0].replace(/^(?!https?:)/i, 'https://').replace(/^http:/i, 'https:')));
  } catch (e) {
    return { kind: 'wrong', why: e instanceof Error ? e.message : '这个链接打不开。' };
  }
  const host = link.hostname.replace(/^www\./i, '').toLowerCase(), [owner, name] = link.pathname.split('/').filter(Boolean);
  if (!HOSTS.test(host)) return { kind: 'page', url: link.href };
  if (!owner || !name) return { kind: 'wrong', why: '这是个人主页。请贴某一个项目的地址，例如github.com/名字/项目。' };
  return { kind: 'repo', url: 'https://' + (host === 'gitcode.com' ? 'atomgit.com' : host) + '/' + owner + '/' + name.replace(/\.git$/i, '') };
}
export const repoName = (url: string) => url.split('/').filter(Boolean).at(-1) || '项目';
