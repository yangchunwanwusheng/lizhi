import { HttpError, type MaterialCategory } from '../api';
import { post, type Dossier } from './model';

export type MaterialPart = { material_id?: string; kind: MaterialCategory | 'page'; text: string };
export type Draft = Pick<
  Dossier,
  'role' | 'company' | 'company_context' | 'jd' | 'projects' | 'education' | 'skills' | 'exclusions'
> & { redacted: boolean; method?: 'model' | 'rules'; conflicts?: Partial<Record<'role' | 'company' | 'education' | 'skills', string[]>> };

export type Posting = {
  title: string; text: string; company?: string; role?: string; url: string; company_context?: string;
  kind?: 'search' | 'page' | 'jd'; links?: { title: string; url: string }[];
};
export type PageResult = Posting | { kind: 'list'; candidates: Posting[] };
export function bindReference(d: Dossier, posting: Posting) {
  if (posting.kind !== 'search') return;
  const urls = [...new Set((posting.links || []).map(link => publicUrl(link.url)))];
  if (!urls.length) throw Error('缺少可靠来源，未采用这条摘要。');
  const next = (d.search_references || []).filter(item => item.original !== posting.url);
  if (next.length >= 8) throw Error('参考来源已满，请先移除不需要的内容。');
  d.search_references = [...next, { original: publicUrl(posting.url), urls, text: posting.text.slice(0, 1200), kind: 'search' }];
  d.sources = [...new Set([...d.sources, '招聘搜索摘要（仅供参考）'])];
}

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

// 给每份材料一次进入上下文的机会，长简历不应挤掉放在最后的招聘要求。
export function excerpts(parts: MaterialPart[]) {
  const chosen = parts.filter((item) => item.text.trim());
  let remaining = 24000;
  const sizes = chosen.map(() => 0);
  const order = chosen.map((p, i) => ({ i, length: p.text.length })).sort((a, b) => a.length - b.length);
  for (const [i, item] of order.entries()) {
    const n = Math.min(item.length, Math.floor(remaining / (order.length - i)));
    sizes[item.i] = n;
    remaining -= n;
  }
  return {
    materials: chosen.map((item, i) => ({ ...item, text: item.text.slice(0, sizes[i]) })),
    shortened: chosen.some((p, i) => p.text.length > sizes[i]),
  };
}
export async function buildDraft(parts: MaterialPart[], useModel: boolean, mission_id?: string) {
  const { materials, shortened } = excerpts(parts);
  const info: string[] = [];
  if (shortened) info.push('材料较长，已分配给各份材料共24000字的整理空间，请核对关键经历。');
  let draft: Draft | undefined;
  if (!materials.length) return { info, draft };
  let rulesOnly = false;
  if (useModel) {
    try {
      draft = await post<Draft>('/api/studio/dossiers/organize', { materials, mission_id });
      rulesOnly = draft.method !== 'model';
      if (!rulesOnly) info.push('这次由模型辅助分了项目和分工，文字都摘自原文，请核对。');
    } catch (error) {
      if (error instanceof HttpError && error.status === 409) throw error;
      rulesOnly = true;
    }
  }
  if (!draft) draft = await post<Draft>('/api/studio/dossiers/draft', { materials, mission_id });
  if (draft.redacted) info.push('已在整理前过滤常见联系方式，请继续检查隐私内容。');
  return { info, draft, rulesOnly };
}
