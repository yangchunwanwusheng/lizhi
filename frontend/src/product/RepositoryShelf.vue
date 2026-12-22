<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { request, type QuickScanResult } from '../api';
import { errText, post, uid, type Dossier } from './model';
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
function choose(job: Job) {
  if (!job.scan_id || !props.profile || preview.value?.scan_id !== job.scan_id) return;
  const project = props.profile.projects.find(p => p.id === selected.value[job.id]);
  if (!project) return;
  project.repository_scan = job.scan_id;
  project.repository_url = job.url;
  emit('choose', preview.value);
}
</script>
<template>
  <section v-if="roots.length" class="lz-card source-queue" aria-label="公开仓库读取">
    <h3>项目源码 · {{ visible.filter(j => j.status === 'success').length }}份可核对</h3>
    <p class="lz-note">可先按已确认的经历面试。仓库只读公开文件，确认项目和版本后才用于提问。</p>
    <p v-if="status" role="alert">{{ status }} <button class="lz-link" @click="refresh">重新查看</button></p>
    <article v-for="job in visible" :key="job.id">
      <strong>{{ job.url.replace('https://','') }}</strong>
      <p class="lz-note" role="status">{{ job.scan_id && (bound === job.scan_id || profile?.projects.some(p => p.repository_scan === job.scan_id)) ? '已确认版本' : job.message }} <span v-if="job.commit"> · {{ job.commit.slice(0,10) }}</span></p>
      <button v-if="['pending','running'].includes(job.status)" class="lz-link" :disabled="!!active" @click="cancel(job)">取消读取</button>
      <template v-if="job.status === 'success'">
        <p>{{ job.read_scope?.scope }}</p>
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
          <div v-else-if="profile" class="lz-row">
            <select v-model="selected[job.id]" aria-label="把仓库关联到项目">
              <option :value="undefined">选择对应项目</option>
              <option v-for="(p,i) in profile.projects" :key="p.id" :value="p.id">{{ i+1 }} · {{ p.name }} · {{ p.contribution.slice(0,24) }}</option>
            </select>
            <button class="lz-secondary" :disabled="!selected[job.id]" @click="choose(job)">确认此版本</button>
          </div>
          <button v-else-if="current && job.scan_id && job.scan_id !== bound" class="lz-secondary" @click="emit('attach', job.scan_id)">下一问参考此版本 · {{ current }}</button>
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
.source-queue select { max-width:100%; }
.source-queue p { margin:6px 0; }
.source-queue pre { max-height:14rem; overflow:auto; white-space:pre-wrap; }
</style>
