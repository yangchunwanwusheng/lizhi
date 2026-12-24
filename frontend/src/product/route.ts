/**
 * 每个页面一个网址。用井号部分，任何静态服务器都能直接刷新和分享。
 * 页面状态仍由各组件持有，这里只负责网址和浏览器历史两头对齐。
 */
import { reactive } from 'vue';

/** 顶栏“找错位”里的几页。第一页是总览，其余各占一个子标签。 */
export const findPages = ['find', 'mind', 'duel', 'echo', 'gaps'] as const;
export type FindPage = (typeof findPages)[number];
export const pages = ['prepare', 'sample', ...findPages, 'practice', 'history', 'case', 'room', 'report'] as const;
export type Page = (typeof pages)[number];
export const isFind = (page: string): page is FindPage => (findPages as readonly string[]).includes(page);
export type Route = { page: Page; ids: string[] };

export function parse(hash: string): Route {
  const [first, ...ids] = hash.replace(/^#\/?/, '').split('/').filter(Boolean);
  const page = pages.find((p) => p === first);
  return page ? { page, ids: ids.filter((id) => /^[\w.-]{1,80}$/.test(id)) } : { page: 'prepare', ids: [] };
}
export const format = (page: Page, ...ids: (string | undefined)[]) => {
  const end = ids.findIndex((id) => !id);
  return '#/' + [page, ...(end < 0 ? ids : ids.slice(0, end))].join('/');
};

/** 子页面自己打开的那一条：哪次猜测、哪段代码、哪次转述。网址和组件都读它。 */
export const place = reactive<{ mind: string[]; duel: string[]; echo: string[] }>({ mind: [], duel: [], echo: [] });

type Options = {
  /** 浏览器前进后退，或者有人直接改了网址。 */
  visit: (route: Route) => void;
  /** 离开前要不要先问一句。返回undefined表示不用问。 */
  guard: (from: Route, to: Route) => Promise<boolean> | undefined;
};

export function createHistory({ visit, guard }: Options) {
  let index: number = history.state?.lz ?? 0;
  let current = location.hash;
  let undoing: (() => void) | undefined;
  let allowed = false;

  function write(hash: string, replace = false) {
    if (!replace) index++;
    history[replace ? 'replaceState' : 'pushState']({ lz: index }, '', hash);
    current = hash;
  }
  function popped(event: PopStateEvent) {
    const next: number = event.state?.lz ?? index + 1;
    if (event.state?.lz === undefined) history.replaceState({ lz: next }, '');
    if (undoing) {
      const done = undoing;
      undoing = undefined;
      return done();
    }
    const delta = next - index;
    const ask = !allowed && guard(parse(current), parse(location.hash));
    allowed = false;
    if (ask && delta) {
      // 先退回原处，等用户答应了再走。
      undoing = () =>
        void ask.then((leave) => {
          if (!leave) return;
          allowed = true;
          history.go(delta);
        });
      history.go(-delta);
      return;
    }
    index = next;
    current = location.hash;
    visit(parse(current));
  }
  window.addEventListener('popstate', popped);
  return {
    write,
    hash: () => current,
    /** 直接打开深层网址时，在下面垫一页，后退仍留在应用里。 */
    seed(target: string, below?: string) {
      if (history.state?.lz === undefined && below) {
        write(below, true);
        write(target);
      } else write(target, true);
    },
    stop: () => window.removeEventListener('popstate', popped),
  };
}
