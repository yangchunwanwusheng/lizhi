<script setup lang="ts">
/** 往面试官手里补材料。贴什么都行：项目链接马上开始读，网页先看一眼再用，一段话说清放在哪。 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { Check, FileText, FolderGit2, Globe, LoaderCircle } from 'lucide-vue-next';
import { HttpError, request, type QuickScanResult } from '../api';
import { errText, post, uid, type Dossier } from './model';
import { casefile, day, duties, recognize, repoName } from './casefile';
import { posting } from './posting';
import { matchProject } from './repoMatch';
import { rememberPage } from './webSource';
import type { PageResult, Posting } from './materials';

type Job = { id: string; status: 'pending' | 'running' | 'success' | 'failed'; url: string; message: string; scan_id?: string; read_scope?: QuickScanResult['read_scope'] };
type Use = 'jd' | 'company' | 'note';
const props = defineProps<{ mission: string; profile: Dossier; save: () => Promise<void> }>();
const emit = defineEmits<{ added: []; files: [] }>();
const input = ref(''), problem = ref(''), busy = ref(''), told = ref('');
const use = ref<Use>();
const found = computed(() => recognize(input.value));
const chosen = computed<Use>(() => use.value || (found.value.kind === 'text' ? found.value.use : 'jd'));
const USES: { id: Use; name: string; limit: number }[] = [
  { id: 'jd', name: '招聘信息', limit: 1200 }, { id: 'company', name: '公司介绍', limit: 600 }, { id: 'note', name: '告诉面试官一句话', limit: 300 },
];
const base = computed(() => '/api/studio/repositories/' + props.mission);
let timer = 0, gone = false;
onBeforeUnmount(() => { gone = true; clearTimeout(timer); });

// ---- 项目仓库 ----
const job = ref<Job>();
const scan = ref<QuickScanResult>();
const waiting = ref<Job[]>([]);
const target = ref(''), duty = ref('');
const reading = computed(() => job.value?.status === 'pending' || job.value?.status === 'running');
const STEPS = ['排队', '看目录和相关文件', '挑出能问的片段'];
const step = computed(() => (job.value?.status === 'pending' ? 0 : job.value?.status === 'running' ? 1 : 3));
const pieces = computed(() => scan.value?.audits.flatMap((a) => a.evidence).slice(0, 6) || []);
const linked = (row: Job) => props.profile.projects.some((p) => p.repository_scan && p.repository_scan === row.scan_id);
async function follow(id: string) {
  try {
    const rows = await request<Job[]>(base.value);
    if (gone || job.value?.id !== id) return;
    job.value = rows.find((row) => row.id === id) || job.value;
    if (reading.value) { timer = window.setTimeout(() => void follow(id), document.hidden ? 5000 : 1100); return; }
    if (job.value.status === 'success') await inspect();
  } catch (e) {
    if (!gone) problem.value = '读取进度没拿到，读取本身还在继续。' + errText(e);
  }
}
/** 更正过的分工以更正后的为准。读不到就用档案里的，不挡着读仓库。 */
const mine = async (): Promise<Record<string, string>> => duties((await casefile.read(props.mission).catch(() => undefined))?.groups || []);
async function inspect() {
  const row = job.value!, now = await mine();
  scan.value = await request<QuickScanResult>(base.value + '/snapshot/' + row.scan_id);
  // 名字对得上就先选中，本人还能改。
  const same = matchProject(props.profile.projects, row.url)?.project;
  target.value = same?.id || '';
  duty.value = (same?.id && now[same.id]) || same?.contribution || '';
}
async function readRepo(url: string) {
  if (busy.value || reading.value) return;
  busy.value = 'repo';
  problem.value = told.value = '';
  scan.value = undefined;
  try {
    const now = await mine();
    await post(base.value + '/prepare', {
      request_id: uid(), urls: [url], material_ids: props.profile.material_ids,
      claim: (props.profile.projects.map((p) => (p.id && now[p.id]) || p.contribution || p.name).join('\n') + '\n核对项目实现').trim().slice(0, 8000),
    });
    const rows = await request<Job[]>(base.value);
    job.value = rows.find((row) => row.url.toLowerCase() === url.toLowerCase());
    input.value = '';
    if (job.value) await follow(job.value.id);
  } catch (e) {
    problem.value = errText(e);
  } finally {
    busy.value = '';
  }
}
async function stopReading() {
  const row = job.value;
  if (!row) return;
  job.value = undefined;
  clearTimeout(timer);
  await post(base.value + '/' + row.id + '/cancel', {}).catch(() => undefined);
}
function pick(row: Job) {
  waiting.value = waiting.value.filter((item) => item !== row);
  job.value = row;
  scan.value = undefined;
  void follow(row.id);
}
onMounted(async () => {
  // 刷新之前就在读的，接着看进度；读好了还没确认的，提一句。
  const rows = await request<Job[]>(base.value).catch(() => []);
  if (gone || job.value) return;
  const running = rows.find((row) => row.status === 'pending' || row.status === 'running');
  if (running) return pick(running);
  waiting.value = rows.filter((row) => row.status === 'success' && row.scan_id && !linked(row)).slice(0, 2);
});

/** 改了档案才算数。没存上就退回原样，不留半截。 */
async function keep(change: (d: Dossier) => void, done: string) {
  if (busy.value) return;
  busy.value = 'save';
  problem.value = told.value = '';
  const before = JSON.stringify(props.profile);
  try {
    change(props.profile);
    await props.save();
    told.value = done;
    emit('added');
    return true;
  } catch (e) {
    // 另一页改过档案时，对照窗口要用到这份修改，留着。
    if (!(e instanceof HttpError && e.status === 409)) {
      const old = JSON.parse(before);
      for (const key of Object.keys(props.profile) as (keyof Dossier)[]) if (!(key in old)) delete props.profile[key];
      Object.assign(props.profile, old);
    }
    problem.value = errText(e);
  } finally {
    busy.value = '';
  }
}
const add = (d: Dossier, link: string, source: string) => {
  if (!d.links.includes(link)) {
    if (d.links.length >= 8) throw Error('一份档案最多放8个链接，请先在档案页去掉一个。');
    d.links.push(link);
  }
  if (!d.sources.includes(source) && d.sources.length < 16) d.sources.push(source);
};
async function useRepo() {
  const row = job.value!, name = repoName(row.url);
  const ok = await keep((d) => {
    add(d, row.url, name + '的公开源码');
    let own = d.projects.find((p) => p.id && p.id === target.value);
    if (!own) {
      if (d.projects.length >= 8) throw Error('一份档案最多放8个项目，请先在档案页去掉一个。');
      own = { id: uid(), name: name.slice(0, 100), contribution: '', stack: '', result: '', quote: '' };
      d.projects.push(own);
    }
    own.contribution = duty.value.trim();
    own.repository_scan = row.scan_id;
    own.repository_url = row.url;
  }, name + '已经交给面试官，从下一场开始问得到。');
  if (ok) { job.value = scan.value = undefined; duty.value = target.value = ''; }
}

// ---- 网页 ----
const pages = ref<Posting[]>([]);
const page = ref<Posting>();
async function readPage(url: string) {
  if (busy.value) return;
  busy.value = 'page';
  problem.value = told.value = '';
  try {
    const result = await post<PageResult>('/api/studio/dossiers/page', { url, purpose: 'page' });
    const rows = (result.kind === 'list' ? result.candidates : [result]).filter((row) => row.text?.trim()).map((row) => ({ ...row, url }));
    if (!rows.length) throw Error('这个网页里没有读到正文。可以把内容复制过来，直接贴在这里。');
    pages.value = rows;
    page.value = rows.length === 1 ? rows[0] : undefined;
    use.value = rows[0].kind === 'jd' ? 'jd' : 'company';
    input.value = '';
  } catch (e) {
    problem.value = errText(e);
  } finally {
    busy.value = '';
  }
}
const today = () => day(new Date().toISOString());
const has = computed(() => (chosen.value === 'jd' ? props.profile.jd.trim() : chosen.value === 'company' ? props.profile.company_context?.trim() : ''));
function put(d: Dossier, text: string) {
  if (chosen.value === 'jd') {
    d.jd = text.slice(0, 1200);
    if (!d.company.trim()) d.company = posting(text).company;
  } else d.company_context = text.slice(0, 600);
}
async function usePage() {
  const row = page.value!;
  rememberPage(row, row.url);
  const ok = await keep((d) => {
    put(d, row.text);
    if (row.company && !d.company.trim()) d.company = row.company.slice(0, 80);
    add(d, row.url, '网页“' + (row.title || new URL(row.url).hostname).slice(0, 60) + '”，' + today() + '读取');
  }, '已存为' + USES.find((u) => u.id === chosen.value)!.name + '，从下一场开始用。');
  if (ok) { pages.value = []; page.value = use.value = undefined; }
}
async function useText() {
  const text = input.value.trim();
  if (chosen.value !== 'note') {
    if (await keep((d) => put(d, text), '已存为' + USES.find((u) => u.id === chosen.value)!.name + '，从下一场开始用。')) input.value = '';
    return;
  }
  busy.value = 'save';
  problem.value = told.value = '';
  try {
    const kept = await casefile.note(props.mission, text);
    input.value = '';
    told.value = kept.state === 'next' ? '记下了，从下一场开始用。' : '记下了，面试官看得到了。';
    emit('added');
  } catch (e) {
    problem.value = errText(e);
  } finally {
    busy.value = '';
  }
}
function go() {
  if (found.value.kind === 'repo') void readRepo(found.value.url);
  else if (found.value.kind === 'page') void readPage(found.value.url);
  else if (found.value.kind === 'text') void useText();
}
/** 贴进来的是一个链接就直接开始读，不用再点一次。 */
function pasted() {
  window.setTimeout(() => { if (['repo', 'page'].includes(found.value.kind)) go(); });
}
const limit = computed(() => USES.find((u) => u.id === chosen.value)!.limit);
const over = computed(() => (found.value.kind === 'text' ? input.value.trim().length - limit.value : 0));
</script>

<template>
  <section class="lz-card case-intake" aria-labelledby="intake-title">
    <h2 id="intake-title">补材料</h2>
    <p v-if="profile.example" class="lz-note">这份是示例档案，放不进你自己的材料。准备一份自己的面试，就能在这里补。</p>
    <template v-else>
      <form v-if="!job && !page && !pages.length" class="intake-form" @submit.prevent="go">
        <label for="intake-text">贴一个项目链接、招聘网页，或者一段话</label>
        <textarea id="intake-text" v-model="input" rows="3" :disabled="!!busy" placeholder="例如 https://github.com/名字/项目" @paste="pasted" />
        <div v-if="found.kind === 'text'" class="intake-uses" role="group" aria-label="这段话是什么">
          <button v-for="u in USES" :key="u.id" type="button" :aria-pressed="chosen === u.id" @click="use = u.id">{{ u.name }}</button>
        </div>
        <p v-if="found.kind === 'wrong'" class="intake-hint" role="status">{{ found.why }}</p>
        <p v-else-if="over > 0" class="intake-hint" role="status">{{ chosen === 'note' ? '有点长，请删掉' + over + '个字。' : '只会存前' + limit + '字，请把最想练的放在前面。' }}</p>
        <p v-else-if="found.kind === 'text' && has" class="intake-hint" role="status">会替换档案里现有的{{ chosen === 'jd' ? '招聘信息' : '公司介绍' }}。</p>
        <button class="lz-primary" :disabled="!['repo', 'page', 'text'].includes(found.kind) || (chosen === 'note' && over > 0) || !!busy">
          {{ busy === 'repo' ? '正在开始…' : busy === 'page' ? '正在读网页…' : busy ? '正在保存…' : found.kind === 'repo' ? '读这个项目' : found.kind === 'page' ? '读这个网页' : '交给面试官' }}
        </button>
      </form>

      <div v-if="job" class="intake-job">
        <h3><FolderGit2 aria-hidden="true" />{{ job.url.replace('https://', '') }}</h3>
        <template v-if="reading">
          <ol class="intake-steps">
            <li v-for="(name, i) in STEPS" :key="name" :class="{ done: i < step, now: i === step }" :aria-current="i === step ? 'step' : undefined">
              <Check v-if="i < step" aria-hidden="true" /><LoaderCircle v-else-if="i === step" aria-hidden="true" /><i v-else aria-hidden="true" />{{ name }}
            </li>
          </ol>
          <p class="sr-only" role="status">{{ job.message }}</p>
          <p class="lz-note">只读公开文件，一般一分钟内读完。可以先去做别的，回来还在这里。</p>
          <button class="lz-link" @click="stopReading">不读了</button>
        </template>
        <template v-else-if="job.status === 'failed'">
          <p class="lz-error" role="alert">没读成。{{ job.message }}</p>
          <p class="lz-note">先确认仓库是公开的、地址没有写错。读不了也不耽误面试，用一段话写清你做的部分就行。</p>
          <div class="lz-row"><button class="lz-secondary" :disabled="!!busy" @click="readRepo(job.url)">再读一次</button><button class="lz-link" @click="job = undefined">换一个</button></div>
        </template>
        <p v-else-if="!scan" class="lz-note" role="status">读完了，正在打开…</p>
        <template v-else>
          <p role="status">读好了{{ job.read_scope?.scanned_files ? '，看了' + job.read_scope.scanned_files + '个文件' : '' }}{{ pieces.length ? '，挑出' + pieces.length + '段可以问的' : '' }}。</p>
          <template v-if="pieces.length">
            <details v-for="(piece, i) in pieces" :key="i">
              <summary>{{ piece.path }} · 第{{ piece.line_start }}行</summary>
              <pre tabindex="0">{{ piece.excerpt }}</pre>
            </details>
          </template>
          <p v-else class="lz-note">没有找到能直接引用的实现。仍然可以关联，面试官会按你写的分工来问。</p>
          <details v-if="job.read_scope?.unread_files?.length">
            <summary>有{{ job.read_scope.unread_files.length }}个文件没读</summary>
            <p v-for="file in job.read_scope.unread_files.slice(0, 12)" :key="file.path" class="lz-note">{{ file.path }}，{{ file.reason }}</p>
          </details>
          <form class="intake-own" @submit.prevent="useRepo">
            <label v-if="profile.projects.length">这是档案里的哪个项目
              <select v-model="target" @change="duty = profile.projects.find((p) => p.id === target)?.contribution || duty">
                <option value="">新项目：{{ repoName(job.url) }}</option>
                <option v-for="p in profile.projects.filter((p) => p.id)" :key="p.id" :value="p.id">{{ p.name }}</option>
              </select>
            </label>
            <label>你做的是哪部分
              <textarea v-model="duty" rows="3" maxlength="800" placeholder="只写自己做的。面试官会照着这部分问。" />
            </label>
            <div class="lz-row"><button class="lz-primary" :disabled="duty.trim().length < 5 || !!busy">交给面试官</button><button type="button" class="lz-link" @click="job = undefined">先不用</button></div>
          </form>
        </template>
      </div>

      <div v-if="pages.length" class="intake-job">
        <template v-if="!page">
          <h3><Globe aria-hidden="true" />网页里有{{ pages.length }}个职位，选一个</h3>
          <button v-for="(row, i) in pages.slice(0, 8)" :key="i" class="lz-secondary intake-pick" @click="page = row">{{ row.title || '职位' + (i + 1) }}</button>
          <button class="lz-link" @click="pages = []">都不是</button>
        </template>
        <template v-else>
          <h3><Globe aria-hidden="true" />{{ page.title || page.url }}</h3>
          <pre class="intake-page" tabindex="0">{{ page.text }}</pre>
          <div class="intake-uses" role="group" aria-label="把它当作">
            <button v-for="u in USES.slice(0, 2)" :key="u.id" type="button" :aria-pressed="chosen === u.id" @click="use = u.id">{{ u.name }}</button>
          </div>
          <p v-if="has" class="intake-hint">会替换档案里现有的{{ chosen === 'jd' ? '招聘信息' : '公司介绍' }}。</p>
          <p v-if="page.text.length > limit" class="intake-hint">只会存前{{ limit }}字。</p>
          <div class="lz-row"><button class="lz-primary" :disabled="!!busy" @click="usePage">交给面试官</button><button class="lz-link" @click="page = undefined; pages = []">先不用</button></div>
        </template>
      </div>

      <p v-if="problem" class="lz-error" role="alert">{{ problem }}</p>
      <p v-if="told" class="intake-told" role="status"><Check aria-hidden="true" />{{ told }}</p>
      <p v-for="row in job ? [] : waiting" :key="row.id" class="lz-note">{{ repoName(row.url) }}读好了，还没确认你做的部分。<button class="lz-link" @click="pick(row)">去确认</button></p>
      <button v-if="!job && !pages.length" class="lz-link intake-files" @click="emit('files')"><FileText aria-hidden="true" />简历和其他文件，在档案页添加</button>
    </template>
  </section>
</template>

<style scoped>
.case-intake { display: grid; gap: 14px; }
.lz .case-intake h2 { margin: 0; }
.intake-form, .intake-own, .intake-job { display: grid; gap: 12px; min-width: 0; }
.intake-form label, .intake-own label { display: grid; gap: 6px; font-size: 14px; color: var(--sub); }
.lz .case-intake :is(textarea, select) { width: 100%; font-size: 15px; }
.intake-uses { display: flex; flex-wrap: wrap; gap: 6px; }
.intake-uses button { min-height: 34px; padding: 4px 12px; border: 1px solid var(--lz-line); border-radius: 34px; color: var(--sub); font-size: 14px; }
.intake-uses [aria-pressed='true'] { border-color: var(--lz-choice-border); background: var(--sky); color: var(--blue); font-weight: 550; }
.intake-hint { margin: 0; color: var(--lz-warning); font-size: 13px; line-height: 1.6; }
.lz .intake-job h3 { display: flex; align-items: flex-start; gap: 8px; margin: 0; overflow-wrap: anywhere; line-height: 1.5; }
.intake-job h3 svg { flex: none; width: 18px; height: 18px; margin-top: 3px; }
.intake-job > p { margin: 0; }
.intake-steps { display: grid; gap: 8px; margin: 0; padding: 0; list-style: none; color: var(--sub); font-size: 14px; }
.intake-steps li { display: flex; align-items: center; gap: 9px; }
.intake-steps :is(svg, i) { flex: none; width: 16px; height: 16px; }
.intake-steps i { border: 1.5px solid var(--lz-line); border-radius: 50%; }
.intake-steps .done svg { color: var(--lz-success); }
.intake-steps .now { color: var(--ink); font-weight: 550; }
.intake-steps .now svg { color: var(--lz-accent); animation: intake-turn 1.1s linear infinite; }
@keyframes intake-turn { to { transform: rotate(1turn); } }
@media (prefers-reduced-motion: reduce) { .intake-steps .now svg { animation: none; } }
.intake-job details { min-width: 0; font-size: 14px; }
.intake-job summary { cursor: pointer; overflow-wrap: anywhere; color: var(--sub); }
.intake-job pre { max-height: 14rem; margin: 8px 0 0; padding: 12px; overflow: auto; border-radius: var(--lz-compact); background: var(--lz-tint); font-size: 13px; line-height: 1.6; white-space: pre-wrap; overflow-wrap: anywhere; }
.lz .intake-page { font-family: inherit; }
.lz .intake-pick { justify-content: flex-start; white-space: normal; text-align: left; }
.intake-told { display: flex; gap: 8px; margin: 0; padding: 10px 14px; border-radius: var(--lz-control); background: var(--lz-success-bg); color: var(--lz-success); font-size: 14px; }
.intake-told svg { flex: none; width: 17px; height: 17px; margin-top: 3px; }
.lz .intake-files { display: inline-flex; align-items: center; gap: 6px; justify-self: start; font-size: 13px; }
.intake-files svg { width: 15px; height: 15px; }
</style>
