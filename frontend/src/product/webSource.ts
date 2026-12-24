/** 从网页读来的栏目记下网址，案卷里才写得出处和日期。本人改写过的不再算网页上的话。 */
import type { Dossier } from './model';
import type { Posting } from './materials';

const FIELDS = ['role', 'company', 'jd', 'company_context'] as const;
const LIMITS = { role: 80, company: 80, jd: 1200, company_context: 600 };
const seen = new Map<string, string>();
const key = (field: string, text = '') => field + '\n' + text.trim();

/** 读到一页就记下它能填进哪些栏。检索摘要不是网页原文，不记。 */
export function rememberPage(page: Pick<Posting, 'text' | 'company' | 'role' | 'company_context'> & { kind?: string }, url: string) {
  if (page.kind === 'search' || !/^https?:\/\/\S{1,480}$/.test(url)) return;
  const texts = { role: [page.role], company: [page.company], jd: [page.text], company_context: [page.company_context, page.text] };
  for (const field of FIELDS)
    for (const text of texts[field]) if (text?.trim()) seen.set(key(field, text.slice(0, LIMITS[field])), url);
}
/** 只报这次新读的。以前存过、文字没变的，服务端自己沿用。 */
export function webSources(d: Dossier) {
  return Object.fromEntries(FIELDS.flatMap((field) => {
    const url = d[field]?.trim() && seen.get(key(field, d[field]));
    return url ? [[field, { url }]] : [];
  }));
}
