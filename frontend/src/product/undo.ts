/**
 * 可撤销的删除。用法：
 *
 *   removeLater('gap:' + id, '这条错位', (init) => mind.dropGap(id, init))
 *
 * 列表用 removing.has('gap:' + id) 过滤掉等待中的条目；<UndoBar />在Product.vue里挂一次。
 * 几秒内没点撤销才真正删除。刷新或关页时立刻提交，commit要把init传给请求。
 * 删完之后需要刷新计数之类的，放在commit返回的Promise后面。
 */
import { reactive, shallowRef } from 'vue';

const WAIT = 7000;
type Pending = { key: string; label: string; commit: (init: RequestInit) => Promise<unknown>; back?: HTMLElement | null };

export const removing = reactive(new Set<string>());
export const pending = shallowRef<Pending>();
export const failure = shallowRef('');
let timer = 0;

export function removeLater(key: string, label: string, commit: Pending['commit']) {
  void flush();
  failure.value = '';
  removing.add(key);
  pending.value = { key, label, commit };
  resume();
}
/** 鼠标停在提示条上或焦点在里面时不倒计时。 */
export function pause() {
  clearTimeout(timer);
}
export function resume() {
  clearTimeout(timer);
  if (pending.value) timer = window.setTimeout(() => void flush(), WAIT);
}
export function undo() {
  const item = pending.value;
  if (!item) return;
  clearTimeout(timer);
  pending.value = undefined;
  removing.delete(item.key);
}
export async function flush(init: RequestInit = {}) {
  const item = pending.value;
  if (!item) return;
  clearTimeout(timer);
  pending.value = undefined;
  try {
    await item.commit(init);
  } catch (error) {
    removing.delete(item.key);
    failure.value = item.label + '没删掉。' + (error instanceof Error ? error.message : '请再试一次。');
  }
}
if (typeof window !== 'undefined') window.addEventListener('pagehide', () => void flush({ keepalive: true }));
