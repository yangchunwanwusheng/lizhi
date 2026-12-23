import type { PageResult, Posting } from './materials';

const privateParams = new Set([
  'token',
  'access_token',
  'api_key',
  'authorization',
  'secret',
  'signature',
  'key',
  'password',
  'auth',
  'x-amz-signature',
  'x-amz-credential',
  'x-amz-security-token',
  'code_verifier',
]);
export function publicUrl(raw: string) {
  let link: URL;
  try {
    link = new URL(raw.trim());
  } catch {
    throw Error('请粘贴完整的HTTPS链接。项目介绍可以放进下方的经历栏。');
  }
  const query = [
    ...Array.from(link.searchParams.keys()),
    ...Array.from(new URLSearchParams(link.hash.slice(1).split('?').at(-1)).keys()),
  ];
  if (
    raw.includes('\\') ||
    link.protocol !== 'https:' ||
    link.port ||
    link.username ||
    link.password ||
    query.some((k) => privateParams.has(k.toLowerCase()))
  )
    throw Error('请使用不含登录信息和访问令牌的公开HTTPS链接。');
  if (link.href.length > 1800) throw Error('链接过长，请使用公开页面的原始地址。');
  return link.href;
}
export function publicLinks(raw: string) {
  const values = [...new Set(raw.split(/\s+/).filter(Boolean).map(publicUrl))];
  if (values.length > 8) throw Error('每个目标最多添加8条链接。');
  return values;
}

// 旧档案可能包含不符合现行规则的链接。允许移除，禁止直接导航。
export function sourceHref(raw: string): string | undefined {
  try { return publicUrl(raw); } catch { return undefined; }
}

export function readablePages(result: PageResult, url: string): Posting[] {
  const entries = result.kind === 'list' ? result.candidates : [result];
  return entries.filter(page => page.text?.trim() && (page.kind !== 'search' ||
    (page.links?.length && page.links.every(link => sourceHref(link.url)))))
    .map(page => ({ ...page, url, title: page.title || new URL(url).hostname }));
}

// 只用实际可展示的网页和仓库更新本轮来源，保留未参与本轮的已保存链接。
export function mergeSourceLinks(saved: string[], previous: string[], submitted: string[], repositories: string[], pages: Posting[]) {
  const accepted = new Set([...repositories, ...pages.map(page => page.url)]);
  const current = submitted.filter(url => accepted.has(url));
  const links = [...new Set([...saved.filter(link => !previous.includes(link)), ...current])];
  return { links, current };
}
