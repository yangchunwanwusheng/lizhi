// 归属还没定的原句：本人逐句认领或划给别人。挪不进目标栏时原样保留。
type Owned = { contribution: string; exclusions?: string; shared?: string; unstated?: string };
export type OpenField = 'shared' | 'unstated';

export const sentences = (text?: string) => (text || '').split('；').map(value => value.trim()).filter(Boolean);
export const summaryLine = (value: string) => /^另有\d+句见原文$|（原句见原文）$/.test(value);

export function assign(project: Owned, from: OpenField, sentence: string, to: 'mine' | 'others'): boolean {
  const key = to === 'mine' ? 'contribution' : 'exclusions';
  const current = (project[key] || '').trim().replace(/[。；，]+$/, '');
  const next = [current, sentence].filter(Boolean).join('；');
  if (next.length > (to === 'mine' ? 800 : 500)) return false;
  project[key] = next;
  project[from] = sentences(project[from]).filter(value => value !== sentence).join('；');
  return true;
}
