/** 把核对过的一句再真跑一遍。lines是文件里的行号，text由这次的执行结果现写。 */
import type { ReportCheck } from '../api';
import type { Part } from './duel';

export type Ran = { code: { text: string; line: number }; lines: number[]; text: string; scene?: string; calls?: number; ms?: number };

/** 回放里能换的几种情形，和backend/proofpilot/domain/sample_rerun.py的CASES一致。第一种就是他当时那种。 */
export const CASES = [
  { id: 'refused', name: '每次都连不上' },
  { id: 'timeout', name: '每次都超时' },
  { id: 'recovers', name: '第一次超时，第二次查到' },
];

const bare = (text: string) => text.replaceAll('`', '').trim().replace(/。+$/, '');
/** 复盘里只写了情形的文字，编号在那次核对的记录里。对不上就不猜。 */
export function placeOf(check: Pick<ReportCheck, 'when' | 'part_id'>, parts: Pick<Part, 'id' | 'proof'>[]) {
  const when = check.when.join();
  return parts.find((part) => part.id === check.part_id)?.proof?.find((row) => row.conditions.map(bare).join() === when)?.scenario;
}
