/** 试看页构建时用它顶替src/api.ts，换法见vite.site.config.ts。请求都在页面里答完，不发到任何服务器。 */
import type { api as Api } from '../api';
import type { Deck } from './engine';
import samples from './samples.json';
import { createServer } from './server';

const decks = import.meta.glob<Deck>('./decks/*.json', { import: 'default' });
const answer = createServer(samples, (name) =>
  decks['./decks/' + name + '.json']().catch(() => {
    throw new Error('这道题没取下来，看看网络，再点一次。');
  }));

export const request = answer as <T>(path: string, init?: RequestInit) => Promise<T>;
/** 共用的文件里会提到它，试看页走不到那些地方。 */
export const api = {} as typeof Api;
