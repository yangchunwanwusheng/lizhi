<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { request, type QuickScanResult } from '../api';
import { errText, post, uid, type Dossier } from './model';
import { matchProject } from './repoMatch';
type Job = { id: string; status: 'running' | 'pending' | 'success' | 'failed'; url: string; message: string; scan_id?: string; commit?: string; read_scope?: QuickScanResult['read_scope'] };
const props = defineProps<{ mission: string; links: string[]; profile?: Dossier; current?: string; bound?: string; pendingKey?: string }>();
const emit = defineEmits<{ choose: [scan: QuickScanResult]; attach: [id: string]; clear: [] }>();
const status = ref('');
const jobs = ref<Job[]>([]);
const selected = ref<Record<string, string>>({});
const preview = ref<QuickScanResult>();
const active = ref('');
const roots = computed(() => props.links.filter(u => /^https:\/\/(github|gitcode|atomgit|gitee)\.com\/[\w.-]+\/[\w.-]+\/?$/i.test(u))
  .map(u => u.replace('gitcode.com/', 'atomgit.com/').replace(/\/$/, '').replace(/\.git$/, '')));
const visible = computed(() => jobs.value.filter(job => roots.value.includes(job.url)));
const base = computed(() => '/api/studio/repositories/' + props.mission);
let revision = 0;
let timer = 0;
function stop() { clearTimeout(timer); revision++; }
onBeforeUnmount(stop);
watch([base, roots, () => props.pendingKey], () => { stop(); preview.value = undefined; jobs.value = []; if (roots.value.length && props.mission) void refresh(); }, { immediate: true });
async function refresh() {
  clearTimeout(timer);
  const token = ++revision;
  try {
    const found = await request<Job[]>(base.value);
    if (token !== revision) return;
    jobs.value = found;
    status.value = '';
    if (visible.value.some(j => j.status === 'pending' || j.status === 'running'))
      timer = window.setTimeout(refresh, document.hidden ? 5000 : 1100);
  } catch (e) { if (token === revision) status.value = errText(e); }
}
async function launch(url: string) {
  active.value = url;
  try {
    await post(base.value + '/prepare', { request_id: uid(), urls: [url], material_ids: props.profile?.material_ids,
      claim: (props.profile?.projects.map(p => p.contribution || p.name).join('\n') || '') + '\n核对项目实现' });
    await refresh();
  } catch (e) { status.value = errText(e); }
  finally { active.value = ''; }
}
async function cancel(job: Job) {
  active.value = job.id;
  try { await post(base.value + '/' + job.id + '/cancel', {}); await refresh(); }
  catch (e) { status.value = errText(e); }
  finally { active.value = ''; }
}
async function inspect(job: Job) {
  const token = revision;
  active.value = job.id;
  try {
    const scan = await request<QuickScanResult>(base.value + '/snapshot/' + job.scan_id);
    if (revision === token && scan.scan_id === job.scan_id) preview.value = scan;
  } catch (e) { status.value = errText(e); }
  finally { active.value = ''; }
}
const guess = (job: Job) => matchProject(props.profile?.projects || [], job.url);
/** 本人选过就听本人的，没选过先用对得上的那个。 */
const target = (job: Job) => props.profile?.projects.find(p => p.id === (selected.value[job.id] ?? guess(job)?.project.id));
const changing = ref(''), empty = ref<string[]>([]);
const used = (job: Job) => !!job.scan_id && (props.bound === job.scan_id || !!props.profile?.projects.some(p => p.repository_scan === job.scan_id));
/** 点“用来提问”就算本人确认。没有能引用的实现时说清楚，不假装用上了。 */
async function choose(job: Job) {
  const project = target(job);
  if (!job.scan_id || !project) return;
  if (preview.value?.scan_id !== job.scan_id) await inspect(job);
  const scan = preview.value;
  if (scan?.scan_id !== job.scan_id || !props.profile?.projects.includes(project)) return;
  if (!scan.audits.some(a => a.evidence.length)) { empty.value.push(job.id); return; }
  project.repository_scan = job.scan_id;
  project.repository_url = job.url;
  changing.value = '';
  preview.value = undefined;
  emit('choose', scan);
}
const box = ref<HTMLElement>();
/** 读好了还没确认的。开始按钮旁边也要提一句。 */
const waiting = computed(() => (props.profile ? visible.value.filter(job => job.status === 'success' && job.scan_id && !used(job) && !empty.value.includes(job.id)) : []));
const waitingFor = computed(() => (waiting.value.length === 1 ? target(waiting.value[0])?.name || '' : ''));
defineExpose({
  waiting, waitingFor,
  /** 对得上项目就直接用；对不上，带本人去选。 */
  async use() {
    for (const job of waiting.value.filter(target)) await choose(job);
    if (!waiting.value.length) return;
    box.value?.scrollIntoView({ block: 'center', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth' });
    box.value?.querySelector<HTMLElement>('select')?.focus({ preventScroll: true });
  },
});
</script>
<template>
  <section v-if="roots.length" ref="box" class="lz-card source-queue" aria-label="公开仓库读取">
    <h3>项目源码</h3>
    <p class="lz-note">只读公开文件。你点了“用来提问”，面试官才会照着代码问；不点也能按经历面。</p>
    <p v-if="status" role="alert">{{ status }} <button class="lz-link" @click="refresh">重新查看</button></p>
    <article v-for="job in visible" :key="job.id">
      <strong>{{ job.url.replace('https://','') }}</strong>
      <p class="lz-note" role="status">{{ used(job) ? '会用来提问' : empty.includes(job.id) ? '没有找到能引用的实现，这场按你写的经历来问。' : job.status === 'success' && profile ? '代码读好了，等你确认' : job.message }} <span v-if="job.commit"> · {{ job.commit.slice(0,10) }}</span></p>
      <button v-if="['pending','running'].includes(job.status)" class="lz-link" :disabled="!!active" @click="cancel(job)">取消读取</button>
      <template v-if="job.status === 'success'">
        <template v-if="waiting.includes(job)">
          <p v-if="target(job) && changing !== job.id" class="repo-target">
            <span>对应：<b>{{ target(job)?.name || '未命名的项目' }}</b><template v-if="!selected[job.id] && guess(job)">，{{ guess(job)?.why }}</template></span>
            <button v-if="profile && profile.projects.length > 1" class="lz-link" @click="changing = job.id">换一个</button>
          </p>
          <label v-else class="repo-target">这是哪个项目的代码
            <select :value="target(job)?.id || ''" aria-label="把仓库关联到项目" @change="selected[job.id] = ($event.target as HTMLSelectElement).value; changing = ''">
              <option value="" disabled>选一个项目</option>
              <option v-for="(p,i) in profile?.projects" :key="p.id" :value="p.id">{{ i+1 }} · {{ p.name }} · {{ p.contribution.slice(0,24) }}</option>
            </select>
          </label>
          <button class="lz-primary repo-use" :disabled="!!active || !target(job)" @click="choose(job)">{{ active === job.id ? '正在确认…' : '用来提问' }}</button>
        </template>
        <p v-if="job.read_scope?.scope" class="lz-note">{{ job.read_scope.scope }}</p>
        <details v-if="job.read_scope?.unread_files?.length">
          <summary>未读文件 · {{ job.read_scope.unread_files.length }}</summary>
          <p v-for="file in job.read_scope.unread_files" :key="file.path">{{ file.path }} · {{ file.reason }}</p>
        </details>
        <button class="lz-link" :disabled="!!active" @click="inspect(job)">查看已读片段</button>
        <template v-if="preview && preview.scan_id === job.scan_id">
          <details v-for="(piece, index) in preview.audits.flatMap(a => a.evidence).slice(0,6)" :key="index" :open="index === 0">
            <summary>{{ piece.path }} · 第{{ piece.line_start }}行</summary>
            <pre>{{ piece.excerpt }}</pre>
          </details>
          <p v-if="!preview.audits.some(a => a.evidence.length)">没有找到可引用的实现，暂时不能核实。</p>
          <button v-else-if="!profile && current && job.scan_id && job.scan_id !== bound" class="lz-secondary" @click="emit('attach', job.scan_id)">下一问参考此版本 · {{ current }}</button>
        </template>
        <div v-for="p in profile?.projects.filter(p => p.repository_scan === job.scan_id)" :key="p.id" class="lz-row">
          <span>已关联 · {{ p.name }} · {{ p.contribution.slice(0, 28) || "分工待核对" }}</span>
          <button class="lz-link" @click="p.repository_scan = null; delete p.repository_url; if (profile?.scan_id === job.scan_id) emit('clear')">解除关联</button>
        </div>
      </template>
      <button v-if="profile && job.status === 'failed'" class="lz-link" :disabled="!!active" @click="launch(job.url)">重新读取</button>
    </article>
    <template v-if="profile">
      <button v-for="url in roots.filter(url => !visible.some(job => job.url === url))" :key="url" class="lz-link" :disabled="!!active" @click="launch(url)">读取 {{ url.split('/').slice(-2).join('/') }}</button>
    </template>
  </section>
</template>
<style scoped>
.source-queue { min-width:0; overflow-wrap:anywhere; margin:10px 0; }
.source-queue article { margin-top:10px; border-top:1px solid var(--line); padding-top:12px; }
.source-queue select { max-width:100%; min-width:0; }
.source-queue .repo-target { display:flex; flex-wrap:wrap; align-items:center; gap:4px 12px; margin:10px 0; }
.repo-target b { font-weight:600; }
.lz .source-queue .repo-use { margin:0 14px 6px 0; }
.source-queue p { margin:6px 0; }
.source-queue pre { max-height:14rem; overflow:auto; white-space:pre-wrap; }
</style>
