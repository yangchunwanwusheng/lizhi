import { request } from '../api';
import { uid } from './model';

export const lenses = {
  ownership: '个人贡献',
  verification: '验证方法',
  tradeoff: '技术取舍',
  failure: '排查故障',
  transfer: '应对变化',
} as const;
export type Lens = keyof typeof lenses;
export type CoachData =
  | { kind: 'goal'; payload: { lens: Lens; note?: string } }
  | { kind: 'story'; payload: { title: string; note: string } }
  | { kind: 'preference'; payload: { order: 'retry_first' | 'example_first' } }
  | { kind: 'split'; payload: Record<string, never> };
export type CoachStatus = 'active' | 'paused' | 'retired';
export type CoachItem = CoachData & {
  id: string;
  version: number;
  status: CoachStatus;
  source_refs: string[];
  /** 来源那一答后来停用或改过口，这里写明。 */
  basis_note?: string;
};
const path = (mid: string) => '/api/studio/coach/' + mid + '/items';
export const getCoach = async (mid: string) => (await request<{ items: CoachItem[] }>(path(mid))).items;
export const saveCoach = (mid: string, value: CoachData, refs: string[] = [], key = uid()) =>
  request<CoachItem>(path(mid), {
    method: 'POST',
    body: JSON.stringify({ ...value, request_id: key, source_refs: refs }),
  });
export const updateCoach = (
  mid: string,
  item: CoachItem,
  patch: { status?: CoachStatus; payload?: CoachData['payload'] },
) =>
  request<CoachItem>(path(mid) + '/' + item.id, {
    method: 'PATCH',
    body: JSON.stringify({ expected_version: item.version, ...patch }),
  });
export const forgetCoach = (mid: string, item: CoachItem) =>
  request<{ forgotten: boolean }>(path(mid) + '/' + item.id, {
    method: 'DELETE',
    headers: { 'If-Match': String(item.version) },
  });
