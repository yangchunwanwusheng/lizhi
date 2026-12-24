/** 从招聘原文里认出岗位、公司和逐条要求。只摘原文里的字，拿不准就留空，由本人填。 */
const ROLE = /(?:工程师|研究员|架构师|科学家|程序员|设计师|分析师|(?:产品|项目|技术|研发)经理|负责人|实习生|专家|顾问|专员|(?:开发|算法|测试|前端|后端|全栈|运维|客户端)(?:岗|实习)?|(?:engineer|developer|scientist|researcher|architect|intern)s?)$/i;
const ASKS = /负责|参与|熟悉|掌握|了解|理解|具备|精通|能够|能讲|从事|搭建|维护|优化|落地|经验|学历|优先|build|design|develop|experience|knowledge|familiar/i;
const WANTED = /^(?:(?:岗位|工作|职位|任职|招聘|应聘|基本|核心|专业|技术|技能|能力|主要|日常|你的)*(?:职责|内容|描述|要求|资格|条件|任务|说明|技能)|加分项?|优先(?:条件|考虑)?|我们(?:希望|期待|需要)(?:你|的你)?|(?:你将|你会|你需要|你要)(?:做什么|负责|做的事|具备)?|(?:期待|希望)你(?:具备|有)?|responsibilities|requirements|qualifications|job ?description|nice ?to ?have|what ?you(?:'|’)?ll ?do)$/i;
const ABOUT = /^(?:(?:公司|企业|团队|部门|业务|产品)(?:介绍|简介|背景|情况)|关于(?:我们|公司|团队)|我们是谁|福利(?:待遇)?|薪酬福利|(?:工作)?福利|面试流程|联系(?:我们|方式)|投递方式|about ?us|benefits)$/i;
const FACT = /^(?:薪资|薪酬|待遇|工资|月薪|年薪|工作?地点|(?:办公|工作)?(?:地点|地址|城市)|base|工作时间|上班时间|作息|招聘人数|人数|截止(?:时间|日期)?|邮箱|发布时间|职位编号|岗位编号)$/i;
const TECH = /^(?:AI|LLM|RAG|Agent|AIGC|NLP|CV|ML|MLOps|Infra|GPU|Web|iOS|Android|Python|Java|Go|Golang|Rust|PHP|C\+\+|C#|Node(?:\.js)?|React|Vue|Prompt)$/i;
const FIRM = /(?:公司|科技|集团|智能|网络|信息|技术|软件|银行|研究院|实验室|大学|股份|有限|云|在线|互娱|游戏|传媒|教育|医疗|汽车|通信|电子|证券|保险|基金)$/;
const NOT_A_FIRM = /^(?:北京|上海|广州|深圳|杭州|成都|武汉|南京|西安|苏州|天津|重庆|长沙|合肥|厦门|青岛|远程|全国|不限|remote|校招|社招|实习|急招|急聘|热招|诚聘|内推|全职|兼职|招聘|校园招聘|社会招聘|春招|秋招|提前批|本科|硕士|博士|大专|高级|资深|初级|中级)$|(?:部|组|中心|事业群|事业部|方向|线|岗|届)$|\d/i;
const HIRING = /[（(【[](?:[^（()）】\]]*(?:校招|社招|实习|急招|急聘|热招|届|虚构|示例|薪|全职|兼职|外包|驻场|base|\d{3,})[^（()）】\]]*)[）)】\]]/gi;

const plain = (text: string) => text.replace(/^\s*(?:[-•·*●■▪◆]+|[（(]?[\d一二三四五六七八九十]{1,3}[.、．)）])\s*/, '').trim();
const name = (text: string) => text.replace(HIRING, '').replace(/^[：:\s]+|[：:，,。\s]+$/g, '').trim().slice(0, 80);

/** 一行里的几段名字。中文岗位前面常有AI、Python这类前缀，要和后面的字算在一起。 */
function pieces(line: string) {
  const english = !/[一-鿿]/.test(line);
  const words = line.replace(HIRING, ' ').split(english ? /\s{2,}|\s[-–—|@]\s|[|｜·,，]/ : /[\s|｜·,，—–_-]+/).map((w) => w.trim()).filter(Boolean);
  return words.reduce<string[]>((out, word) => {
    if (out.length && TECH.test(out[out.length - 1])) out[out.length - 1] += word;
    else out.push(word);
    return out;
  }, []);
}
function heading(line: string): { role: string; company: string } | undefined {
  if (line.length > 60 || /[。；;]/.test(line)) return;
  const words = pieces(line), at = words.findIndex((w) => ROLE.test(w.replace(/[（(][^（）()]*[）)]$/, '')) && !/^(?:负责|参与|熟悉|掌握|了解|具备|从事|精通|有|能|会)/.test(w));
  if (at < 0) return;
  const before = words.slice(0, at).find((w) => w.length > 1 && w.length <= 20 && !NOT_A_FIRM.test(w) && !TECH.test(w));
  const after = words.slice(at + 1).find((w) => FIRM.test(w) && !NOT_A_FIRM.test(w));
  return { role: name(words[at].replace(/^(?:诚聘|招聘|急招|急聘)[：:]?/, '')), company: name((before || after || '').replace(/(?:诚聘|招聘)$/, '')) };
}

export function posting(raw: string): { role: string; company: string; needs: string[] } {
  let role = '', company = '', part: 'top' | 'wanted' | 'about' = 'top', headed = false;
  const top: string[] = [], needs: string[] = [];
  for (const line of raw.split(/\r?\n/)) {
    let text = plain(line.replace(/[【】#*]+/g, ' '));
    if (!text) continue;
    const [, label = '', rest = ''] = text.match(/^([^：:。；，,]{1,14})[：:]\s*(.*)$/) || [, text.length <= 14 ? text : ''];
    const head = plain(label).replace(/\s+/g, /[一-鿿]/.test(label) ? '' : ' ');
    if (WANTED.test(head)) {
      part = 'wanted';
      headed = true;
      if (!(text = plain(rest))) continue;
    } else if (ABOUT.test(head)) { part = 'about'; continue; }
    else if (rest && /^(?:岗位|职位|招聘(?:岗位|职位)?|应聘(?:岗位|职位)|job ?title|position)(?:名称)?$/i.test(head)) { role ||= name(rest); continue; }
    else if (rest && /^(?:公司|企业|招聘单位|招聘公司|单位|company)(?:名称)?$/i.test(head)) { company ||= name(rest); continue; }
    else if (rest && FACT.test(head)) continue;
    if (part !== 'about') (part === 'top' ? top : needs).push(text);
  }
  const lead = top.filter((line, i) => {
    const found = i < 4 ? heading(line) : undefined;
    if (!found) return ASKS.test(line) || (!headed && (line.length > 14 || /[，。；、]/.test(line)));
    role ||= found.role;
    company ||= found.company;
    return false;
  });
  role ||= name(raw.match(/(?:招聘|诚聘|寻找|在招(?!聘))(?:一名|一位|若干)?([^，。；：:\s]{2,20}?(?:工程师|研究员|架构师|科学家|产品经理|实习生))/)?.[1] || '');
  const items = [...lead, ...needs].flatMap((line) => line.split(/[。；;]+/)).map(plain).filter((line) => line.length > 3);
  return { role, company, needs: [...new Set(items)] };
}
