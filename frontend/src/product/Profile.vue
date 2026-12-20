<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue';
import {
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
  Play,
  ShieldCheck,
  X,
} from 'lucide-vue-next';
import CandidateSheet from './CandidateSheet.vue';
import DeviceCheck from './DeviceCheck.vue';
import './welcome.css';
import AgendaEditor from './AgendaEditor.vue';
import CoachPlan from './CoachPlan.vue';
import { buildDraft, publicLinks, type MaterialPart } from './materials';
import {
  api,
  type InterviewMode,
  type LiveFormat,
  type ConfirmedPlan,
  type InterviewContext,
  type Rehearsal,
  type QuickScanResult,
} from '../api';
import { project, errText, post, uid, sample, scanProject, type Dossier, type Index, type Path } from './model';
const props = defineProps<{
  profile: Dossier;
  workflow?: string;
  rehearsal?: Rehearsal;
  ensure: () => Promise<string>;
  known: boolean;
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
  reset: [];
  regular: [];
}>();
const d = props.profile;
const review = ref(props.known),
  text = ref(''),
  links = ref(''),
  files = ref<File[]>([]),
  chooser = ref<HTMLInputElement>();
const reviewTitle = ref<HTMLElement>();
// 只在材料页进入确认页这次切换定位标题，不干扰用户在档案内编辑或调配时长。
watch(review, (ready) => {
  if (!ready || !reviewTitle.value) return;
  reviewTitle.value.focus({ preventScroll: true });
  window.scrollTo({ top: 0, behavior: 'instant' });
}, { flush: 'post' });
const pages = ref<{ name: string; text: string }[]>([]);
const status = ref(''),
  issue = ref(''),
  note = ref(''),
  drag = ref(false),
  advanced = ref(false);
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
const paths = [
  ['challenge', '3分钟', '项目快问'],
  ['sprint', '15分钟', '单轮专项'],
  ['full', '完整面试', '一面 · 二面 · HR'],
] as const;
const modes = [
  { id: 'text', title: '文字', icon: MessageSquareText },
  { id: 'voice', title: '语音', icon: Mic },
  { id: 'video', title: '视频', icon: Video },
] as const;
const duration = computed(() => (pace.value === 'challenge' ? 3 : pace.value === 'sprint' ? 15 : minutes.value));
const waitingForService = computed(() => ['starting', 'slow', 'unavailable'].includes(props.workflow || ''));
const blocked = computed(() => props.busy || !!status.value);
function add(list: FileList | null | undefined) {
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
    const id = await props.ensure();
    if (demo) {
      const demoProfile = sample();
      status.value = '正在核对示例源码';
      scan.value = await scanProject(id, demoProfile, true, '');
      Object.assign(d, demoProfile);
      review.value = true;
      return;
    }
    const parts: MaterialPart[] = [];
    const sources: string[] = [];
    if (text.value.trim()) {
      parts.push({ kind: 'project', text: text.value.trim() });
      sources.push('手动输入的经历');
    }
    for (const f of files.value) {
      if (f === local) continue;
      status.value = '正在解析 ' + f.name;
      const category = kinds.value[f.name] || 'resume';
      const data = await api.uploadPrepMaterial(id, f, f.name, category, uploadId(f, category));
      const doc = [...data.materials].reverse().find((m) => m.name === f.name && m.category === category);
      if (!doc?.text) throw new Error(f.name + ' 没有可解析的正文。可粘贴文字或换一份文件。');
      parts.push({ kind: category, text: doc.text });
      sources.push(f.name);
      if (doc.warnings?.length) note.value += f.name + ' 有内容未完整读取，请核对。';
    }
    const urls = validated.filter((l) => pattern.test(l));
    pages.value = [];
    const notes: string[] = [];
    const sites = validated.filter((l) => !pattern.test(l));
    if (sites.length) status.value = '正在读取公开网页';
    for (let start = 0; start < sites.length; start += 3) {
      const batch = sites.slice(start, start + 3);
      const results = await Promise.allSettled(
        batch.map((url) =>
          post<{ role?: string; company?: string; title: string; kind: string; text: string }>(
            '/api/studio/dossiers/page',
            { url },
          ),
        ),
      );
      for (const [i, r] of results.entries()) {
        const url = batch[i];
        if (r.status === 'rejected') {
          notes.push(new URL(url).hostname + ' 未能读取。可编辑目标或经历，粘贴关键段落。');
          continue;
        }
        const page = r.value;
        d.role ||= page.role || '';
        d.company ||= page.company || '';
        if (page.kind === 'jd') parts.push({ kind: 'jd', text: page.text });
        // 未知网页只供核对。由本人决定它是项目、公司背景还是招聘要求。
        pages.value.push({ name: page.title || new URL(url).hostname, text: page.text });
        sources.push(page.title || new URL(url).hostname);
        if (page.kind !== 'jd') notes.push('已读取' + new URL(url).hostname + '，可在网页材料里选择用途。');
        if (page.kind === 'jd' && page.text.length > 1200)
          notes.push('职位正文较长，先保留前1200字。可从网页材料里选择更相关的部分。');
      }
    }
    d.links = validated;
    d.sources = [...new Set(sources)].slice(0, 16);
    if (parts.length) {
      const useModel = org.value && props.info.organize;
      if (org.value && !useModel) notes.push('当前未配置云整理，已按原文标签提取。');
      status.value = useModel ? '正在整理项目和经历' : '正在按材料类别提取经历';
      const organized = await buildDraft(parts, useModel);
      notes.push(...organized.info);
      const summary = organized.draft;
      if (summary) {
        d.role ||= summary.role;
        d.company ||= summary.company;
        d.jd ||= summary.jd;
        d.company_context = summary.company_context;
        d.projects = summary.projects;
        d.education = summary.education;
        d.skills = summary.skills;
        d.exclusions = summary.exclusions;
      }
    }
    if (!d.projects.length && (urls[0] || local)) {
      d.projects.push({ ...project(), name: local?.name || urls[0].split('/').filter(Boolean).at(-1) || '项目经历' });
    }
    if (!d.role) {
      d.role = 'AI应用开发工程师';
      notes.push('未指定岗位，暂按AI应用开发工程师准备，可以修改。');
    }
    if (!parts.length && !urls.length && !local && !d.jd && !d.company) {
      notes.push('本次先按岗位练习，添加一段亲手做过的项目后可获得更具体的问题。');
    }
    note.value += notes.join(' ');
    if (local || urls[0]) {
      status.value = '正在核对项目实现';
      try {
        scan.value = await scanProject(id, d, false, local ? '' : repo(urls[0]), local, checks);
        if (local && scan.value?.counterfactual_probes[0]?.mutation_type === 'project_example') {
          note.value += ' 已识别可独立运行的函数和样例。源码推演时可以先预测再核对。';
        } else if (local && checks.length) {
          note.value += ' 这些样例未能绑定到独立函数。请核对函数名、参数和预期返回值，目前仅保留可用题面。';
        }
        if (local) d.sources = [...new Set([...d.sources, local.name])].slice(0, 16);
        if (urls.length + (local ? 1 : 0) > 1) note.value += '本场只分析第一份源码，其他链接保留供核对。';
      } catch (e) {
        note.value += '源码暂未核对。' + errText(e) + ' 可以先用项目说明练习。';
      }
    }
    review.value = true;
  } catch (e) {
    issue.value = errText(e);
  } finally {
    status.value = '';
    emit('preparing', false);
  }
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
        <h1>把你的项目，<em>讲清楚。</em></h1>
        <p>从真实项目出发，练一场技术面试。<br />跟着追问补充细节，回看原话再练一次。</p>
      </div>
      <button class="demo-entry" :disabled="blocked" @click="prepare(true)">
        <Play aria-hidden="true" />用示例项目体验
      </button>
    </section>
    <div class="material-panel">
      <div class="lz-card lz-intake" :inert="!!status" :aria-busy="!!status">
        <h2>准备面试材料</h2>
        <p class="intake-hint">添加简历或项目，也可以只填意向岗位。</p>
        <input
          type="file"
          accept=".pdf,.txt,.md,.docx,.py"
          multiple
          ref="chooser"
          hidden
          @change="add(($event.target as HTMLInputElement).files)"
        />
        <button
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
        <div class="lz-row">
          <div class="attachment" v-for="(f, i) in files" :key="f.name">
            <FileText /><span>{{ f.name }}</span>
            <select v-if="!/\.py$/i.test(f.name)" v-model="kinds[f.name]" :aria-label="f.name + ' 材料类别'">
              <option value="resume">简历</option>
              <option value="project">项目材料</option>
              <option value="jd">招聘要求</option>
              <option value="company">公司介绍</option>
            </select>
            <button :aria-label="'移除' + f.name" @click="dropFile(i)"><X /></button>
          </div>
        </div>
        <details v-if="hasCode" class="source-examples">
          <summary>给这份Python代码加样例（选填）</summary>
          <p class="lz-note">
            已有文件顶层assert时可留空。也可填写同一个独立函数的1至4个输入和预期结果。这里只读取样例，面试时由你选择是否运行。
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
          <p class="lz-note" v-if="!org">先在本服务内按类别整理。确认档案后再决定是否开始面试。</p>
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
        <button class="back-to-upload" title="重新选择材料" aria-label="重新选择材料" :disabled="blocked" @click="emit('reset')">
          <ArrowLeft />
        </button>
        <h1 tabindex="-1" ref="reviewTitle">确认面试档案</h1>
      </div>
      <button class="lz-link plan-jump" @click="planBox?.focus()">选择练习方式<ChevronDown /></button>
      <div class="lz-row profile-actions">
        <small class="lz-note" v-if="savedAt">{{ savedAt }}</small>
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
    <div class="lz-cols">
      <CandidateSheet ref="sheet" :profile="d" :scan="scan" :pages="pages" />
      <aside class="lz-card lz-plan" tabindex="-1" ref="planBox">
        <template v-if="rehearsal">
          <h2>{{ rehearsal.branch ? '从原现场继续 · 3分钟' : '原题加练 · 3分钟' }}</h2>
          <p class="lz-quote">{{ rehearsal.question.replaceAll('`', '') }}</p>
          <p v-if="rehearsal.branch" class="lz-note">沿用原场这道题之前的问答。面试官看不到你当时的答案和后续对话。</p>
          <p v-else class="lz-note">上次回答保留在复盘中，面试官会根据本次回答继续追问。</p>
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
          :context="context"
          :review-from="rehearsal?.turn_id"
          :dossier="d"
          :duration="duration"
          :format="format"
          :mission="currentId"
          @plan="selectedPlan = $event"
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
        <p class="lz-note" v-if="!info.voice && info.ai">本部署未配置云语音，可用文字练习。</p>
        <label v-if="mode === 'video'" class="lz-agree"
          ><input type="checkbox" v-model="recording" />本页临时录制自己，刷新后清除</label
        >
        <label v-if="mode !== 'text'" class="lz-agree"
          ><input type="checkbox" v-model="consent" />同意将麦克风声音交给百炼转写。画面只在本机处理。</label
        >
        <p v-if="waitingForService" class="lz-note">档案可以先保存。服务就绪后，开始按钮会自动启用。</p>
        <p v-else class="lz-note">
          {{
            info.ai
              ? '面试使用云模型，提交前请核对档案并移除敏感内容。'
              : info.voice
                ? '本地提纲练习 · 当前未连接AI面试官，不提供模型评价。'
                : '本地文字练习，未连接云语音和AI面试官，不提供模型评价。'
          }}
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
.back-to-upload:hover { color: var(--ink); background: white; }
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
