/** 三种找法。总览、子标签和清单里的来源都从这里取名字，不各写一遍。 */
import { Brain, Gavel, MessageSquareQuote } from 'lucide-vue-next';

export const ways = [
  { page: 'mind', kind: 'code', name: '脑内代码', icon: Brain },
  { page: 'duel', kind: 'claim', name: '当场对质', icon: Gavel },
  { page: 'echo', kind: 'retell', name: '你走之后', icon: MessageSquareQuote },
] as const;
