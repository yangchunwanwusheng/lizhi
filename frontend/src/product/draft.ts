/** 没发出去的话。关掉浏览器再打开也要在，所以放localStorage；写不进去时退回内存。 */
const volatile = new Map<string, string>();
const OWNER = 'lz.owner';

export function readDraft(key: string): string {
  const kept = volatile.get(key);
  if (kept !== undefined) return kept;
  try {
    return localStorage.getItem(key) ?? '';
  } catch {
    return '';
  }
}
/** 返回false表示只留在了内存里，刷新会丢。 */
export function writeDraft(key: string, value?: string): boolean {
  try {
    if (value) localStorage.setItem(key, value);
    else localStorage.removeItem(key);
    volatile.delete(key);
    return true;
  } catch {
    volatile.set(key, value ?? '');
    return false;
  }
}
export function forgetDrafts(match: (key: string) => boolean = () => true) {
  try {
    for (const key of Object.keys(localStorage)) {
      if (key.startsWith('lz.') && key !== 'lz.theme' && match(key)) localStorage.removeItem(key);
    }
  } catch {
    /* 本机存储不可用时没有东西可清 */
  }
  for (const key of [...volatile.keys()]) if (match(key)) volatile.delete(key);
}
/** 换了账号，上一个人没发出去的话不能留给下一个人看。 */
export function ownDrafts(user: number) {
  const before = readDraft(OWNER);
  if (before && before !== String(user)) forgetDrafts();
  writeDraft(OWNER, String(user));
}
