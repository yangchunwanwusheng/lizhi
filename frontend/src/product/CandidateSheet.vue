<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue';
import {
  ArrowUp,
  ArrowDown,
  BriefcaseBusiness,
  Check,
  Code2,
  FileText,
  Flag,
  Pencil,
  Plus,
  X,
} from 'lucide-vue-next';
import { project, uid, post, errText, type Dossier, type Project } from './model';
import type { QuickScanResult } from '../api';
import { FOCUS_LIMIT, focusKey, focusList, toggleFocus } from './focus';
import { assign, owns, reassign, sentences, summaryLine, type OpenField } from './scope';
import { sourceHref } from './sourceLinks';
import { posting } from './posting';
import { rememberPage } from './webSource';
import { bindReference, publicUrl, type Posting, type PageResult } from './materials';
const props = defineProps<{
  profile: Dossier;
  scan?: QuickScanResult | null;
  pages: Posting[];
  mission?: string;
  provider?: string | null;
  /** 案卷里停用或撤回了的项目，按名字。 */
  hushed?: Record<string, 'muted' | 'withdrawn'>;
}>();
const emit = defineEmits<{ 'remove-link': [url: string] }>();
const d = props.profile;
const sourceLinks = computed(() => d.links.map(url => ({ url, href: sourceHref(url) })));
const edit = ref(!d.projects.length || d.projects.some((p) => !p.contribution.trim())),
  job = ref(!d.jd);
const sheet = ref<HTMLElement>();
const checkRole = ref(false);
const checkProjects = ref(false);
function validate(section: 'job' | 'projects' | 'all' = 'all') {
  const missingRole = section !== 'projects' && !d.role.trim();
  const missingName = section !== 'job' && d.projects.some((p) => !p.name.trim());
  if (!missingRole && !missingName) return true;
  if (missingRole) checkRole.value = job.value = true;
  if (missingName) checkProjects.value = edit.value = true;
  void nextTick(() => {
    const scope = missingRole ? '.target-sheet' : '.project-sheet';
    sheet.value?.querySelector<HTMLInputElement>(scope + ' input[aria-invalid=true]')?.focus();
  });
  return false;
}
const openFields: [OpenField, string][] = [['unstated', '还没说清是谁做的'], ['shared', '团队一起做的']];
const full = ref('');
function claim(p: Project, from: OpenField, sentence: string, to: 'mine' | 'others') {
  const moved = assign(p, from, sentence, to);
  full.value = moved ? '' : '那一栏写满了，先删短一点再移这句。';
  if (moved && to === 'mine') claimed.value.push({ p, from, line: sentence });
  return moved;
}
// 刚认领的留在眼前，点错了能单条改回去。
const claimed = ref<{ p: Project; from: OpenField; line: string }[]>([]);
const mine = (p: Project) => claimed.value.filter(row => row.p === p && owns(p, row.line));
const open = (p: Project, field: OpenField) => sentences(p[field]).filter(line => !summaryLine(line));
function claimAll(p: Project) {
  for (const line of open(p, 'unstated')) if (!claim(p, 'unstated', line, 'mine')) break;
}
function takeBack(row: { p: Project; from: OpenField; line: string }, to: 'others' | OpenField) {
  full.value = reassign(row.p, row.line, to) ? '' : '那一栏写满了，先删短一点再移这句。';
  if (!full.value) claimed.value = claimed.value.filter(x => x !== row);
}
// 新增的项目常落在屏幕外，滚到眼前并把焦点放进名称框。
async function addProject() {
  edit.value = true;
  d.projects.push(project());
  await nextTick();
  const added = [...(sheet.value?.querySelectorAll<HTMLElement>('.project') || [])].at(-1);
  added?.querySelector<HTMLInputElement>('input')?.focus({ preventScroll: true });
  const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
  added?.scrollIntoView({ block: 'start', behavior: still ? 'auto' : 'smooth' });
}
function needsContribution(p: Project) {
  return !!p.quote?.trim() && !p.contribution.trim();
}
const firstUnconfirmed = computed(() => d.projects.findIndex(needsContribution));
async function focusContribution() {
  edit.value = true;
  await nextTick();
  const box = sheet.value?.querySelector<HTMLTextAreaElement>('.project textarea[aria-describedby]')
    || sheet.value?.querySelector<HTMLTextAreaElement>('.project textarea');
  box?.focus();
}
defineExpose({ validate, firstUnconfirmed, focusContribution });
const url = ref(''),
  busy = ref(false),
  notice = ref('');
const requests = computed(() => posting(d.jd).needs);
const more = ref(false);
const linked = computed(() =>
  requests.value
    .map((line) => {
      const matches = related(line);
      const tags = mentions(line);
      const skills = mentions(d.skills).filter((w) => tags.some((a) => a.i === w.i));
      return { line, matches, skills, rank: matches.length ? 2 : skills.length ? 1 : 0 };
    })
    .sort((a, b) => b.rank - a.rank),
);
const chosen = computed(() => focusList(d.priority));
const picked = (line: string) => chosen.value.includes(focusKey(line));
const filter = ref('');
const specs = computed(() => {
  const word = filter.value.trim().toLowerCase();
  if (word) return linked.value.filter((o) => o.line.toLowerCase().includes(word));
  if (more.value) return linked.value;
  // 收起时保留已选项，取消时不用回长列表里找。
  const selected = linked.value.filter((o) => picked(o.line));
  return [...selected, ...linked.value.filter((o) => !picked(o.line)).slice(0, Math.max(0, 2 - selected.length))];
});
const skills = computed(() =>
  d.skills
    .split(/[，,、·/|；;]+/)
    .map((x) => x.trim())
    .filter(Boolean),
);
const categories = [
  ['故障恢复', '重试', '幂等', '重复投递', '去重', '超时', '消息投递', '可靠性'],
  ['队列', '异步', '消息中间件', 'RabbitMQ', 'Kafka', 'ARQ'],
  ['数据存储', 'PostgreSQL', 'MySQL', '数据库', '事务', 'SQL', '索引'],
  ['缓存', 'Redis', '缓存一致性'],
  ['模型评估', '评测', '召回率', '准确率', '测试集'],
  ['检索', '向量', 'RAG', '知识库', 'Embedding'],
  ['智能体', 'Agent', '工具调用', 'MCP'],
  ['Python', 'FastAPI', 'Django'],
  ['Java', 'Spring'],
  ['Go语言', 'Golang'],
  ['云服务', 'Kubernetes', 'Docker', '容器'],
  ['监控', '观测', '告警', '日志'],
  ['高并发', '吞吐量', '压测', '性能优化', '响应时间'],
  ['前端', 'Vue', 'React', 'TypeScript'],
  ['协作', '跨团队', '沟通', '合作'],
];
function mentions(raw: string) {
  const s = raw.toLowerCase();
  return categories.flatMap((group, i) => {
    const term = group.find((t) => {
      const key = t.toLowerCase();
      return /^[a-z]+$/.test(key) ? new RegExp('(^|[^a-z])' + key + '(?=$|[^a-z])').test(s) : s.includes(key);
    });
    return term ? [{ i, term }] : [];
  });
}
const references = computed(() =>
  d.projects.map((p) => ({ p, words: mentions([p.name, p.contribution, p.stack, p.result].join(' ')) })),
);
// 项目排序后，原文折叠状态和正在编辑的输入框都应跟随原项目。
const projectIds = new WeakMap<Project, number>();
let nextId = 0;
function projectKey(p: Project) {
  if (!projectIds.has(p)) projectIds.set(p, ++nextId);
  return projectIds.get(p);
}
function related(line: string) {
  const tags = mentions(line);
  return references.value.flatMap(({ p, words }) => {
    if (props.hushed?.[p.name]) return [];
    const match = words.filter((w) => tags.some((t) => t.i === w.i));
    return match.length ? [p.name + ' · ' + match.map((w) => w.term).join('、')] : [];
  });
}
function move(i: number, dir: number) {
  d.projects.splice(i + dir, 0, ...d.projects.splice(i, 1));
}
function prefer(line: string) {
  d.priority = toggleFocus(d.priority, line);
}
watch(
  () => d.jd,
  () => {
    const known = new Set(requests.value.map(focusKey));
    const kept = chosen.value.filter((line) => known.has(line)).join('\n');
    if (kept !== (d.priority || '')) d.priority = kept;
  },
);
const candidates = ref<Posting[]>([]);
const search = ref(false);
const hint = computed(() => [d.role.trim(), d.company.trim()].filter(Boolean).join(' '));
let searchId = uid();
watch([url, hint], () => {
  searchId = uid();
  search.value = false;
  candidates.value = [];
  pendingPosting.value = undefined;
});
const pendingPosting = ref<Posting>();
const unread = ref(false);
const jdBox = ref<HTMLTextAreaElement>();
function pasteInstead() {
  unread.value = false;
  jdBox.value?.focus();
}
function usePosting(page: Posting) {
  if (page.kind === 'search') {
    try {
      bindReference(d, page);
      pendingPosting.value = undefined;
      notice.value = '存作参考了，招聘要求没有动。';
      url.value = '';
    } catch (e) { notice.value = errText(e); }
    return;
  }
  rememberPage(page, page.url);
  if (page.company) d.company = page.company;
  if (page.role) d.role = page.role;
  d.jd = page.text.slice(0, 1200);
  // 公司介绍单列，只在本人没填过时带入。
  if (page.company_context && !d.company_context?.trim()) d.company_context = page.company_context.slice(0, 600);
  if (page.url && !d.links.includes(page.url) && d.links.length < 8) d.links.push(page.url);
  pendingPosting.value = undefined;
  notice.value = page.text.length > 1200 ? '已提取前1200字，请保留想练的要求。' : '已提取内容，请核对岗位和职责。';
  url.value = '';
  job.value = true;
}
function fromPage(page: Posting, kind: 'job' | 'company' | 'project') {
  if (page.kind === 'search') { job.value = true; pendingPosting.value = page; return; }
  if (kind === 'job') {
    job.value = true;
    if (d.jd.trim()) {
      pendingPosting.value = page;
      notice.value = '确认后替换当前招聘要求。';
    } else usePosting(page);
  } else if (kind === 'company') {
    job.value = true;
    rememberPage(page, page.url);
    d.company_context = page.text.slice(0, 600);
  } else if (d.projects.length < 8) {
    edit.value = true;
    d.projects.push({ ...project(), name: page.title.slice(0, 100), quote: page.text.slice(0, 300) });
  }
}
watch(url, () => {
  if (url.value || pendingPosting.value) notice.value = '';
  pendingPosting.value = undefined;
});
async function readPosting() {
  if (!url.value || busy.value) return;
  busy.value = true;
  notice.value = '';
  unread.value = false;
  const requested = url.value;
  try {
    const link = new URL(publicUrl(requested));
    const key = searchId;
    const page = await post<PageResult>('/api/studio/dossiers/page', {
      url: link.href, purpose: 'job', hint: hint.value.slice(0, 120), allow_search: search.value,
      mission_id: props.mission, request_id: key,
    });
    if (url.value !== requested || searchId !== key) return;
    if (page.kind === 'list') {
      candidates.value = page.candidates.map(candidate => ({ ...candidate, url: link.href }));
      notice.value = '这个网页里有好几个岗位，先选一个，再看原文对不对。';
      return;
    }
    if (page.kind === 'search') {
      if (!page.links?.length) throw Error('搜到的内容没有出处，没有用它。');
      notice.value = '原网页读不到，找到了一段相关的岗位介绍。';
      pendingPosting.value = { ...page, url: link.href };
      return;
    }
    if (
      (d.jd.trim() && d.jd !== page.text.slice(0, 1200)) ||
      (d.role.trim() && page.role && page.role !== d.role) ||
      (d.company.trim() && page.company && page.company !== d.company)
    ) {
      pendingPosting.value = { ...page, url: link.href };
      notice.value = '已读到新岗位，确认后替换当前要求。';
      return;
    }
    usePosting({ ...page, url: link.href });
  } catch (e) {
    if (url.value === requested) {
      notice.value = errText(e);
      unread.value = true;
    }
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <section ref="sheet" class="lz-stack" aria-label="候选人档案">
    <article class="lz-card target-sheet">
      <div class="lz-split">
        <h2><BriefcaseBusiness />投递目标</h2>
        <button class="lz-link" @click="job = !job || !validate('job')" :aria-expanded="job" :aria-label="job ? '完成编辑投递目标' : undefined">
          <component :is="job ? Check : Pencil" />{{ job ? '完成编辑' : '编辑目标' }}
        </button>
      </div>
      <details v-if="pages.length" class="page-picker">
        <summary>网页材料 · {{ pages.length }}份</summary>
        <article v-for="(page, i) in pages" :key="page.url + i">
          <h3>{{ page.title }} {{ page.kind === 'search' ? '· 检索摘要' : '' }}</h3>
          <pre>{{ page.text }}</pre>
          <button v-if="page.kind === 'search'" class="lz-link" @click="fromPage(page, 'job')">核对参考来源</button>
          <div v-else class="lz-row">
            <button class="lz-link" @click="fromPage(page, 'job')">用作招聘要求</button>
            <button class="lz-link" @click="fromPage(page, 'company')">用作公司背景</button>
            <button class="lz-link" :disabled="d.projects.length >= 8" @click="fromPage(page, 'project')">
              作为项目资料
            </button>
          </div>
        </article>
      </details>
      <div v-if="job" class="lz-fields">
        <label class="wide"
          >招聘链接（选填）
          <div class="linkline">
            <input v-model="url" placeholder="粘贴职位详情页地址" @keydown.enter="readPosting" /><button
              class="lz-secondary"
              :disabled="!url || busy"
              @click="readPosting"
            >
              {{ busy ? '读取中…' : '读取岗位' }}
            </button>
          </div></label
        >
        <label class="wide lz-agree" v-if="provider && hint && url">
          <input type="checkbox" v-model="search" :disabled="busy" />
          直读失败时允许{{ provider }}检索“{{ hint }}”，本次可能计费。只发送上述关键词。
        </label>
        <p v-if="notice" class="wide lz-note" role="status">
          {{ notice }}
          <button v-if="unread" type="button" class="lz-link" @click="pasteInstead">去粘贴正文</button>
        </p>
        <div class="wide lz-row" v-if="candidates.length">
          <button v-for="(item,i) in candidates" :key="i" class="lz-secondary" @click="pendingPosting = item">{{ item.company }} · {{ item.title }}</button>
        </div>
        <aside class="wide" v-if="pendingPosting">
          <strong>{{ pendingPosting.title }}</strong>
          <p style="white-space:pre-wrap;overflow-wrap:anywhere">{{ pendingPosting.text.slice(0, 1200) }}</p>
          <p v-if="pendingPosting.text.length > 1200">仅保留以上1200字。</p>
          <p v-for="link in pendingPosting.links" :key="link.url" style="overflow-wrap:anywhere">{{ link.title }} · {{ link.url }}</p>
          <div class="lz-row">
            <button
              class="lz-secondary"
              @click="
                pendingPosting = undefined;
                notice = '已保留当前岗位。';
              "
            >
              保留当前岗位
            </button>
            <button class="lz-primary" @click="usePosting(pendingPosting)">{{ pendingPosting.kind === 'search' ? '保存为参考' : '确认替换' }}</button>
          </div>
        </aside>
        <label
          >岗位<input
            v-model="d.role"
            aria-label="岗位"
            required
            :aria-invalid="checkRole && !d.role.trim()"
            :aria-describedby="checkRole && !d.role.trim() ? 'missing-role' : undefined"
            maxlength="80"
            list="roles"
            placeholder="例如 后端开发工程师"
          /><datalist
            id="roles"
          >
            <option>AI应用开发工程师</option>
            <option>后端开发工程师</option>
          </datalist><span id="missing-role" v-if="checkRole && !d.role.trim()" class="field-error" role="alert">
            请填写目标岗位。
          </span></label
        >
        <label>公司<input v-model="d.company" maxlength="80" placeholder="选填" /></label>
        <label class="wide"
          >招聘要求<textarea ref="jdBox" v-model="d.jd" maxlength="1200" rows="4" placeholder="每行一条，或直接粘贴职位说明" />
        </label>
        <label class="wide"
          >公司背景（不作个人经历）<textarea v-model="d.company_context" maxlength="600" rows="3" />
        </label>
      </div>
      <div v-else class="job-name">
        <strong>{{ d.role || '请填写目标岗位' }}</strong
        ><span>{{ d.company || '不限公司' }}</span>
      </div>
      <details v-if="d.company_context && !job" class="context">
        <summary>公司背景</summary>
        <p>{{ d.company_context }}</p>
      </details>
      <div v-if="requests.length" class="specs">
        <div class="lz-split">
          <h3>岗位要求与项目</h3>
          <small>共{{ requests.length }}项 · 按用词和你的项目对应</small>
        </div>
        <div v-if="chosen.length" class="chosen" role="group" aria-label="已选练习重点">
          <small>已选{{ chosen.length }}项（最多{{ FOCUS_LIMIT }}项），按点选顺序优先</small>
          <button type="button" v-for="line in chosen" :key="line" class="chip" :aria-label="'取消重点：' + line" @click="prefer(line)">
            <span>{{ line }}</span><X />
          </button>
          <button type="button" class="lz-link" @click="d.priority = ''">清空</button>
        </div>
        <label v-if="requests.length > 4" class="filter">筛选要求<input v-model="filter" type="search" placeholder="输入关键词" /></label>
        <p v-if="filter.trim() && !specs.length" class="lz-note">没有匹配的要求。</p>
        <button
          class="spec"
          v-for="{ line, matches, skills: terms } in specs"
          :key="line"
          :aria-pressed="picked(line)"
          :disabled="!picked(line) && chosen.length >= FOCUS_LIMIT"
          @click="prefer(line)"
        >
          <span class="ref"
            >{{ line }}<small v-if="matches.length">{{ matches.join(' / ') }}</small
            ><small v-else-if="terms.length">技能栏提及 · {{ terms.map((t) => t.term).join('、') }}</small
            ><small class="muted" v-else>没对上你的项目，想练可以设为重点</small></span
          >
          <span class="priority"><Flag />{{ picked(line) ? '本次重点' : '设为重点' }}</span>
        </button>
        <button class="lz-link" v-if="requests.length > 2 && !filter.trim()" :aria-expanded="more" @click="more = !more">
          {{ more ? '收起' : '查看全部' + requests.length + '项要求' }}
        </button>
      </div>
      <p class="lz-note" v-else-if="!job">没有填招聘要求，按岗位和你的经历来准备。</p>
      <details v-for="(source, i) in d.search_references" :key="source.original" class="sources">
        <summary>招聘搜索摘要</summary>
        <p>未能直读 · {{ source.original }}</p>
        <p>{{ source.text }}</p>
        <p v-for="link in source.urls" :key="link"><a :href="link" target="_blank" rel="noopener noreferrer">{{ link }}</a></p>
        <button class="lz-link" @click="d.search_references?.splice(i, 1); if (!d.search_references?.length) d.sources = d.sources.filter(s => s !== '招聘搜索摘要（仅供参考）')">移除参考</button>
      </details>
    </article>
    <article class="lz-card project-sheet">
      <div class="lz-split">
        <h2><FileText />个人经历</h2>
        <button class="lz-link" @click="edit = !edit || !validate('projects')" :aria-expanded="edit" :aria-label="edit ? '完成编辑个人经历' : undefined">
          <component :is="edit ? Check : Pencil" />{{ edit ? '完成编辑' : '修改经历' }}
        </button>
      </div>
      <div v-if="edit" class="lz-fields">
        <label>教育经历<input v-model="d.education" maxlength="250" placeholder="学校、专业与阶段" /></label>
        <label
          >技术方向<input v-model="d.skills" maxlength="400" placeholder="如 Python、数据库、分布式系统"
        /></label>
      </div>
      <div v-else class="skills">
        <span v-if="d.education">{{ d.education }}</span
        ><b v-for="item in skills" :key="item">{{ item }}</b>
      </div>
      <article v-for="(p, i) in d.projects" :key="projectKey(p)" class="project">
        <div v-if="edit">
          <div class="lz-split">
            <h3>项目 {{ i + 1 }}</h3>
            <div class="lz-row">
              <button :disabled="!i" aria-label="上移项目" @click="move(i, -1)"><ArrowUp /></button>
              <button :disabled="i === d.projects.length - 1" aria-label="下移项目" @click="move(i, 1)">
                <ArrowDown />
              </button>
              <button aria-label="移除项目" @click="d.projects.splice(i, 1)"><X /></button>
            </div>
          </div>
          <div class="lz-fields">
            <label>项目名称<input
              v-model="p.name"
              aria-label="项目名称"
              required
              maxlength="100"
              :aria-invalid="checkProjects && !p.name.trim()"
              :aria-describedby="checkProjects && !p.name.trim() ? 'missing-name-' + i : undefined"
            /><span :id="'missing-name-' + i" v-if="checkProjects && !p.name.trim()" class="field-error" role="alert">
              请填写项目名称，或移除这项经历。
            </span></label>
            <label>项目技术栈<input v-model="p.stack" maxlength="250" /></label>
            <label class="wide"
              >你亲自完成了什么？<textarea
                v-model="p.contribution"
                :aria-describedby="needsContribution(p) ? 'contribution-hint-' + i : undefined"
                @input="p.basis = ''"
                maxlength="800"
                rows="3"
                placeholder="仅写你负责的部分，面试官会围绕它提问"
              />
              <span
                v-if="needsContribution(p)"
                :id="'contribution-hint-' + i"
                class="lz-note contribution-hint"
              >对照下方原文，补一句你亲手做的事。</span>
              <span v-else-if="p.basis" class="lz-note contribution-hint">记为你做的，依据：{{ p.basis }}</span>
            </label>
            <label class="wide"
              >结果和依据<input v-model="p.result" maxlength="350" placeholder="例如，重放后依旧只创建一笔订单"
            /></label>
            <label class="wide"
              >这个项目里哪些由别人负责？<textarea
                v-model="p.exclusions"
                maxlength="500"
                rows="2"
                placeholder="只影响这个项目。清空并保存后，之后的提问和复盘不再参考。"
              />
            </label>
          </div>
        </div>
        <template v-else>
          <div class="lz-split">
            <h3><Code2 />{{ p.name }}</h3>
            <small>{{ p.stack }}</small>
          </div>
          <p v-if="hushed?.[p.name]" class="lz-note">{{ hushed[p.name] === 'withdrawn' ? '你已撤回，面试官看不到这个项目。不想留在档案里，点“修改经历”移除。' : '你已停用，面试官先不看这个项目。在“面试官知道什么”里能再打开。' }}</p>
          <dl>
            <dt>个人职责</dt>
            <dd>{{ p.contribution.trim() || '还没确认是不是你做的' }}</dd>
            <template v-if="p.result"
              ><dt>结果自述</dt>
              <dd>{{ p.result }}</dd></template
            >
            <template v-if="p.exclusions"
              ><dt>别人负责</dt>
              <dd>{{ p.exclusions }}</dd></template
            >
          </dl>
        </template>
        <template v-for="[field, title] in openFields" :key="field">
          <div v-if="sentences(p[field]).length" class="unsettled" role="group" :aria-label="p.name + '：' + title">
            <div class="unsettled-head">
              <strong>{{ title }}</strong>
              <button v-if="field === 'unstated' && open(p, field).length > 1" type="button" class="lz-link" @click="claimAll(p)">这几条都是我做的</button>
            </div>
            <ul>
              <li v-for="line in sentences(p[field])" :key="line">
                <span>{{ line }}<small v-if="field === 'unstated' && sentences(p.likely).includes(line)" class="lz-note"> · 像是你做的</small></span>
                <span v-if="!summaryLine(line)" class="choices">
                  <button type="button" class="lz-link" @click="claim(p, field, line, 'mine')">是我做的</button>
                  <button type="button" class="lz-link" @click="claim(p, field, line, 'others')">别人做的</button>
                </span>
              </li>
            </ul>
            <p class="lz-note">{{ field === 'shared' ? '面试官会先问你具体做了哪一步。' : '确认前不会当作你的个人贡献。' }}</p>
            <p v-if="field === 'unstated' && p.hint && sentences(p[field]).some(line => sentences(p.likely).includes(line))" class="lz-note">
              “像是你做的”是模型看了原文里这句话判断的：“{{ p.hint }}”
            </p>
          </div>
        </template>
        <div v-if="mine(p).length" class="unsettled claimed" role="group" :aria-label="p.name + '：刚算作你做的'">
          <strong role="status">这{{ mine(p).length }}条算作你做的</strong>
          <ul>
            <li v-for="row in mine(p)" :key="row.line">
              <span>{{ row.line }}</span>
              <span class="choices">
                <button type="button" class="lz-link" @click="takeBack(row, 'others')">别人做的</button>
                <button type="button" class="lz-link" @click="takeBack(row, row.from)">再想想</button>
              </span>
            </li>
          </ul>
        </div>
        <p v-if="full" class="field-error" role="alert">{{ full }}</p>
        <details v-if="p.quote">
          <summary>核对原文</summary>
          <blockquote>{{ p.quote }}</blockquote>
        </details>
      </article>
      <button
        class="lz-link add-project"
        v-if="d.projects.length < 8"
        @click="addProject"
      >
        <Plus />添加项目
      </button>
      <label class="excluded"
        >适用于所有项目的限制<textarea
          v-model="d.exclusions"
          maxlength="500"
          rows="2"
          placeholder="可留空。只属于某个项目的分工，请写在那个项目里。"
        />
      </label>
      <details v-if="d.sources.length || d.links.length || scan" class="sources">
        <summary>来源与代码依据</summary>
        <p v-for="s in d.sources">{{ s }}</p>
        <p v-for="{ url, href } in sourceLinks" :key="url" class="source-link">
          <a v-if="href" :href="href" target="_blank" rel="noopener noreferrer">{{ url }}</a>
          <span v-else>链接不可用</span>
          <button type="button" class="lz-link" @click="emit('remove-link', url)">移除链接</button>
        </p>
        <p v-if="scan">{{ scan.repository }} · {{ (scan.commit || scan.source_file_sha256)?.slice(0, 8) }}</p>
        <details v-for="hit in scan?.audits.flatMap((a) => a.evidence).slice(0, 5)">
          <summary>{{ hit.path }} · 第{{ hit.line_start }}行起</summary>
          <pre>{{ hit.excerpt }}</pre>
        </details>
      </details>
    </article>
  </section>
</template>

<style scoped>
.source-link { display: flex; align-items: center; gap: 12px; }
.source-link a { min-width: 0; overflow-wrap: anywhere; }
.source-link button { flex: none; }
.lz-link,
summary {
  min-height: 28px;
}
.project .lz-row {
  gap: 4px;
}
.project .lz-row button {
  display: grid;
  place-items: center;
  min-height: 34px;
  min-width: 34px;
  border-radius: 9px;
}
.project .lz-row button:hover:not(:disabled) {
  background: var(--sky);
  color: var(--blue);
}
.field-error {
  font-size: 13px;
  color: var(--lz-error);
}
.lz .lz-card input[aria-invalid='true'] {
  border-color: var(--lz-error);
  scroll-margin-block: 72px;
}
.page-picker,
.context {
  margin-top: 14px;
  font-size: 14px;
  color: var(--sub);
}
.page-picker article {
  padding: 12px 0;
}
.page-picker pre {
  white-space: pre-wrap;
  max-height: 14em;
  overflow: auto;
  background: var(--sky);
  padding: 12px;
  margin: 6px 0;
  border-radius: 12px;
  font: inherit;
}
.page-picker .lz-row {
  flex-wrap: wrap;
}
.project h3,
.job-name strong,
.project dd,
.spec .ref,
.sources {
  min-width: 0;
  overflow-wrap: anywhere;
}
.linkline input {
  min-width: 0;
}

.target-sheet h2 svg,
.project-sheet h2 svg {
  color: var(--blue);
}
.job-name {
  display: flex;
  align-items: baseline;
  gap: 15px;
  flex-wrap: wrap;
  margin: 19px 0;
}
.job-name strong {
  text-wrap: balance;
  font-size: 23px;
  line-height: 1.4;
}
.job-name span,
small {
  font-size: 13px;
  color: var(--sub);
}
.specs,
.sources {
  padding-top: 17px;
  border-top: 1px solid var(--line);
  margin-top: 17px;
}
.specs h3 {
  font-size: 15px;
}
.spec {
  display: flex;
  width: 100%;
  align-items: center;
  justify-content: space-between;
  gap: 15px;
  text-align: left;
  border-radius: 12px;
  border: 1px solid var(--line);
  background: var(--base);
  padding: 12px 14px;
  margin: 11px 0 0;
  font-size: 14px;
}
.spec[aria-pressed='true'] {
  background: var(--sky);
  border-color: var(--lz-choice-border);
}
.ref small {
  display: block;
  color: #177360;
  margin-top: 4px;
  font-weight: 500;
}
.ref small.muted {
  color: #81582f;
}
.spec .priority {
  display: flex;
  align-items: center;
  gap: 5px;
  color: var(--blue);
  white-space: nowrap;
  font-size: 12px;
}
.priority svg.lucide {
  width: 15px;
}
.skills {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  align-items: center;
  margin: 16px 0;
  font-size: 14px;
}
.skills b {
  padding: 3px 9px;
  background: #f2f0f3;
  color: #554e5c;
  font-weight: 550;
  font-size: 12px;
  border-radius: 7px;
}
.project {
  scroll-margin-top: 96px;
  border-top: 1px solid var(--line);
  padding-top: 17px;
  margin-top: 18px;
}
.project dl {
  display: grid;
  grid-template-columns: 72px minmax(0, 1fr);
  gap: 9px;
  font-size: 14px;
  line-height: 1.8;
  margin-top: 16px;
}
.project dt {
  color: var(--sub);
}
.project dd {
  white-space: pre-wrap;
}
.project blockquote {
  padding: 12px 14px;
  margin-top: 7px;
  background: var(--sky);
  border-radius: 12px;
}
.chosen {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 10px;
  margin: 8px 0;
}
.chosen small {
  flex: 1 0 100%;
  color: var(--sub);
}
.chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 100%;
  padding: 4px 10px;
  border-radius: 99px;
  border: 1px solid var(--line);
  background: var(--sky);
  font-size: 13px;
}
.chip span {
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  max-width: 22em;
}
.chip svg {
  width: 14px;
  height: 14px;
  flex: none;
}
.filter {
  display: block;
  margin: 8px 0;
}
.unsettled {
  margin-top: 14px;
  font-size: 14px;
}
.unsettled-head { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: 2px 14px; }
.unsettled ul {
  list-style: none;
  padding: 0;
  margin: 6px 0;
}
.unsettled li {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 12px;
  justify-content: space-between;
  align-items: center;
  padding: 6px 0;
  border-bottom: 1px dashed var(--line);
}
.unsettled li > span:first-child {
  flex: 1 1 240px;
  min-width: 0;
  overflow-wrap: anywhere;
}
.choices {
  display: flex;
  gap: 10px;
}
.excluded,
.add-project {
  margin-top: 18px;
}
.linkline {
  display: flex;
  gap: 9px;
}
@media (max-width: 540px) {
  .spec {
    align-items: start;
    flex-direction: column;
    gap: 6px;
  }
  .job-name {
    margin: 15px 0;
    gap: 7px;
  }
  .project dl {
    grid-template-columns: 1fr;
    gap: 6px;
  }
  .lz h2 {
    font-size: 18px;
  }
}
</style>
