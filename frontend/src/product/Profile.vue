<script setup lang="ts">
import { computed, nextTick, ref, shallowRef, watch } from 'vue';
import {
  Gavel,
  ArrowRight,
  ArrowLeft,
  Check,
  Clock3,
  ChevronDown,
  FileText,
  Link2,
  LoaderCircle,
  Mic,
  Video,
  MessageSquareText,
  PenLine,
  ArrowUp,
  Brain, MessageSquareQuote, MessagesSquare,
  Play,
  ShieldCheck,
  X,
} from 'lucide-vue-next';
import ReadingView from './ReadingView.vue';
import { mergeSourceLinks, readablePages, sourceHref } from './sourceLinks';
import { posting } from './posting';
import { heldTyped, keepTyped } from './unsaved';
import { repoLinks } from './repoMatch';
import CandidateSheet from './CandidateSheet.vue';
import { casefile, hushedProjects } from './casefile';
import RepositoryShelf from './RepositoryShelf.vue';
import { rememberPage } from './webSource';
import MaterialLibrary from './MaterialLibrary.vue';
import DeviceCheck from './DeviceCheck.vue';
import './welcome.css';
import AgendaEditor from './AgendaEditor.vue';
import CoachPlan from './CoachPlan.vue';
import HowItGoes from './HowItGoes.vue';
import { buildDraft, publicLinks, type Draft, type PageResult, type Posting, type MaterialPart } from './materials';
import {
  api, request,
  type InterviewMode,
  type LiveFormat,
  type ConfirmedPlan,
  type TryoutNotice,
  type InterviewContext,
  type Rehearsal,
  type SessionReading,
  type QuickScanResult,
} from '../api';
import { empty, project, errText, post, uid, sample, scanProject, type Dossier, type Index, type Path } from './model';
const props = defineProps<{
  profile: Dossier;
  workflow?: string;
  rehearsal?: Rehearsal;
  ensure: () => Promise<string>;
  known: boolean;
  recovered?: boolean;
  savedAt: string;
  initialScan?: QuickScanResult | null;
  info: Index;
  busy: boolean;
  guest: boolean;
  currentId: string;
}>();
const emit = defineEmits<{
  start: [c: { plan: ConfirmedPlan; mode: InterviewMode; record: boolean }];
  copy: [];
  save: [];
  login: [];
  preparing: [active: boolean];
  regular: [];
  withdraw: [id: string];
  watch: [];
  mind: [];
  duel: [];
  echo: [];
  case: [];
  fresh: [];
  detach: [];
}>();
const d = props.profile;
// 示例和已保存的档案不碰本人打了一半的字。
const typed = props.known || d.example ? undefined : heldTyped();
const review = ref(props.known || props.recovered || !!typed?.review),
  text = ref(typed?.text || ''),
  links = ref(typed?.links || ''),
  files = ref<File[]>([]),
  chooser = ref<HTMLInputElement>();
watch([text, links, review], () => {
  if (!props.known && !d.example) keepTyped({ text: text.value, links: links.value, review: review.value });
});
const reviewTitle = ref<HTMLElement>();
const sampleDialog = ref<HTMLDialogElement>();
const sampleReading = ref<SessionReading>();
async function readSample() {
  issue.value = '';
  try {
    sampleReading.value ||= await request<SessionReading>('/api/studio/reading-example');
    sampleDialog.value?.showModal();
  } catch (e) { issue.value = errText(e); }
}
// 只在材料页进入确认页这次切换定位标题，不干扰用户在档案内编辑或调配时长。
watch(review, (ready) => {
  if (!ready || !reviewTitle.value) return;
  reviewTitle.value.focus({ preventScroll: true });
  window.scrollTo({ top: 0, behavior: 'instant' });
}, { flush: 'post' });
const pages = ref<Posting[]>([]);
let personal: { profile: Dossier; scan?: QuickScanResult; pages: Posting[] } | undefined;
let preparedInputs = '';
let preparedNote = '';
let preparedSources: string[] = [];
let pageTitles = new Map<string, string>();
let preparedIds: string[] = [];
let preparedCode = '';
watch(() => d.projects.map(item => [item.id, item.name, item.contribution, item.result, item.stack]), () => {
  if (!d.example) return;
  const demo = sample();
  const original = demo.projects[0];
  const current = d.projects.find(item => item.quote === original.quote);
  if (current && d.projects.every(item => item === current || (!item.name && !item.contribution)) &&
      ['name', 'contribution', 'result', 'stack'].every(key => current[key as keyof typeof current] === original[key as keyof typeof current])) return;
  // 新增、移除或改写示例须同时丢弃示例归因，重排不改变项目身份。
  // 改出来的是本人的材料，另开一个投递，示例和它的练习记录留在原处。
  emit('detach');
  void props.ensure().catch(e => { issue.value = note.value = errText(e); });
  d.example = false;
  d.material_ids = [];
  detachScan();
  d.sources = d.sources.filter(name => name !== '砺知示例 · 订单智能体');
  for (const key of ['company', 'education', 'skills', 'jd'] as const)
    if (d[key] === demo[key]) d[key] = '';
  if (current) {
    if (current.name === original.name) current.name = '我的项目';
    current.id = uid();
    for (const key of ['quote', 'stack', 'result', 'contribution'] as const)
      if (current[key] === original[key]) current[key] = '';
  }
  note.value = '已移除示例源码、示例公司和未修改的经历。请核对项目名称、岗位与个人分工。';
}, { flush: 'post' });
const replacement = ref<Draft>();
// 请求了模型却只拿到规则结果时记下原材料，让本人知道并能重试。
const rulesOnly = ref<{ parts: MaterialPart[]; mission?: string; failedAgain?: boolean }>();
const retrying = ref(false);
async function retryModel() {
  const last = rulesOnly.value;
  if (!last) return;
  retrying.value = true;
  try {
    const result = await buildDraft(last.parts, true, last.mission);
    if (rulesOnly.value !== last) return;
    if (result.rulesOnly || !result.draft) rulesOnly.value = { ...last, failedAgain: true };
    else {
      rulesOnly.value = undefined;
      replacement.value = result.draft;
      note.value = '模型整理好了。展开“查看新提取内容”比较后再决定是否替换。';
    }
  } catch (e) {
    issue.value = errText(e);
  } finally {
    retrying.value = false;
  }
}
const choices = ref<Draft['conflicts']>({});
const fieldNames = { role: '岗位', company: '公司', education: '教育经历', skills: '技能' };
/** 示例单独占一个投递。离开它时连同投递一起放下，之后的材料不会并进去。 */
function reset(next?: Dossier) {
  for (const key of Object.keys(d)) delete d[key as keyof Dossier];
  Object.assign(d, empty(), next);
  rulesOnly.value = undefined;
}
function freshTarget() {
  const unsaved = props.savedAt === '有未保存的修改' || (!props.known && !d.example && d.projects.length > 0);
  if (unsaved && !window.confirm('这份档案还有没保存的修改，现在换掉会丢。继续吗？')) return;
  emit('fresh');
}
function backToMaterials() {
  if (d.example || d.sources.includes('砺知示例 · 订单智能体')) {
    emit('detach');
    preparedInputs = '';
    preparedNote = '';
    preparedSources = [];
    pageTitles.clear();
    preparedIds = [];
    preparedCode = '';
    reset(personal?.profile);
    scan.value = personal?.scan;
    pages.value = personal?.pages || [];
    personal = undefined;
  }
  selectedPlan.value = undefined;
  review.value = false;
}
const shelf = ref<InstanceType<typeof RepositoryShelf>>();
function detachScan() {
  d.scan_id = null;
  scan.value = undefined;
  selectedPlan.value = undefined;
  preparedCode = '';
}
function useExtraction(draft: Draft) {
  d.projects = draft.projects.map(p => ({ ...p, id: uid() }));
  d.exclusions = draft.exclusions;
  d.skills = draft.skills;
  d.education = draft.education;
  replacement.value = undefined;
}
const added = computed(() =>
  (replacement.value?.projects || []).filter(p => !d.projects.some(old => old.name === p.name)));
function addExtraction() {
  d.projects.push(...added.value.slice(0, 8 - d.projects.length).map(p => ({ ...p, id: uid() })));
  replacement.value = undefined;
}
function detachRepository(link: string) {
  const matches = (url?: string) => url && repo(url).replace(/\/$/, '') === repo(link).replace(/\/$/, '');
  let detached = matches(scan.value?.repo_url);
  for (const p of d.projects) {
    if (!p.repository_scan || !matches(p.repository_url)) continue;
    if (p.repository_scan === d.scan_id) detached = true;
    p.repository_scan = null;
    delete p.repository_url;
  }
  if (detached) detachScan();
  selectedPlan.value = undefined;
}
function removeSavedLink(link: string) {
  d.links = d.links.filter(value => value !== link);
  preparedInputs = '';
  pages.value = pages.value.filter(page => page.url !== link);
  const title = pageTitles.get(link);
  pageTitles.delete(link);
  if (title && ![...pageTitles.values()].includes(title)) d.sources = d.sources.filter(name => name !== title);
  d.search_references = d.search_references?.filter(item => item.original !== link && !item.urls.includes(link));
  if (!d.search_references?.length) d.sources = d.sources.filter(name => name !== '招聘搜索摘要（仅供参考）');
  if (pattern.test(link)) detachRepository(link);
  if (links.value) links.value = links.value.split(/\s+/).filter(value => value !== link && sourceHref(value) !== link).join('\n');
}

const status = ref(''),
  issue = ref(''),
  note = ref(''),
  drag = ref(false),
  // 刷新后接着写的，写过的内容直接摊开，不藏在“展开更多”后面。
  advanced = ref(!props.known && !d.example && !!(d.role || d.company || d.jd || text.value));
const scan = shallowRef<QuickScanResult | undefined>(
  props.initialScan?.scan_id === d.scan_id ? props.initialScan || undefined : undefined,
);
const kinds = ref<Record<string, 'project' | 'jd' | 'company' | 'resume'>>({});
const uploadIds = new WeakMap<File, { kind: string; id: string }>();
function uploadId(file: File, kind: string) {
  const prev = uploadIds.get(file);
  if (prev && prev.kind === kind) return prev.id;
  const id = uid();
  uploadIds.set(file, { kind, id });
  return id;
}
function leaveDrop(event: DragEvent) {
  if (event.currentTarget instanceof HTMLElement && event.relatedTarget instanceof Node &&
      event.currentTarget.contains(event.relatedTarget)) return;
  drag.value = false;
}
function dropFile(i: number) {
  if (/\.py$/i.test(files.value[i].name)) examples.value = '';
  issue.value = '';
  delete kinds.value[files.value[i].name];
  files.value.splice(i, 1);
}
const pace = ref<Path>(props.rehearsal ? 'challenge' : 'full'),
  minutes = ref(45),
  mode = ref<InterviewMode>('text'),
  round = ref<LiveFormat['round']>('technical'),
  practice = ref<LiveFormat['practice']>('auto');
const focus = ref<LiveFormat['focus']>('balanced');
const selectedPlan = ref<ConfirmedPlan>();
const tryout = ref<TryoutNotice>();
const context = ref<InterviewContext | undefined>(props.rehearsal?.branch ? { mode: 'branch' } : undefined);
const planBox = ref<HTMLElement>();
const sheet = ref<InstanceType<typeof CandidateSheet>>();
const canChoosePractice = computed(
  () => pace.value === 'full' || (pace.value === 'sprint' && round.value !== 'hr'),
);
const format = computed<LiveFormat>(() => ({
  kind: pace.value,
  focus: pace.value === 'full' ? focus.value : 'balanced',
  practice: canChoosePractice.value ? practice.value : 'auto',
  round: pace.value === 'sprint' ? round.value : 'technical',
}));
const recording = ref(false),
  consent = ref(false),
  org = ref(false);
const examples = ref('');
const batchKey = ref('');
const publicName = ref('');
type RepoCandidate = { name: string; owner: string; language: string; url: string; description: string };
const candidates = ref<RepoCandidate[]>([]);
const querying = ref(false);
async function searchNames() {
  if (!publicName.value.trim() || querying.value) return;
  const name = publicName.value.trim();
  querying.value = true;
  candidates.value = [];
  issue.value = '';
  try {
    await props.ensure();
    const rows = await request<RepoCandidate[]>('/api/studio/repositories/search/public?name=' + encodeURIComponent(name));
    if (name === publicName.value.trim()) {
      candidates.value = rows;
      if (!rows.length) issue.value = '未找到同名公开仓库，可以直接粘贴地址或添加脱敏代码。';
    }
  } catch (e) { issue.value = errText(e); }
  finally { querying.value = false; }
}
function addCandidate(candidate: RepoCandidate) {
  try {
    links.value = publicLinks([links.value, candidate.url].join('\n')).join('\n');
    candidates.value = [];
    publicName.value = '';
  } catch (e) { issue.value = errText(e); }
}
function chooseScan(item: QuickScanResult) {
  const preferred = d.projects.find(p => p.contribution.trim()) || d.projects[0];
  d.scan_id = preferred?.repository_scan || null;
  if (d.scan_id === item.scan_id) scan.value = item;
  else if (scan.value?.scan_id !== d.scan_id) scan.value = undefined;
}

const hasCode = computed(() => files.value.some((f) => /\.py$/i.test(f.name)));
watch([text, links, files, kinds], () => {
  org.value = false;
}, { deep: true });
watch([links, examples], () => {
  issue.value = '';
});
watch(mode, (next) => {
  if (next !== 'video') recording.value = false;
  if (next === 'text') consent.value = false;
});
// 没有确认过分工也没有本人源码时，快问只能问岗位基础，名字要跟着改。
const paths = computed(() => [
  ['challenge', '3分钟', d.projects.some(p => p.contribution.trim()) || (scan.value && !d.example) ? '项目快问' : '岗位快问'],
  ['sprint', '15分钟', '单轮专项'],
  ['full', '完整面试', '一面 · 二面 · HR'],
] as const);
function fixProjects() {
  if (!d.projects.length) d.projects.push(project());
  void nextTick(() => sheet.value?.focusContribution());
}
const modes = [
  { id: 'text', title: '文字', icon: MessageSquareText },
  { id: 'voice', title: '语音', icon: Mic },
  { id: 'video', title: '视频', icon: Video },
] as const;
const duration = computed(() => (pace.value === 'challenge' ? 3 : pace.value === 'sprint' ? 15 : minutes.value));
const waitingForService = computed(() => ['starting', 'slow', 'unavailable'].includes(props.workflow || ''));
const blocked = computed(() => props.busy || !!status.value);
function add(list: FileList | null | undefined) {
  if (blocked.value) return;
  issue.value = '';
  for (const f of Array.from(list || [])) {
    if (files.value.length >= 8) {
      issue.value = '一次最多选择8个文件，请移除不需要的材料。';
      break;
    }
    if (files.value.some((file) => file.name === f.name)) {
      issue.value = '已选择同名文件。请先移除旧文件，或分别命名后再添加。';
      continue;
    }
    if (!/\.(docx|pdf|txt|md|py)$/i.test(f.name) || f.size > 20 * 1024 * 1024) {
      issue.value = '请选择20MB以内的简历、文档或Python源码。';
      continue;
    }
    if (/\.py$/i.test(f.name) && (f.size > 65536 || hasCode.value)) {
      issue.value = f.size > 65536
        ? 'Python源码不能超过64KiB，请只保留要核对的函数和样例。'
        : '单次可核对一份Python源码，请先移除旧文件再更换。';
      continue;
    }
    files.value.push(f);
    kinds.value[f.name] = /岗位|招聘|职位|\bjd\b/i.test(f.name)
      ? 'jd'
      : /公司|企业/.test(f.name)
        ? 'company'
        : /项目|作品/.test(f.name)
          ? 'project'
          : 'resume';
  }
  if (chooser.value) chooser.value.value = '';
}
const pattern = /^https:\/\/(github\.com|gitcode\.com|atomgit\.com|gitee\.com)\/[\w.-]+\/[\w.-]+\/?$/i;
const repo = (url: string) => url.replace('gitcode.com/', 'atomgit.com/').replace(/\.git\/?$/, '');
async function prepare(demo = false) {
  if (blocked.value) return;
  emit('preparing', true);
  status.value = '正在建立本场档案';
  issue.value = '';
  note.value = '';
  try {
    const validated = demo ? [] : publicLinks(links.value);
    const local = files.value.find((f) => /\.py$/i.test(f.name));
    const checks = examples.value
      .trim()
      .split(/\r?\n/)
      .map((l) => l.trim())
      .filter(Boolean);
    if (!demo && local && (checks.length > 4 || checks.some((c) => !c.startsWith('assert '))))
      throw Error('请填写1到4行assert样例，或留空。');
    // 已保存的投递留在原处，只有还没保存的草稿在离开示例时放回来。
    const draft: Dossier | undefined = demo && !props.known ? JSON.parse(JSON.stringify(d)) : undefined;
    if (demo) emit('detach');
    const id = await props.ensure();
    if (demo) {
      const demoProfile = sample();
      status.value = '正在核对示例源码';
      const exampleScan = await scanProject(id, demoProfile, true, '');
      personal = draft && { profile: draft, scan: scan.value, pages: pages.value };
      pages.value = [];
      replacement.value = undefined;
      choices.value = {};
      scan.value = exampleScan;
      reset(demoProfile);
      review.value = true;
      return;
    }
    const codeKey = local ? uploadId(local, 'python') + ':' + JSON.stringify(checks) : validated.find(l => pattern.test(l)) || '';
    const inputs = JSON.stringify([text.value, validated, files.value.map(f => [uploadId(f, kinds.value[f.name]), kinds.value[f.name]]), checks]);
    if (inputs === preparedInputs && !org.value && (!codeKey || ((!local || d.scan_id) && codeKey === preparedCode))) {
      note.value = preparedNote;
      review.value = true;
      return;
    }
    if (codeKey !== preparedCode && (codeKey || preparedCode)) detachScan();
    const parts: MaterialPart[] = [];
    const sources: string[] = [];
    const materialIds: string[] = [];
    const written: string[] = [];
    if (text.value.trim()) {
      parts.push({ kind: 'project', text: text.value.trim() });
      sources.push('手动输入的经历');
      written.push(text.value);
    }
    for (const f of files.value) {
      if (f === local) continue;
      status.value = '正在解析 ' + f.name;
      const category = kinds.value[f.name] || 'resume';
      const data = await api.uploadPrepMaterial(id, f, f.name, category, uploadId(f, category));
      const doc = data.materials.find(m => m.id === data.uploaded_id && m.category === category);
      if (!doc?.text) throw new Error(f.name + ' 没有可解析的正文。可粘贴文字或换一份文件。');
      parts.push({ kind: category, text: doc.text, material_id: doc.id });
      sources.push(f.name);
      materialIds.push(doc.id);
      if (['resume', 'project'].includes(category)) written.push(doc.text, ...(doc.links || []));
      if (doc.warnings?.length) note.value += f.name + ' 有内容未完整读取，请核对。';
    }
    // 简历里写着的公开仓库不用再贴一遍，直接去读。用不用来提问仍由本人点。
    const room = 8 - new Set([...d.links.filter(link => !preparedSources.includes(link)), ...validated]).size;
    const found = repoLinks(written.join('\n'), validated).slice(0, Math.max(0, Math.min(4, room)));
    const submitted = [...validated, ...found];
    for (const link of preparedSources) {
      if (pattern.test(link) && !submitted.includes(link)) detachRepository(link);
    }
    const urls = submitted.filter((l) => pattern.test(l));
    pages.value = [];
    const notes: string[] = [];
    const titles = new Map<string, string>();
    const otherSources = new Set([...d.sources.filter(name => !preparedSources.includes(name)), ...sources]);
    const sites = validated.filter((l) => !pattern.test(l));
    if (sites.length) status.value = '正在读取公开网页';
    for (let start = 0; start < sites.length; start += 3) {
      const batch = sites.slice(start, start + 3);
      const results = await Promise.allSettled(
        batch.map((url) =>
          post<PageResult>('/api/studio/dossiers/page', { url, purpose: 'page' }),
        ),
      );
      for (const [i, r] of results.entries()) {
        const url = batch[i];
        const entries = r.status === 'fulfilled' ? readablePages(r.value, url) : [];
        if (!entries.length) {
          const reason = r.status === 'rejected' && r.reason instanceof Error ? r.reason.message : '未获得可用内容。';
          notes.push(new URL(url).hostname + ' 未能读取：' + reason + (reason.includes('粘贴') ? '' : ' 可手动粘贴关键段落。'));
          continue;
        }
        pages.value.push(...entries);
        if (r.status === 'fulfilled' && r.value.kind === 'list') {
          notes.push('同一页面有多个职位，请在网页材料中选择。');
          continue;
        }
        const page = entries[0];
        if (page.kind === 'search') {
          notes.push('检索摘要仅供参考，未用作招聘原文。');
          continue;
        }
        rememberPage(page, url);
        d.role ||= page.role || '';
        d.company ||= page.company || '';
        if (page.kind === 'jd') parts.push({ kind: 'jd', text: page.text });
        // 未知网页只供核对。由本人决定它是项目、公司背景还是招聘要求。
        if (!otherSources.has(page.title)) titles.set(url, page.title);
        if (page.kind !== 'jd') notes.push('已读取' + new URL(url).hostname + '，可在网页材料里选择用途。');
        if (page.kind === 'jd' && page.text.length > 1200)
          notes.push('职位正文较长，先保留前1200字。可从网页材料里选择更相关的部分。');
      }
    }
    const { links: nextLinks, current } = mergeSourceLinks(d.links, preparedSources, submitted, urls, pages.value);
    const nextSources = [...new Set([...otherSources, ...titles.values()])];
    if (nextLinks.length > 8 || nextSources.length > 16) throw Error('档案来源已满，请先移除不用的材料。');
    d.links = nextLinks;
    d.sources = nextSources;
    d.material_ids = [...new Set([...(d.material_ids || []).filter(key => !preparedIds.includes(key)), ...materialIds])];
    preparedIds = materialIds;
    pageTitles = titles;
    preparedSources = [...current, ...sources, ...titles.values()];
    replacement.value = undefined;
    rulesOnly.value = undefined;
    if (parts.length) {
      const useModel = org.value && props.info.organize;
      if (org.value && !useModel) notes.push('没有连接模型，先照原文里的小标题整理。');
      status.value = useModel ? '正在整理项目和经历' : '正在按材料类别提取经历';
      const organized = await buildDraft(parts, useModel, id);
      notes.push(...organized.info);
      if (organized.rulesOnly) rulesOnly.value = { parts, mission: id };
      const summary = organized.draft;
      if (summary) {
        d.role ||= summary.role;
        d.company ||= summary.company;
        d.jd ||= summary.jd;
        d.company_context ||= summary.company_context;
        choices.value = summary.conflicts || {};
        if (summary.projects.length && d.projects.length) {
          replacement.value = summary;
          notes.push('你核对过的经历没有动。新整理出来的可以展开比一比。');
        } else if (parts.some(part => ['resume', 'project'].includes(part.kind))) {
          useExtraction(summary);
        }
        if (new Set(d.projects.map(p => p.name)).size < d.projects.length)
          notes.push('有同名的项目，先分开放着。要是同一个，在“修改经历”里去掉一个。');
      }
    }
    if (!d.projects.length && (urls[0] || local)) {
      d.projects.push({ ...project(), name: local?.name || urls[0].split('/').filter(Boolean).at(-1) || '项目经历' });
    }
    const wanted = posting(d.jd);
    const taken = [!d.role && !choices.value?.role && wanted.role && '岗位', !d.company && !choices.value?.company && wanted.company && '公司'].filter(Boolean);
    if (taken.includes('岗位')) d.role = wanted.role;
    if (taken.includes('公司')) d.company = wanted.company;
    if (taken.length) notes.push(taken.join('和') + '是从招聘信息里认出来的，请核对。');
    if (!d.role && !choices.value?.role) {
      d.role = 'AI应用开发工程师';
      notes.push('未指定岗位，暂按AI应用开发工程师准备，可以修改。');
    }
    if (!parts.length && !urls.length && !local && !d.jd && !d.company) {
      notes.push('这次先按岗位问。加一段你亲手做的项目，会问得更具体。');
    }
    note.value += notes.join(' ');
    if (urls.length) {
      const key = uid();
      preparedCode = codeKey;
      try {
        for (const p of d.projects) p.id ||= uid();
        const claim = (d.projects.map(p => p.contribution || p.name).join('\n') + '\n核对项目实现').slice(0, 8000);
        await post('/api/studio/repositories/' + id + '/prepare', { request_id: key, urls: urls.map(repo), claim, material_ids: d.material_ids });
        batchKey.value = key;
        if (found.length) note.value += ' 材料里写了公开仓库' + found.map(link => link.split('/').slice(-2).join('/')).join('、') + '，读到哪一步看“项目源码”那一栏。';
      } catch (e) {
        note.value += ' 仓库登记未完成。' + errText(e);
      }
    }
    if (local) {
      status.value = '正在核对项目实现';
      try {
        detachScan();
        scan.value = await scanProject(id, d, false, local ? '' : repo(urls[0]), local, checks);
        preparedCode = codeKey;
        if (local && scan.value?.counterfactual_probes[0]?.mutation_type === 'project_example') {
          note.value += ' 已识别可独立运行的函数和样例。源码推演时可以先预测再核对。';
        } else if (local && checks.length) {
          note.value += ' 这些样例未能绑定到独立函数。请核对函数名、参数和预期返回值，目前仅保留可用题面。';
        }
        if (local) d.sources = [...new Set([...d.sources, local.name])].slice(0, 16);

      } catch (e) {
        note.value += '源码暂未核对。' + errText(e) + ' 可以先用项目说明练习。';
      }
    }
    preparedNote = note.value;
    preparedInputs = inputs;
    review.value = true;
  } catch (e) {
    issue.value = errText(e);
  } finally {
    status.value = '';
    emit('preparing', false);
  }
}
type Correction = { id: string; name: string; duty: string; ownership: 'confirmed' | 'teammate' | 'excluded' };
const corrections = ref<Correction[]>([]);
watch(() => props.known && !d.example && props.currentId, async (mission) => {
  corrections.value = mission
    ? await request<Correction[]>('/api/studio/dossier-corrections/' + mission).catch(() => [])
    : [];
}, { immediate: true });
/** 案卷里停用、撤回了的项目，档案里还留着原文，要写明面试官看不到，也不让选来优先聊。 */
const hushed = ref<ReturnType<typeof hushedProjects>>({});
watch(() => props.known && !d.example && props.currentId, async (mission) => {
  hushed.value = {};
  const found = mission ? await casefile.read(mission).then((all) => hushedProjects(all.groups)).catch(() => ({})) : {};
  if (mission === (props.known && !d.example && props.currentId)) hushed.value = found;
}, { immediate: true });
function applyCorrection(item: Correction) {
  const target = d.projects.find(p => p.id === item.id);
  if (!target) return;
  if (item.ownership !== 'confirmed')
    target.exclusions = [...new Set([target.exclusions, target.contribution].flatMap((said) => (said || '').split('；')).map((said) => said.trim()).filter(Boolean))].join('；').slice(0, 500);
  target.contribution = item.duty;
  target.result = target.basis = '';
  target.repository_scan = null;
  delete target.repository_url;
  detachScan();
  corrections.value = corrections.value.filter(other => other !== item);
  emit('save');
}
function begin() {
  if (!selectedPlan.value || waitingForService.value) return;
  if (blocked.value || !sheet.value?.validate()) return;
  emit('start', {
    plan: selectedPlan.value,
    mode: mode.value,
    record: recording.value && mode.value === 'video',
  });
}
</script>
<template>
  <main v-if="!review" class="lz-start">
    <section class="lz-welcome">
      <div class="lychee-art" aria-hidden="true">
        <img src="/lychee-glass.webp" fetchpriority="high" alt="" width="1254" height="1254" />
      </div>
      <div class="welcome-copy">
        <h1>面试前，先戳破<em>你以为。</em></h1>
        <p>说错了自己的代码，<span>它真跑一遍，让你自己找到那一行。</span><br />听不懂能反问，<span>答不上就给提示。</span></p>
      </div>
      <div class="demo-more">
        <button class="demo-entry" :disabled="blocked" @click="prepare(true)"><Play aria-hidden="true" />用示例项目体验</button>
        <button class="lz-link preview-report" @click="emit('watch')"><MessagesSquare />看一场完整的面试</button>
        <button class="lz-link preview-report" @click="readSample"><FileText />先看一份复盘示例</button>
      </div>
      <p class="demo-lead">还没准备好？先花一分钟验一件事</p>
      <div class="demo-entries">
        <button class="demo-entry quiz" :disabled="blocked" @click="emit('mind')">
          <Brain aria-hidden="true" /><small>你以为代码这样跑</small><span>60秒猜一段代码</span>
        </button>
        <button class="demo-entry quiz" :disabled="blocked" @click="emit('duel')">
          <Gavel aria-hidden="true" /><small>你以为这句话站得住</small><span>听面试官说错一句</span>
        </button>
        <button class="demo-entry quiz" :disabled="blocked" @click="emit('echo')">
          <MessageSquareQuote aria-hidden="true" /><small>你以为他们听懂了</small><span>听别人怎么转述你</span>
        </button>
      </div>
      <dialog class="brief-preview" ref="sampleDialog" aria-label="复盘示例">
        <div class="lz-card">
          <form class="lz-split" method="dialog"><strong>合成示例 · 不保存为个人经历</strong><button class="lz-secondary">关闭</button></form>
          <ReadingView v-if="sampleReading" :reading="sampleReading" sample />
        </div>
      </dialog>
    </section>
    <div class="material-panel">
      <div class="lz-card lz-intake" :inert="!!status" :aria-busy="!!status">
        <h2>准备面试材料</h2>
        <p v-if="known && !d.example" class="intake-hint adding">
          正在给「{{ d.company || d.projects[0]?.name || d.role }}」这份投递补材料。
          <button class="lz-link" :disabled="blocked" @click="freshTarget">换一份材料或新建投递</button>
        </p>
        <p v-else class="intake-hint">添加简历或项目，也可以只填意向岗位。</p>
        <input
          type="file"
          accept=".pdf,.txt,.md,.docx,.py"
          multiple
          ref="chooser"
          hidden
          @change="add(($event.target as HTMLInputElement).files)"
        />
        <button
          :disabled="blocked"
          class="lz-drop"
          :class="{ drag }"
          @dragover.prevent="drag = true"
          @dragleave="leaveDrop"
          @drop.prevent="
            drag = false;
            add($event.dataTransfer?.files);
          "
          @click="chooser?.click()"
        >
          <span class="folder-art" aria-hidden="true"><i></i><span><ArrowUp /></span></span>
          <strong>{{ drag ? '松开即可添加' : files.length ? '继续添加材料' : '上传简历或项目文档' }}</strong>
          <span>拖放或点击选择 · PDF、DOCX、TXT、MD、Python</span>
          <small>最多8份，每份20MB以内 · Python限1份、64KiB</small>
        </button>
        <details v-if="known && (d.sources.length || d.links.length || d.scan_id)">
          <summary>沿用已保存的材料 · {{ d.sources.length + d.links.length }}项</summary>
          <p class="lz-note">不重新选文件就沿用原来的。要换文件，重新添加就行。</p>
          <p v-for="name in d.sources" :key="name">{{ name }}</p>
          <p v-for="link in d.links" :key="link" style="overflow-wrap:anywhere">{{ link }}
            <button class="lz-link" @click="removeSavedLink(link)">移除链接</button>
          </p>
          <button class="lz-link" v-if="d.scan_id" @click="detachScan">移除源码依据</button>
        </details>
        <div class="lz-row">
          <div class="attachment" v-for="(f, i) in files" :key="f.name">
            <FileText /><span>{{ f.name }}</span>
            <select v-if="!/\.py$/i.test(f.name)" v-model="kinds[f.name]" :aria-label="f.name + ' 材料类别'">
              <option value="resume">简历</option>
              <option value="project">项目材料</option>
              <option value="jd">招聘要求</option>
              <option value="company">公司介绍</option>
            </select>
            <button :disabled="blocked" :aria-label="'移除' + f.name" @click="dropFile(i)"><X /></button>
          </div>
        </div>
        <details v-if="hasCode" class="source-examples">
          <summary>给这份Python代码加样例（选填）</summary>
          <p class="lz-note">
            文件里已经写了assert就不用填。也可以给一个函数写1到4个输入和应有的结果。这里只读不跑，面试时由你决定跑不跑。
          </p>
          <label
            >项目样例<textarea v-model="examples" rows="3" maxlength="1500" placeholder="assert retry(599) == True" />
          </label>
        </details>
        <div class="lz-field">
          <Link2 /><textarea
            rows="1"
            v-model="links"
            aria-label="粘贴链接"
            placeholder="粘贴项目或招聘链接，每行一条"
            @input="
              ($event.target as HTMLElement).style.height = 'auto';
              ($event.target as HTMLElement).style.height =
                Math.min(120, ($event.target as HTMLElement).scrollHeight) + 'px';
            "
          />
        </div>
        <details class="source-examples repository-search">
          <summary>只有项目名？查找公开仓库</summary>
          <p class="lz-note">只把你填的项目名发给GitHub。别填私人项目、公司内部资料或密钥。</p>
          <div class="lz-row"><input v-model="publicName" aria-label="公开项目名" maxlength="70" @input="candidates = []" />
            <button class="lz-secondary" @click="searchNames" :disabled="querying || !publicName.trim()">{{ querying ? '正在查找…' : '查询GitHub' }}</button></div>
          <div v-for="item in candidates" :key="item.url">
            <a :href="item.url" target="_blank" rel="noopener noreferrer">{{ item.owner }}/{{ item.name }}</a> · {{ item.language }}
            <p>{{ item.description }}</p>
            <button class="lz-link" @click="addCandidate(item)">添加这份仓库链接</button>
          </div>
        </details>
        <button class="lz-more" @click="advanced = !advanced" :aria-expanded="advanced" aria-controls="intake-details">
          <PenLine />粘贴经历或填写意向岗位<ChevronDown />
        </button>
        <div v-show="advanced" id="intake-details" class="lz-fields">
          <label>目标岗位<input v-model="d.role" maxlength="80" placeholder="例如，后端开发工程师" /></label>
          <label>目标公司<input v-model="d.company" maxlength="80" placeholder="选填" /></label>
          <label class="wide"
            >项目经历<textarea rows="3" v-model="text" maxlength="20000" placeholder="项目背景、你负责的内容和结果" />
          </label>
          <label class="wide"
            >职位描述<textarea rows="3" v-model="d.jd" maxlength="1200" placeholder="粘贴招聘要求" />
          </label>
        </div>
        <template v-if="files.length || links || text">
          <label v-if="info.organize" class="lz-agree">
            <input type="checkbox" v-model="org" />使用云模型整理材料，发送前请去除联系方式和隐私信息
          </label>
          <p class="lz-note" v-if="!org">先整理成档案给你看，确认了再决定要不要开始面试。</p>
        </template>
        <p v-if="issue" role="alert" class="lz-error">{{ issue }}</p>
        <div class="actions">
          <button class="lz-primary" :disabled="blocked" @click="prepare()">
            <LoaderCircle v-if="status" class="spin" />{{ status || '准备面试' }}<ArrowRight v-if="!status" />
          </button>
        </div>
      </div>
      <p v-if="status" class="sr-only" role="status">{{ status }}</p>
      <p v-if="guest" class="lz-foot">
        <ShieldCheck aria-hidden="true" />体验记录退出后无法找回。<button :disabled="blocked" @click="emit('login')">登录或注册</button>
      </p>
    </div>
  </main>
  <main v-else class="lz-board profile-board">
    <div class="profile-title">
      <div class="profile-heading">
        <button class="back-to-upload" :title="d.example ? '回到首页' : '给这份投递补材料'" aria-label="返回修改材料" :disabled="blocked" @click="backToMaterials">
          <ArrowLeft />
        </button>
        <h1 tabindex="-1" ref="reviewTitle">确认面试档案</h1>
      </div>
      <button class="lz-link plan-jump" @click="planBox?.focus()">选择练习方式<ChevronDown /></button>
      <div class="lz-row profile-actions">
        <small class="lz-note" v-if="savedAt">{{ savedAt }}</small>
        <button class="lz-secondary" :disabled="blocked" @click="freshTarget">换一份材料或新建投递</button>
        <button v-if="known" class="lz-secondary" :disabled="blocked" @click="emit('case')">面试官知道什么</button>
        <button v-if="known" class="lz-secondary" :disabled="blocked" @click="sheet?.validate() && emit('copy')">
          复用档案，换个岗位
        </button>
        <button class="lz-secondary" :disabled="blocked" @click="sheet?.validate() && emit('save')">保存档案</button>
      </div>
    </div>
    <div v-if="note || (sheet && sheet.firstUnconfirmed >= 0)" class="prep-note" role="status">
      {{ note }}
      <template v-if="sheet && sheet.firstUnconfirmed >= 0">
        项目{{ sheet.firstUnconfirmed + 1 }}的个人分工待确认。
        <button class="lz-link" @click="sheet.focusContribution()">补充我的分工</button>
      </template>
    </div>
    <section v-if="rulesOnly" class="lz-card lz-split correction" role="status">
      <div>
        <strong>这次只用了规则整理，模型没有参与</strong>
        <p class="lz-note">{{ rulesOnly.failedAgain ? '刚才又试了一次，还是没成。可以先手动核对，晚点再试。' : '项目和分工可能认得不全，可以再试一次或手动核对。' }}</p>
      </div>
      <button class="lz-secondary" :disabled="retrying || blocked" @click="retryModel">{{ retrying ? '正在整理' : '用模型再整理一次' }}</button>
    </section>
    <section v-for="item in corrections" :key="item.id" class="lz-card lz-split correction">
      <div>
        <strong>上次面试里，你更正过「{{ item.name }}」的分工</strong>
        <p class="lz-note">{{ item.ownership === 'confirmed' ? item.duty : '原先写的那部分不是你做的。' + item.duty }}</p>
      </div>
      <button class="lz-secondary" :disabled="blocked" @click="applyCorrection(item)">改到档案里</button>
    </section>
    <section v-if="!d.example && Object.keys(choices || {}).length" class="lz-card">
      <div v-for="(values, key) in choices" :key="key" class="lz-row">
        <strong>{{ fieldNames[key] }}有不同说法，请核对</strong>
        <button v-for="value in values" :key="value" class="lz-secondary" :aria-pressed="d[key] === value" @click="d[key] = value">{{ value }}</button>
      </div>
    </section>
    <details v-if="replacement" class="lz-card">
      <summary>查看新提取内容 · 当前沿用我的修改</summary>
      <p v-for="item in replacement.projects">{{ item.name }} · {{ item.contribution || '分工待核对' }}</p>
      <button class="lz-link" @click="replacement = undefined">保留我的修改</button>
      <button v-if="added.length && d.projects.length < 8" class="lz-secondary" @click="addExtraction">只把新项目加进来</button>
      <button class="lz-secondary" @click="useExtraction(replacement)">用新提取的经历替换</button>
    </details>
    <MaterialLibrary v-if="!d.example && currentId && d.material_ids?.length" :mission="currentId" :ids="d.material_ids"
      :blocked="blocked" :dirty="!known || savedAt === '有未保存的修改'" @withdraw="key => emit('withdraw', key)" />
    <RepositoryShelf v-if="!d.example" ref="shelf" :profile="d" :mission="currentId" :links="d.links" :pending-key="batchKey" @choose="chooseScan" @clear="detachScan" />
    <div class="lz-cols">
      <CandidateSheet ref="sheet" @remove-link="removeSavedLink" :profile="d" :scan="scan" :pages="pages" :mission="currentId" :provider="info.search_provider" :hushed="hushed" />
      <aside class="lz-card lz-plan" tabindex="-1" ref="planBox">
        <template v-if="rehearsal">
          <h2>{{ rehearsal.branch ? '从原现场继续 · 3分钟' : '原题加练 · 3分钟' }}</h2>
          <p class="lz-quote">{{ rehearsal.question.replaceAll('`', '') }}</p>
          <p v-if="rehearsal.branch" class="lz-note">接着这道题之前的对话往下问。你当时怎么答的、后面聊了什么，面试官看不到。</p>
          <p v-else class="lz-note">上次的回答还在复盘里。这次面试官按你新的回答往下问。</p>
          <button class="lz-link" @click="emit('regular')">改为常规面试</button>
        </template>
        <div v-else class="lz-split plan-heading">
          <h2>这次怎么练</h2>
          <span><Clock3 aria-hidden="true" />约{{ duration }}分钟</span>
        </div>
        <div v-if="!rehearsal" class="lz-choices condensed">
          <button v-for="item in paths" :aria-pressed="pace === item[0]" @click="pace = item[0]">
            <span
              ><b>{{ item[1] }}</b
              ><small>{{ item[2] }}</small></span
            ><Check v-if="pace === item[0]" />
          </button>
        </div>
        <div v-if="pace === 'full'" class="lz-segment">
          <button v-for="n in [30, 40, 45, 60]" @click="minutes = n" :aria-pressed="minutes === n">
            {{ n }}分钟
          </button>
        </div>
        <div v-if="pace !== 'challenge'" class="plan-settings">
          <label v-if="pace === 'sprint'"
            >练习轮次<select v-model="round">
              <option value="technical">技术一面</option>
              <option value="lead">技术二面</option>
              <option value="hr">HR综合面</option>
            </select></label
          >
          <label v-if="pace === 'full'"
            >本场重点<select v-model="focus">
              <option value="balanced">结合档案自动安排</option>
              <option value="project">项目与源码</option>
              <option value="design">架构与系统设计</option>
              <option value="communication">表达与协作</option>
            </select></label
          >
          <label v-if="canChoosePractice"
            >实战方式<select v-model="practice">
              <option value="auto">按岗位和材料推荐</option>
              <option value="code">按需邀请 · 独立编程</option>
              <option value="vibe">按需邀请 · Vibe Coding</option>
              <option value="oral">仅口述</option>
            </select></label
          >
        </div>
        <CoachPlan v-if="currentId && !rehearsal" v-model="context" :mission="currentId" />
        <AgendaEditor
          :workflow="workflow"
          :allow-evidence="info.bounded_evidence"
          :context="context"
          :review-from="rehearsal?.turn_id"
          :dossier="d"
          :duration="duration"
          :format="format"
          :mission="currentId"
          :hushed="hushed"
          @plan="selectedPlan = $event"
          @tryout="tryout = $event"
          @claim="fixProjects"
        />
        <div class="lz-segment">
          <button
            v-for="m in modes"
            :aria-pressed="mode === m.id"
            :disabled="!info.voice && m.id !== 'text'"
            @click="mode = m.id"
          >
            <component :is="m.icon" />{{ m.title }}
          </button>
        </div>
        <DeviceCheck v-if="mode !== 'text' && info.voice" :video="mode === 'video'" :active="!busy" />
        <p class="lz-note" v-if="!info.voice && info.ai">这里没有接语音，先用文字练。</p>
        <label v-if="mode === 'video'" class="lz-agree"
          ><input type="checkbox" v-model="recording" />本页临时录制自己，刷新后清除</label
        >
        <label v-if="mode !== 'text'" class="lz-agree"
          ><input type="checkbox" v-model="consent" />同意将麦克风声音交给百炼转写，停顿时先把听到的话交给模型准备追问。画面只在本机处理。</label
        >
        <HowItGoes :mission="known ? currentId : ''" :tryout="tryout" @manage="emit('case')" />
        <p v-if="waitingForService" class="lz-note">档案可以先保存。服务就绪后，开始按钮会自动启用。</p>
        <p v-else class="lz-note">
          {{
            info.ai
              ? '面试使用云模型，提交前请核对档案并移除敏感内容。'
              : info.voice
                ? '没有连接AI面试官，按提纲问，也不给评价。'
                : '没有连接语音和AI面试官，按提纲用文字练，也不给评价。'
          }}
        </p>
        <p v-if="shelf?.waiting.length" class="lz-note unread-code" role="status">
          代码读好了，还没确认，这场不会问到。
          <button class="lz-secondary" :disabled="blocked" @click="shelf.use()">用来提问</button><small v-if="shelf.waitingFor">对应{{ shelf.waitingFor }}</small>
        </p>
        <button
          class="lz-primary start-interview"
          :disabled="blocked || waitingForService || !selectedPlan || (!consent && mode !== 'text')"
          @click="begin"
        >
          开始面试 <ArrowRight />
        </button>
        <p v-if="guest" class="lz-note guest-note">
          体验档案退出后无法找回。<button class="lz-link" @click="emit('login')">注册并保留练习</button>
        </p>
      </aside>
    </div>
  </main>
</template>

<style scoped>
.unread-code { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 12px; padding: 10px 14px; border-radius: 12px; background: var(--lz-warning-bg); color: var(--lz-warning); }
.unread-code small { overflow-wrap: anywhere; font-size: 13px; }
.lz-drop small {
  font-size: 12px;
  color: var(--sub);
}
.lz-link,
.lz-foot button,
.attachment button,
.source-examples summary {
  min-height: 28px;
}
.attachment button {
  min-width: 30px;
  display: grid;
  place-items: center;
  border-radius: 8px;
}
.attachment button:hover {
  background: var(--sky);
}
.profile-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
  margin: 12px 0 22px;
}
.lz .profile-title h1 {
  margin: 0;
  font-size: clamp(23px, 2.2vw, 30px);
}
.profile-heading, .plan-heading span {
  display: flex;
  align-items: center;
  gap: 12px;
}
.back-to-upload {
  width: 36px;
  height: 36px;
  display: grid;
  place-items: center;
  color: var(--sub);
  background: var(--lz-glass);
  border: var(--lz-glass-edge);
  border-radius: 50%;
  box-shadow: var(--lz-glass-shadow);
}
.back-to-upload:hover { color: var(--ink); background: var(--lz-paper); }
.plan-heading span { gap: 5px; font-size: 13px; color: var(--sub); font-variant-numeric: tabular-nums; }
.plan-heading span svg.lucide { width: 15px; height: 15px; }
.plan-settings { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(144px,100%), 1fr)); gap: 10px; }
.lz .plan-settings select { padding: 9px 6px; font-size: 13px; }
.lz .plan-jump {
  display: none;
}
.lz .guest-note {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
}
.lz .correction { margin-bottom: 16px; }
.lz .prep-note {
  font-size: 14px;
  line-height: 1.6;
  color: var(--ink);
  margin-bottom: 16px;
  border-left: 3px solid var(--lz-choice-border);
  padding: 5px 13px;
}
@media (max-width: 800px) {
  .lz .plan-jump {
    display: inline-flex;
  }
  .profile-title {
    gap: 11px 4px;
    margin-bottom: 16px;
  }
  .profile-actions { width: 100%; justify-content: end; }
  .lz .profile-actions .lz-secondary { min-height: 36px; padding: 6px 10px; font-size: 13px; }
  .profile-heading { gap: 7px; }
  .lz .profile-title h1 { font-size: clamp(18px, 5vw, 23px); }
  .lz .profile-title .plan-jump { font-size: 13px; gap: 3px; }

  .lz-plan { scroll-margin-top: 15px; }
}
</style>
