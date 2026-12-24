// 归属还没定的原句：本人逐句认领或划给别人。挪不进目标栏时原样保留。
type Owned = { contribution: string; exclusions?: string; shared?: string; unstated?: string };
export type OpenField = 'shared' | 'unstated';

export const sentences = (text?: string) => (text || '').split('；').map(value => value.trim()).filter(Boolean);
export const summaryLine = (value: string) => /^另有\d+句见原文$|（原句见原文）$/.test(value);

const bare = (value: string) => value.trim().replace(/[。；，]+$/, '');
/** 认领过的一句还在不在“我做的”里。本人改写过就不算了。 */
export const owns = (project: Owned, sentence: string) => sentences(project.contribution).some(value => bare(value) === bare(sentence));
/** 认领错了单条改：划给别人，或者放回去再想。 */
export function reassign(project: Owned, sentence: string, to: 'others' | OpenField): boolean {
  const key = to === 'others' ? 'exclusions' : to;
  const next = [(project[key] || '').trim().replace(/[。；，]+$/, ''), sentence].filter(Boolean).join('；');
  if (next.length > 500) return false;
  project[key] = next;
  project.contribution = sentences(project.contribution).filter(value => bare(value) !== bare(sentence)).join('；');
  return true;
}

export function assign(project: Owned, from: OpenField, sentence: string, to: 'mine' | 'others'): boolean {
  const key = to === 'mine' ? 'contribution' : 'exclusions';
  const current = (project[key] || '').trim().replace(/[。；，]+$/, '');
  const next = [current, sentence].filter(Boolean).join('；');
  if (next.length > (to === 'mine' ? 800 : 500)) return false;
  project[key] = next;
  project[from] = sentences(project[from]).filter(value => value !== sentence).join('；');
  return true;
}
