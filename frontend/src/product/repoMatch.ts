/** 读好的仓库对应档案里的哪个项目。只负责预先选好，用不用来提问由本人点。 */
import type { Project } from './model';

const LINK = /(?<![\w.-])(?:www\.)?(github|gitcode|atomgit|gitee)\.com\/([\w.-]+)\/([\w.-]+)/gi;
/** 平台自己的页面，不是谁的仓库。 */
const PAGES = /^(?:orgs|topics|search|settings|features|explore|trending|marketplace|sponsors|login|about|collections|notifications|apps|users|enterprise|organizations|stars)$/i;
const parts = (text = '') => [...text.matchAll(LINK)].filter(([, , owner]) => !PAGES.test(owner)).map(([, host, owner, name]) =>
  [host.toLowerCase().replace('gitcode', 'atomgit'), owner, name.replace(/[.]+$/, '').replace(/\.git$/i, '')]).filter(([, , name]) => name);
/** 同一个仓库的几种写法认成一个。 */
const keys = (text = '') => parts(text).map((part) => part.join('/').toLowerCase());
/** 材料里写着的公开仓库，按出现的先后。指到某个文件的地址也算这个仓库，已经填过的不重复。 */
export function repoLinks(text: string, known: string[] = []): string[] {
  const seen = new Set(known.flatMap((url) => keys(url)));
  return parts(text).filter((part) => {
    const key = part.join('/').toLowerCase();
    return !seen.has(key) && seen.add(key);
  }).map(([host, owner, name]) => `https://${host}.com/${owner}/${name}`);
}
const plain = (text: string) => text.toLowerCase().replace(/[\s_.-]+/g, '');

type Named = Pick<Project, 'name' | 'contribution' | 'stack' | 'result' | 'quote' | 'repository_url'>;
/** 先认链接，再认名字。对得上的不止一个就不猜。 */
export function matchProject<T extends Named>(projects: T[], url: string): { project: T; why: string } | undefined {
  const [key] = keys(url);
  if (!key) return;
  const only = (rows: T[], why: string) => (rows.length === 1 ? { project: rows[0], why } : undefined);
  const has = (texts: (p: T) => (string | undefined)[]) => projects.filter((p) => texts(p).some((t) => keys(t).includes(key)));
  const saved = has((p) => [p.repository_url, p.name, p.contribution, p.stack, p.result]), quoted = has((p) => [p.quote]);
  if (saved.length || quoted.length) return only(saved, '档案里写了同一个链接') || only(quoted, '简历里写了同一个链接');
  const name = plain(key.split('/')[2]);
  if (name.length < 3) return;
  const same = projects.filter((p) => plain(p.name) === name);
  return only(same.length ? same : projects.filter((p) => plain(p.name).includes(name)), '名字对得上');
}
