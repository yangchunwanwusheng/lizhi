<script setup lang="ts">
import { computed, defineAsyncComponent, nextTick, onBeforeUnmount, onMounted, provide, ref, shallowRef, watch } from 'vue';
import {
  ArrowUpRight, AudioLines, BookMarked, BookOpen, ChevronDown, Code2, FileText, FolderOpen,
  History, Layers2, LogOut, Monitor, Moon, Pause, Plus, Search, ShieldCheck, Sun, Trash2, UserRound, X,
} from 'lucide-vue-next';
import { dark, themeChoice } from '../theme';
import ThemePicker from './ThemePicker.vue';
import UndoBar from './UndoBar.vue';
import { forgetDrafts, ownDrafts, writeDraft } from './draft';
import { dropNew, heldTyped, heldUnsaved, keepUnsaved } from './unsaved';
import { checkKey } from './livecheck';
import { webSources } from './webSource';
import { createHistory, format, isFind, parse, place, type FindPage, type Route } from './route';
import { removeLater, removing } from './undo';
import InterviewBrand from '../components/InterviewBrand.vue';
import { brandMark } from '../brand';
import { createBackdropDismiss } from '../backdropDismiss';
import {
  api,
  HttpError,
  clearSession,
  restoreUser,
  sessionExpired,
  request,
  signIn,
  tokenKey,
  type ConfirmedPlan,
  type Rehearsal,
  type InterviewMode,
  type StudioState,
  type StudioUser,
} from '../api';
import type { WorkbenchHandback } from '../workbench';
import type { LocalClip } from './reviewTurns';
import { empty, errText, index, post, uid, type Index, type Dossier, type Target } from './model';
import Profile from './Profile.vue';
import PastSessions from './PastSessions.vue';
import SessionTools, { type Chosen } from './SessionTools.vue';
import { clearReports } from '../delivery/journal';
import { buildDraft, type MaterialPart } from './materials';
import type { Unfiled } from './model';
import DossierConflict from './DossierConflict.vue';
import './product.css';
// 面试必须能在用户打开本页时的同一份资源上完成。部署换版后，不再临时索取旧的房间或复盘文件。
import Room from './Room.vue';
import Report from './Report.vue';
import CaseFile from './CaseFile.vue';
import { caseChanges } from './casefile';
import Duel from './Duel.vue';
import Echo from './Echo.vue';
import Find from './Find.vue';
import FindTabs from './FindTabs.vue';
import Gaps from './Gaps.vue';
import Mind from './Mind.vue';
import { emptyBook, gapBook, mind, tally, type Gap, type Session } from './mind';
const Workshop = defineAsyncComponent(() => import('../components/WorkbenchView.vue'));
// 录好的那场有几万字，点开才取。
const Sample = defineAsyncComponent(() => import('./Sample.vue'));
const info = ref<Index>({ ai: false, voice: false, organize: false, items: [] });
type WorkflowState = 'starting' | 'slow' | 'ready' | 'unavailable' | 'configured' | 'offline';
const workflow = ref<WorkflowState>();
let checking = 0,
  disposed = false;
async function checkService() {
  clearTimeout(checking);
  try {
    const state = await request<{
      workflow_state?: WorkflowState;
      jiuwen_configured: boolean;
      llm_configured: boolean;
    }>('/api/system/ready');
    if (disposed) return;
    const previous = workflow.value;
    workflow.value = state.workflow_state || (state.jiuwen_configured ? 'configured' : 'offline');
    if (!user.value) info.value.organize = state.llm_configured;
    if (workflow.value === 'ready' && previous !== 'ready' && user.value) await refresh();
  } catch {
    if (disposed) return;
    workflow.value = 'unavailable';
  }
  if (!disposed && (workflow.value === 'starting' || workflow.value === 'slow' || workflow.value === 'unavailable')) {
    checking = window.setTimeout(checkService, workflow.value === 'starting' ? 1500 : 5000);
  }
}
onBeforeUnmount(() => {
  disposed = true;
  clearTimeout(checking);
});
const user = ref<StudioUser | null>(null);
const busy = ref('正在打开砺知'),
  error = ref(''),
  screen = ref<'prepare' | 'sample' | FindPage | 'history' | 'case' | 'room' | 'workbench' | 'report'>('prepare');
const profile = ref<Dossier>(empty()),
  mid = ref(''),
  version = ref(''),
  state = ref<StudioState>();
const practiceMid = ref('');
const challenge = ref<string>(),
  origin = ref<'home' | 'interview' | 'report'>('home');
const focusTurn = ref(''),
  reportSession = ref(''),
  prefs = ref({ mode: 'text' as InterviewMode, record: false });
const clips = shallowRef<LocalClip[]>([]);
const room = ref<InstanceType<typeof Room>>();
const drill = ref<Rehearsal>();
function prepareAgain(selection?: Rehearsal) {
  drill.value = selection;
  screen.value = 'prepare';
  picker.value++;
  void nextTick(() => window.scrollTo({ top: 0, behavior: 'instant' }));
}
/** 复盘里当前看的场次和位置，只进网址，不反过来改复盘组件的参数。step表示人换了个视图，后退要能回来。 */
const reportAt = ref<{ sid: string; place: string; step: boolean }>();
const review = ref<InstanceType<typeof Report>>();
watch([reportSession, mid], () => (reportAt.value = undefined), { flush: 'sync' });
function remember(sid: string, place: string, step: boolean) {
  reportAt.value = { sid, place, step };
}
/** 浏览器前进后退时让页面按网址重新装载。 */
const visits = ref(0);
const picker = ref(0),
  menu = ref(false);
const preparing = ref(false);
const accountButton = ref<HTMLButtonElement>();
const accountDialog = ref<HTMLDialogElement>();
const logoutDialog = ref<HTMLDialogElement>();
let logoutTrigger: HTMLElement | null = null;
let accountTrigger: HTMLElement | null = null;
const logoutBackdrop = createBackdropDismiss(() => logoutDialog.value?.close());
const accountBackdrop = createBackdropDismiss(() => closeAccount(), () => !busy.value);
function restoreFocus(target: HTMLElement | null) {
  const el = target?.isConnected ? target : accountButton.value;
  if (el?.isConnected) void nextTick(() => el.focus());
}
function onLogoutClosed() {
  logoutBackdrop.reset();
  const target = logoutTrigger;
  logoutTrigger = null;
  if (!accountDialog.value?.open) restoreFocus(target);
}
function onAccountClosed() {
  accountBackdrop.reset();
  const target = accountTrigger;
  accountTrigger = null;
  restoreFocus(target);
}
const account = ref({ username: '', password: '' }),
  register = ref(false);
const guest = computed(() => user.value?.is_guest ?? !!user.value?.username.startsWith('guest-'));
const accountError = ref('');
function dismissMenu() {
  if (!menu.value) return;
  menu.value = false;
  accountButton.value?.focus();
}
function leaveMenu(event: FocusEvent) {
  if (!(event.currentTarget as HTMLElement).contains(event.relatedTarget as Node | null)) menu.value = false;
}
function showAccount(create = false) {
  const fromLogout = Boolean(logoutDialog.value?.open);
  if (fromLogout) {
    accountTrigger = logoutTrigger ?? (accountButton.value ?? null);
    logoutDialog.value?.close();
  } else {
    accountTrigger =
      (document.activeElement instanceof HTMLElement && document.activeElement !== document.body
        ? document.activeElement
        : null) ?? (accountButton.value ?? null);
  }
  dismissMenu();
  accountError.value = '';
  account.value = { username: '', password: '' };
  register.value = create;
  void nextTick(() => accountDialog.value?.showModal());
}
function closeAccount() {
  account.value.password = '';
  accountDialog.value?.close();
  accountError.value = '';
}
function askLogout() {
  logoutTrigger =
    (document.activeElement instanceof HTMLElement && document.activeElement !== document.body
      ? document.activeElement
      : null) ?? (accountButton.value ?? null);
  dismissMenu();
  if (guest.value) logoutDialog.value?.showModal();
  else logout();
}
function prepareScreen() {
  if (screen.value === 'prepare') return;
  screen.value = 'prepare';
  menu.value = false;
}
const resume = ref(false);
async function perform(title: string, fn: () => Promise<void>) {
  if (busy.value) return;
  busy.value = title;
  error.value = '';
  try {
    await fn();
  } catch (e) {
    error.value = errText(e);
  } finally {
    busy.value = '';
  }
}
function clearClips() {
  for (const clip of clips.value) URL.revokeObjectURL(clip.url);
  clips.value = [];
}
/** 办完了说一声，几秒后自己收起。 */
const told = ref('');
let telling = 0;
function tell(text: string) {
  told.value = text;
  clearTimeout(telling);
  telling = window.setTimeout(() => (told.value = ''), 4000);
}
const recovered = ref(false);
function reset() {
  dropNew();
  recovered.value = false;
  conflict.value = undefined;
  drill.value = undefined;
  mid.value = '';
  version.value = '';
  state.value = undefined;
  profile.value = empty();
  savedAt.value = '';
  savedContent.value = '';
  picker.value++;
  challenge.value = undefined;
  screen.value = 'prepare';
  resume.value = false;
  menu.value = false;
  error.value = '';
}
/** 示例和本人材料分属不同投递。只放下当前投递的指向，页面上已填的内容留着。 */
function detach() {
  mid.value = version.value = savedAt.value = savedContent.value = '';
  state.value = drill.value = undefined;
  recovered.value = resume.value = false;
}
const revokedVersions = new Set<string>();
const revokedSessions = new Set<string>();
const revokedFiles = new Set<string>();
let indexRequest = 0,
  latestIndex: Promise<void> | undefined;
async function load(mission = mid.value) {
  const data = await api.getStudioState(mission);
  if (data.interview_session && revokedSessions.has(data.interview_session.session_id))
    throw Error('这个场次引用的材料已经撤回。');
  state.value = data;
  return data;
}
/** 几次读取叠在一起时只认最后一次，先发的也等到它。不然服务刚好在这时就绪，刷新复盘页会被当成投递已删除。 */
function refresh(): Promise<void> {
  const current = ++indexRequest;
  const reading: Promise<void> = index().then((data) => {
    if (disposed) return;
    if (current !== indexRequest) return latestIndex === reading ? undefined : latestIndex;
    data.items = data.items.filter(t => !revokedVersions.has(t.id));
    data.unfiled = data.unfiled?.map(group => ({
      ...group, files: group.files.filter(f => !revokedFiles.has(f.id)),
    })).filter(group => group.files.length);
    info.value = data;
  });
  return (latestIndex = reading);
}
async function identify() {
  if (user.value) return;
  user.value = await signIn('demo');
  ownDrafts(user.value.id);
  await refresh();
  await nextTick();
}
const brain = ref<InstanceType<typeof Mind>>();
const court = ref<InstanceType<typeof Duel>>();
const relay = ref<InstanceType<typeof Echo>>();
/** 找错位里的几页。再点一次当前页签回到它的入口。 */
function watchSample() {
  menu.value = false;
  screen.value = 'sample';
}
function visit(next: FindPage) {
  menu.value = false;
  if (screen.value === next) ({ mind: brain, duel: court, echo: relay, find: undefined, gaps: undefined })[next]?.value?.home();
  screen.value = next;
}
/** 从总览进去：试一段现成的，回到刚才那段，或者换成自己的。 */
function enter(page: 'mind' | 'duel' | 'echo', how: 'try' | 'back' | 'home') {
  if (how === 'try') return { mind: () => openMind('call_with_retry'), duel: () => openDuel({ sample: 'create_order' }), echo: () => openEcho({ sample: 'rag' }) }[page]();
  if (how === 'home') place[page] = [];
  visit(page);
}
/** 今天有该再验的错位，顶栏上点一个点。 */
const due = computed(() => tally(gapBook.value.filter((gap) => !removing.has('gap:' + gap.id))).due);
watch(() => user.value?.id, (id) => {
  emptyBook();
  if (id) mind.gaps().catch(() => undefined);
});
function openMind(sample?: string, session?: Session) {
  visit('mind');
  if (sample || session) void nextTick(() => (session ? brain.value?.resume(session) : brain.value?.begin(sample!)));
}
function openDuel(seed?: { sample?: string; gap?: Gap }) {
  visit('duel');
  if (seed) void nextTick(() => court.value?.begin(seed));
}
function openEcho(seed?: { session?: string; sample?: string; gap?: Gap }) {
  visit('echo');
  if (seed) void nextTick(() => relay.value?.begin(seed));
}
async function ensure() {
  await identify();
  if (!mid.value) {
    const m = await api.createMission({
      title: profile.value.role || '新的投递',
      role: profile.value.role.slice(0, 40) || '技术岗位',
      mode: 'training',
      daily_minutes: 60,
    });
    mid.value = m.id;
  }
  return mid.value;
}
async function open(t: Target, dest: 'prepare' | 'report' | 'resume' | 'case' = 'prepare', at: string[] = []) {
  flush();
  const data = await load(t.mission);
  if (revokedVersions.has(t.id)) throw Error('这个档案引用的材料已经撤回。');
  recovered.value = false;
  drill.value = undefined;
  profile.value = JSON.parse(JSON.stringify(t.profile));
  mid.value = t.mission;
  version.value = t.id;
  savedAt.value = '';
  savedContent.value = JSON.stringify(profile.value);
  const held = heldUnsaved(t);
  if (held) {
    profile.value = held.profile;
    version.value = held.version;
    savedContent.value = held.base;
  }
  picker.value++;
  // 没说看哪一场时，由复盘页挑最近一场有作答的。
  reportSession.value = at[0] || '';
  focusTurn.value = at[1] || '';
  // 上次在复盘里看到哪儿不算数，不然网址先指到旧的一场，后退会多出一步。
  reportAt.value = undefined;
  resume.value = false;
  if (dest === 'resume' && data.interview_session?.agenda && data.interview_session.status !== 'finished') {
    prefs.value = { mode: 'text', record: false };
    screen.value = 'room';
    if (data.interview_session.challenge?.workbench) {
      challenge.value = data.interview_session.challenge!.id;
      origin.value = 'interview';
      screen.value = 'workbench';
    }
  } else if (dest === 'resume' && t.last_finished) {
    screen.value = 'report';
  } else screen.value = dest === 'report' || dest === 'case' ? dest : 'prepare';
}
const savedAt = ref(''),
  savedContent = ref('');
const savedStatus = computed(() =>
  savedContent.value && JSON.stringify(profile.value) !== savedContent.value ? '有未保存的修改' : savedAt.value,
);
const conflict = ref<{ remote: Target; original: Dossier }>();
// 改了还没保存的先留在本机，刷新、登录过期或关掉浏览器都不丢。
let keeping = 0;
function keep() {
  clearTimeout(keeping);
  keeping = 0;
  keepUnsaved({ profile: profile.value, mission: mid.value, version: version.value, base: savedContent.value });
}
watch([profile, savedContent, version], () => {
  clearTimeout(keeping);
  keeping = window.setTimeout(keep, 300);
}, { deep: true });
const flush = () => { if (keeping) keep(); };
window.addEventListener('pagehide', flush);
onBeforeUnmount(() => { flush(); window.removeEventListener('pagehide', flush); });
/** 手上有打了一半的，等接回来再摆出来，免得先看到一张空表、写进去又被换掉。 */
const resuming = ref(!!heldUnsaved() || heldTyped().review);
/** 还没保存过的那份接着填。投递已经不在了，就只留下字，文件和源码要重新选。 */
async function resumeNew() {
  const held = heldUnsaved();
  if (!held) return;
  profile.value = held.profile;
  mid.value = user.value ? held.mission : '';
  if (mid.value) await load().catch((e) => {
    if (!(e instanceof HttpError) || ![403, 404].includes(e.status)) return;
    mid.value = '';
    Object.assign(profile.value, { material_ids: [], scan_id: null });
  });
  picker.value++;
}
function mergeDraft(draft: Dossier) {
  const remote = conflict.value?.remote;
  if (!remote || remote.mission !== mid.value) return;
  version.value = remote.id;
  savedContent.value = JSON.stringify(remote.profile);
  savedAt.value = '已核对另一页的版本';
  conflict.value = undefined;
  error.value = '';
  profile.value = draft;
  picker.value++;
}
async function saveProfile() {
  const id = await ensure();
  const d = profile.value;
  if (!d.role.trim() || d.projects.some((p) => !p.name.trim())) throw new Error('请填写岗位和项目名称。');
  d.role = d.role.trim();
  d.company = d.company.trim();
  d.jd = d.jd.trim();
  for (const project of d.projects) project.id ||= uid();
  const captured = JSON.stringify(d);
  let saved: { id: string };
  try {
    saved = await post<{ id: string }>('/api/studio/dossiers/' + id, { ...d, web_sources: webSources(d), base_id: version.value || null }, 'PUT');
  } catch (error) {
    if (error instanceof HttpError && error.status === 409 && version.value && savedContent.value) {
      await refresh();
      const remote = info.value.items.find(t => t.mission === id);
      const original: Dossier = JSON.parse(savedContent.value);
      if (remote && remote.id !== version.value &&
          (original.material_ids || []).every(key => remote.profile.material_ids?.includes(key))) {
        conflict.value = { remote, original };
      }
    }
    if (error instanceof HttpError && error.status === 0) throw new Error(error.message + '修改还在页面上。');
    throw error;
  }
  if (!version.value && !d.example) dropNew();
  version.value = saved.id;
  savedContent.value = captured;
  keep(); // 存进去了，本机那份马上收掉。存的时候又改了字，就留新改的。
  await refresh();
  savedAt.value = '上次保存 ' + new Date().toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' });
}
function start(choice: { plan: ConfirmedPlan; mode: InterviewMode; record: boolean }) {
  void perform('正在准备面试…', async () => {
    const id = await ensure(),
      d = profile.value;
    const existing = await load();
    if (existing.interview_session && existing.interview_session.status !== 'finished') {
      resume.value = true;
      throw new Error('这个目标还有进行中的面试，请先继续或结束上一场。');
    }
    if (d.projects.some(p => p.repository_scan)) d.scan_id = choice.plan.scan_id || null;
    await saveProfile();
    const plan = { ...choice.plan, dossier_id: version.value, scan_id: d.scan_id || undefined };
    const session = await api.interviewSession(id, {
      operation: 'start',
      duration_minutes: plan.minutes,
      expected_revision: existing.interview_session?.revision || 0,
      plan,
    });
    if (choice.plan.check) writeDraft(checkKey(session.session_id), '1');
    state.value = { ...existing, interview_session: session };
    prefs.value = { mode: choice.mode, record: choice.record };
    clearClips();
    screen.value = 'room';
  });
}
function report(sid: string) {
  reportSession.value = sid;
  focusTurn.value = '';
  screen.value = 'report';
}
function openPractice(id?: string, mission?: string) {
  if (mission) practiceMid.value = mission;
  challenge.value = id;
}
function workshop(id?: string, from: 'home' | 'interview' | 'report' = 'home', focus = '') {
  void perform('正在打开实战…', async () => {
    const target = await ensure();
    origin.value = from;
    if (from === 'home') openPractice(id, target);
    else challenge.value = id;
    focusTurn.value = focus;
    screen.value = 'workbench';
  });
}
function leaveWorkshop(result?: WorkbenchHandback) {
  void perform('正在读取作答…', async () => {
    const from = result?.entry_source || origin.value;
    challenge.value = undefined;
    if (from === 'interview') {
      await load();
      screen.value = 'room';
      await nextTick();
      await room.value?.returned();
    } else if (from === 'report') screen.value = 'report';
    else {
      screen.value = 'workbench';
    }
  });
}
let copyKey = '';
function newTarget() {
  void perform('正在复用档案…', async () => {
    await saveProfile();
    if (!copyKey) copyKey = uid();
    const target = await post<Target>('/api/studio/dossiers/' + mid.value + '/copy', {
      version: version.value,
      request_id: copyKey,
    });
    copyKey = '';
    await refresh();
    await open(target);
  });
}
type Revoked = { mission: string; versions: string[]; sessions: string[] };
const withdrawals = typeof BroadcastChannel === 'function' ? new BroadcastChannel('lz.file-withdrawn') : null;
onBeforeUnmount(() => withdrawals?.close());
const revision = ref(0);
provide(caseChanges, {
  revision,
  announce(mission) {
    if (!disposed && user.value) withdrawals?.postMessage({ user: user.value.id, mission });
  },
});
function invalidateLocal(rows: Revoked[], fileId: string) {
  ++indexRequest;
  revokedFiles.add(fileId);
  for (const row of rows) {
    row.versions.forEach(id => revokedVersions.add(id));
    row.sessions.forEach(id => revokedSessions.add(id));
  }
  // 在再次请求列表之前就移除已撤回版本。网络断开也不会保留可见标题或项目名。
  info.value.items = info.value.items.filter(t => !revokedVersions.has(t.id));
  info.value.unfiled = info.value.unfiled?.map(group => ({
    ...group, files: group.files.filter(file => file.id !== fileId),
  })).filter(group => group.files.length);
  selectedFiles.value = selectedFiles.value.filter(key => key !== fileId);
  const affected = revokedVersions.has(version.value) || profile.value.material_ids?.includes(fileId);
  if (affected) {
    clearClips();
    reset();
    screen.value = 'history';
    error.value = '这份档案用到的文件已经撤回。可以用留下的材料重新整理。';
  }
  try {
    forgetSessions(rows.flatMap(row => row.sessions));
  } catch {
    error.value = '已撤回原文件，但浏览器阻止了本机草稿清理。请关闭相关标签页。';
  }
}
/** 场次没有了，这台电脑上替它留着的草稿和通话记录也清掉。 */
function forgetSessions(sids: string[]) {
  sids.forEach(clearReports);
  for (const sid of sids) sessionStorage.removeItem('lz.trace.' + sid);
  forgetDrafts(key => sids.some(sid => key.includes('.' + sid)));
}
const tools = ref<InstanceType<typeof SessionTools>>();
/** 删掉一场之后。复盘页自己换到相邻的一场，一场都不剩就回到列表。 */
function sessionRemoved(item: Chosen, last = false) {
  forgetSessions([item.sid]);
  const gone = clips.value.filter(clip => clip.sid === item.sid);
  gone.forEach(clip => URL.revokeObjectURL(clip.url));
  if (gone.length) clips.value = clips.value.filter(clip => clip.sid !== item.sid);
  mind.gaps().catch(() => undefined);
  void perform('正在更新列表…', async () => {
    await refresh();
    if (item.mid === mid.value) await load();
    if (last) screen.value = 'history';
    tell('已删除这一场');
    await nextTick();
    // 列表里的删除按钮跟着那一行没了，焦点落到这条投递的名字上。
    if (screen.value === 'history') document.getElementById('target-' + item.mid)?.focus({ preventScroll: !last });
  });
}
if (withdrawals) withdrawals.onmessage = async e => {
  if (!user.value || e.data?.user !== user.value.id) return;
  if (e.data.mission && e.data.mission === mid.value) revision.value++;
  if (!Array.isArray(e.data.rows)) return;
  invalidateLocal(e.data.rows, e.data.fileId);
  try { await refresh(); } catch (e) { error.value = errText(e); }
};
function withdraw(id: string) {
  void perform('正在撤回材料…', async () => {
    const target = mid.value;
    const result = await api.missionCommand(target, {
      action: 'delete_record', request_id: uid(), payload: { record_id: id },
    }) as { invalidated?: Revoked[] };
    const rows = result.invalidated || [];
    withdrawals?.postMessage({ user: user.value?.id, rows, fileId: id });
    invalidateLocal(rows, id);
    if (mid.value === target) {
      clearClips();
      reset();
    }
    screen.value = 'history';
    await refresh();
    error.value = '文件和用到它的记录都撤回了。留下的文件可以重新整理。';
  });
}
const selectedFiles = ref<string[]>([]);
function recoverFiles(group: Unfiled) {
  void perform('正在按所选原文件重新整理…', async () => {
    const chosen = group.files.filter(f => selectedFiles.value.includes(f.id));
    if (!chosen.length || chosen.length > 8) throw Error('请选择1到8份原文件。');
    const refreshed = await api.getPreparation(group.mission);
    const parts: MaterialPart[] = chosen.map(f => {
      const file = refreshed.materials.find(m => m.id === f.id);
      if (!file || file.category === 'other') throw Error('所选文件已变化，请重新打开面试复盘。');
      return { kind: file.category, text: file.text, material_id: file.id };
    });
    const { draft } = await buildDraft(parts, false, group.mission);
    if (!draft) throw Error('原文件没有可用文字，请先核对材料。');
    reset();
    mid.value = group.mission;
    profile.value = { ...empty(), ...draft, projects: draft.projects.map(p => ({ ...p, id: uid() })),
      sources: [...new Set(chosen.map(f => f.name))], material_ids: chosen.map(f => f.id) };
    selectedFiles.value = [];
    recovered.value = true;
    savedAt.value = '已按所选文件重新提取，核对后再保存';
  });
}
const targetSearch = ref('');
const visibleItems = computed(() => info.value.items.filter((t) => !removing.has('mission:' + t.mission)));
/** 找错位里要用本人的代码和刚做完的面试。刷新后还没点开哪份投递，就用最近动过的那份。 */
const nearest = computed(() => {
  const at = (t: Target) => +new Date(t.practiced_at || t.saved_at || 0);
  return mid.value || visibleItems.value.reduce<Target | undefined>((best, t) => (best && at(best) >= at(t) ? best : t), undefined)?.mission;
});
const visibleUnfiled = computed(() => (info.value.unfiled || []).filter((g) => !removing.has('mission:' + g.mission)));
function day(t: Target) {
  const at = t.practiced_at || t.saved_at;
  if (!at) return '';
  const date = new Date(at);
  const year = date.getFullYear() === new Date().getFullYear() ? undefined : 'numeric';
  return (t.practiced_at ? '最近练习' : '保存于') + date.toLocaleDateString('zh-CN', { year, month: 'long', day: 'numeric' });
}
function dropDelivery(mission: string, label: string, sessions: (string | undefined)[] = []) {
  removeLater('mission:' + mission, label, async (init) => {
    await request('/api/proofpilot/missions/' + mission, { ...init, method: 'DELETE' });
    forgetDrafts((key) => [mission, ...sessions].some((id) => !!id && key.includes('.' + id)));
    if (mid.value === mission) {
      const stay = screen.value;
      reset();
      screen.value = stay;
    }
    await refresh();
  });
}
const isInProgress = (t: Target) => t.status === 'paused' || t.status === 'running';
const targets = computed(() => {
  const terms = targetSearch.value.toLowerCase().trim().split(/\s+/);
  return visibleItems.value.filter((t) => {
    const text = [
      t.title,
      t.profile.role,
      t.profile.company,
      t.profile.priority,
      ...t.profile.projects.map((p) => p.name),
    ]
      .join(' ')
      .toLowerCase();
    return terms.every((w) => text.includes(w));
  });
});
function history_() {
  return perform('正在读取…', async () => {
    if (user.value) await refresh();
    targetSearch.value = '';
    screen.value = 'history';
    menu.value = false;
  });
}
function login() {
  const claiming = !!guest.value && register.value;
  const firstLogin = !user.value && screen.value === 'prepare';
  void perform(claiming ? '正在保留你的练习…' : '正在登录…', async () => {
    accountError.value = '';
    try {
      user.value = await signIn(claiming ? 'claim' : register.value ? 'register' : 'login', account.value);
    } catch (e) {
      accountError.value = errText(e);
      return;
    }
    closeAccount();
    ownDrafts(user.value.id);
    // 新账号沿用当前身份，不重建组件，不丢失文件选择、练习或当前报告。
    if (!claiming && !firstLogin) {
      clearClips();
      info.value.items = [];
      reset();
    }
    await refresh();
    if (!claiming && !firstLogin && (info.value.items.length || info.value.unfiled?.length)) screen.value = 'history';
  });
}
function logout() {
  clearClips();
  clearSession();
  for (const k of Object.keys(sessionStorage)) if (/^(pp_|lz\.)/.test(k)) sessionStorage.removeItem(k);
  forgetDrafts();
  history.replaceState(null, '', location.pathname);
  location.reload();
}
// ---- 网址和浏览器历史 ----
const address = computed(() => {
  switch (screen.value) {
    case 'prepare':
      return format('prepare', version.value ? mid.value : '');
    case 'mind':
    case 'duel':
    case 'echo':
      return format(screen.value, ...place[screen.value]);
    case 'sample':
    case 'find':
    case 'gaps':
      return format(screen.value);
    case 'report':
      return format('report', mid.value, reportAt.value?.sid || reportSession.value, reportAt.value?.place);
    case 'case':
      return format('case', mid.value);
    case 'room':
      return format('room', mid.value);
    case 'workbench':
      if (origin.value === 'interview') return format('room', mid.value, challenge.value);
      return format('practice', challenge.value && (origin.value === 'home' ? practiceMid.value : mid.value), challenge.value);
    default:
      return format('history');
  }
});
let settled = false,
  following = 0;
const leaveDialog = ref<HTMLDialogElement>();
let answerLeave: ((leave: boolean) => void) | undefined;
function guard(from: Route, to: Route) {
  if (from.page !== 'room' || (to.page === 'room' && to.ids[0] === from.ids[0])) return;
  if (state.value?.interview_session?.status === 'finished') return;
  return new Promise<boolean>((resolve) => {
    answerLeave = resolve;
    leaveDialog.value?.showModal();
  });
}
function decideLeave(leave: boolean) {
  answerLeave?.(leave);
  answerLeave = undefined;
  leaveDialog.value?.close();
}
const router = createHistory({ visit: (route) => void follow(route), guard });
watch(
  address,
  (next) => {
    if (!settled || following || next === router.hash()) return;
    const from = parse(router.hash()),
      to = parse(next);
    // 同一页补上编号、面试结束换成复盘，都不算新的一步，后退不该停在中间态。
    const replace =
      (from.page === 'prepare' && to.page === 'prepare' && !from.ids.length) ||
      (from.page === 'report' && to.page === 'report' && !reportAt.value?.step && (!from.ids[1] || from.ids[1] === to.ids[1])) ||
      (from.page === 'room' && to.page === 'report');
    router.write(next, replace);
    if (!replace || from.page !== to.page) land();
  },
  { flush: 'post' },
);
async function follow(route: Route) {
  following++;
  try {
    error.value = '';
    menu.value = false;
    await arrive(route);
  } finally {
    following--;
    await nextTick();
    if (!following && address.value !== router.hash()) router.write(address.value, true);
    land();
  }
}
/** 按网址把页面摆好。 */
async function arrive({ page, ids }: Route) {
  const [mission, second, third] = ids;
  if (isFind(page)) {
    if (page !== 'find' && page !== 'gaps') place[page] = ids;
    visits.value++;
    screen.value = page;
    return;
  }
  if (page === 'sample') {
    screen.value = page;
    return;
  }
  if (page === 'history') return history_();
  if (page === 'practice') {
    // 刷新回到练习时，把它所属的投递一起读回来，切回面试准备还是那份档案。
    const own = mission && mission !== mid.value && visibleItems.value.find((item) => item.mission === mission);
    if (own) await perform('正在读取…', () => open(own));
    origin.value = 'home';
    if (mission && second) openPractice(second, mission);
    else await perform('正在打开实战…', async () => openPractice(undefined, await ensure()));
    screen.value = 'workbench';
    return;
  }
  // 面试间还开着：只在题面和实战之间切换，不重新读取。
  if (page === 'room' && mission === mid.value && room.value) {
    if (second) {
      challenge.value = second;
      origin.value = 'interview';
      screen.value = 'workbench';
    } else if (screen.value === 'workbench') leaveWorkshop();
    return;
  }
  // 复盘还开着：在结论、某一问和记录之间前进后退，不重新读取。
  if (page === 'report' && mission === mid.value && review.value) return review.value.visit(second, third);
  if (page === 'prepare' && (!mission || mission === mid.value)) {
    screen.value = 'prepare';
    resume.value = state.value?.interview_session?.status === 'running' || state.value?.interview_session?.status === 'paused';
    return;
  }
  if (page === 'case' && mission && mission === mid.value && version.value) {
    screen.value = 'case';
    return;
  }
  const target = visibleItems.value.find((item) => item.mission === mission);
  if (!target) {
    screen.value = 'history';
    if (mission) error.value = '这条投递已经删除，或者不在当前账号下。';
    return;
  }
  await perform('正在读取…', () => open(target, page === 'room' ? 'resume' : page === 'report' || page === 'case' ? page : 'prepare', ids.slice(1)));
}
/** 换了页面，焦点落到新内容的标题上。内容晚到就等它出现，期间人自己动了就不再抢。 */
let seeking: MutationObserver | undefined;
const giveUp = () => seeking?.disconnect();
window.addEventListener('pointerdown', giveUp, true);
window.addEventListener('keydown', giveUp, true);
function land() {
  giveUp();
  const attempt = () => {
    const active = document.activeElement;
    if (document.querySelector('dialog[open]')) return true;
    if (active && active !== document.body && active.closest('main, .wb-root') && !active.closest('.lz-nav')) return false;
    const heading =
      document.querySelector<HTMLElement>('.lz main h1, .lz .wb-root h1') || document.querySelector<HTMLElement>('.lz main h2');
    if (!heading?.getClientRects().length) return false;
    if (!heading.hasAttribute('tabindex')) heading.tabIndex = -1;
    heading.focus({ preventScroll: true });
    return true;
  };
  void nextTick(() => {
    if (attempt()) return;
    seeking = new MutationObserver(() => attempt() && seeking?.disconnect());
    seeking.observe(document.body, { childList: true, subtree: true });
    window.setTimeout(() => seeking?.disconnect(), 4000);
  });
}
onBeforeUnmount(() => {
  router.stop();
  giveUp();
  window.removeEventListener('pointerdown', giveUp, true);
  window.removeEventListener('keydown', giveUp, true);
});

const themeMenu = ref(false);
const themeButton = ref<HTMLButtonElement>();
function closeTheme(event: KeyboardEvent | FocusEvent) {
  if (event instanceof FocusEvent) {
    if (!(event.currentTarget as HTMLElement).contains(event.relatedTarget as Node | null)) themeMenu.value = false;
  } else if (themeMenu.value) {
    themeMenu.value = false;
    themeButton.value?.focus();
  }
}

onMounted(async () => {
  void checkService();
  window.addEventListener('storage', (e) => {
    if (e.key === tokenKey || !e.key) location.reload();
  });
  const opened = location.hash;
  const route = parse(opened);
  busy.value = '';
  await perform('正在打开砺知…', async () => {
    user.value = await restoreUser();
    if (user.value) {
      ownDrafts(user.value.id);
      await refresh();
    } else if (sessionExpired()) error.value = '登录过期了。重新登录后，记录和没发出去的话都还在。没注册过的体验记录找不回来了。';
    await resumeNew();
  });
  resuming.value = false;
  if (opened.startsWith('#/')) {
    if (user.value || ['prepare', 'sample'].includes(route.page) || isFind(route.page)) await arrive(route);
  } else if (visibleItems.value.length || visibleUnfiled.value.length) screen.value = 'history';
  await nextTick();
  // 直接打开某一条记录时，在下面垫上它所属的列表页。
  const here = parse(address.value);
  const below = ['room', 'report', 'case'].includes(here.page) ? format('history')
    : here.ids.length && ['mind', 'duel', 'echo', 'practice'].includes(here.page) ? format(here.page) : undefined;
  router.seed(address.value, below);
  settled = true;
});
</script>
<template>
  <div class="lz" :data-screen="screen" :class="{ within: screen === 'room' || screen === 'workbench' }">
    <header class="lz-nav" v-if="screen !== 'room' && (screen !== 'workbench' || !challenge)" :inert="preparing || !!busy">
      <button class="lz-logo" @click="prepareScreen" aria-label="砺知首页"><InterviewBrand section="AI模拟面试" /></button>
      <nav aria-label="主导航" style="--tabs: 4">
        <button :aria-current="screen === 'prepare' ? 'page' : undefined" @click="prepareScreen">
          <FileText />面试准备
        </button>
        <button :aria-current="isFind(screen) ? 'page' : undefined" :aria-describedby="due ? 'nav-due' : undefined" @click="visit('find')">
          <Layers2 />找错位<i v-if="due" class="nav-due" aria-hidden="true" />
        </button>
        <button :aria-current="screen === 'workbench' ? 'page' : undefined" @click="workshop()">
          <Code2 />实战练习
        </button>
        <button :aria-current="screen === 'history' || screen === 'report' ? 'page' : undefined" @click="history_">
          <History />面试复盘
        </button>
      </nav>
      <span id="nav-due" hidden>今天有{{ due }}条错位该再验</span>
      <div class="lz-tools">
      <div class="lz-theme" @keydown.esc="closeTheme" @focusout="closeTheme">
        <button ref="themeButton" class="lz-secondary" :aria-expanded="themeMenu" aria-label="外观" title="外观" @click="themeMenu = !themeMenu">
          <component :is="themeChoice === 'auto' ? Monitor : dark ? Moon : Sun" />
        </button>
        <div v-if="themeMenu" class="lz-menu"><ThemePicker /></div>
      </div>
      <div class="lz-account" @keydown.esc="dismissMenu" @focusout="leaveMenu">
        <button
          ref="accountButton"
          class="lz-secondary"
          :aria-expanded="user ? menu : undefined"
          @click="user ? (menu = !menu) : showAccount()"
        >
          <UserRound /><span>{{ !user ? '登录' : guest ? '体验账号' : user.display_name }}</span><ChevronDown v-if="user" />
        </button>
        <div v-if="menu" class="lz-menu">
          <button v-if="guest" @click="showAccount(true)">注册并保留练习</button>
          <button @click="askLogout"><LogOut />退出账号</button>
        </div>
      </div>
      </div>
    </header>
    <aside
      v-if="['starting', 'slow', 'unavailable'].includes(workflow || '') && screen === 'prepare'"
      class="service-note"
      role="status"
    >
      <span v-if="workflow === 'unavailable'">面试服务暂未连接。已保存的档案和记录仍可查看。</span>
      <span v-else
        >正在启动面试官{{
          workflow === 'slow' ? '，首次加载需要多一点时间' : ''
        }}。现在可以先整理材料和安排面试。</span
      >
      <button v-if="workflow === 'unavailable'" class="lz-link" @click="checkService">重新检查</button>
    </aside>
    <aside v-if="workflow === 'offline' && screen === 'prepare'" class="service-note" role="status">
      <span>还没接上模型，面试官只会照准备好的题问。</span>
      <button class="lz-link" @click="watchSample">看看接上以后的一场</button>
    </aside>
    <div class="lz-alert" v-if="error" role="alert">{{ error }} <button @click="error = ''">关闭</button></div>
    <DossierConflict v-if="conflict" :draft="profile" :original="conflict.original" :remote="conflict.remote"
      @close="conflict = undefined" @apply="mergeDraft" />
    <div class="lz-toast" v-if="busy" role="status">{{ busy }}</div>
    <KeepAlive :max="1">
      <Profile
        v-if="screen === 'prepare' && !resuming"
        :key="picker"
        :profile="profile"
        :workflow="workflow"
        :rehearsal="drill"
        @regular="prepareAgain()"
        :ensure="ensure"
        :info="info"
        :known="!!version"
        :recovered="recovered"
        @withdraw="withdraw"
        :initial-scan="state?.scan_result"
        :saved-at="savedStatus"
        @save="perform('正在保存…', saveProfile)"
        :current-id="mid"
        :busy="!!busy"
        :guest="!user || guest"
        @start="start"
        @preparing="preparing = $event"
        @login="showAccount(!!guest)"
        @copy="newTarget"
        @fresh="reset"
        @detach="detach"
        @watch="watchSample"
        @mind="openMind('call_with_retry')"
        @duel="openDuel({ sample: 'create_order' })"
        @echo="openEcho({ sample: 'rag' })"
        @case="screen = 'case'"
      />
    </KeepAlive>
    <CaseFile v-if="screen === 'case' && mid" :key="mid" :mission="mid" :profile="profile" :save="saveProfile" :title="info.items.find((t) => t.mission === mid)?.title || profile.role"
      :session="state?.interview_session && state.interview_session.status !== 'finished' ? state.interview_session.session_id : undefined" @prepare="prepareScreen" />
    <button
      v-if="resume && screen === 'prepare'"
      class="lz-primary lz-resume"
      @click="perform('正在恢复…', () => open(info.items.find((t) => t.mission === mid)!, 'resume'))"
    >
      继续上一场
    </button>
    <!-- 子标签右边留给“当场对质”的附加入口，放进默认插槽即可，别的页不受影响。 -->
    <FindTabs v-if="isFind(screen) && screen !== 'find'" :here="screen" @visit="visit" />
    <Find v-if="screen === 'find'" :key="visits" :signed="!!user" @enter="enter" @start="openMind(undefined, $event)" @retell="openEcho({ gap: $event })" @claim="openDuel({ gap: $event })" />
    <Gaps v-if="screen === 'gaps'" :key="visits" :signed="!!user" @find="visit('find')" @start="openMind(undefined, $event)" @retell="openEcho({ gap: $event })" @claim="openDuel({ gap: $event })" />
    <Mind v-if="screen === 'mind'" :key="visits" ref="brain" :mission="nearest" :identify="identify" :signed="!!user" :online="info.ai" @interview="prepareScreen" @retell="openEcho({ gap: $event })" @claim="openDuel({ gap: $event })" />
    <Duel v-if="screen === 'duel'" :key="visits" ref="court" :mission="nearest" :identify="identify" :signed="!!user" :voice="info.voice" :online="info.ai" @recall="openMind(undefined, $event)" @retell="openEcho({ gap: $event })" />
    <Echo v-if="screen === 'echo'" :key="visits" ref="relay" :mission="nearest" :identify="identify" :signed="!!user" :voice="info.voice" @recall="openMind(undefined, $event)" @claim="openDuel({ gap: $event })" />
    <Sample v-if="screen === 'sample'" @start="prepareScreen" />
    <main v-if="screen === 'history'" class="lz-board history-board">
      <div class="lz-split">
        <h1>面试复盘</h1>
        <button class="lz-primary" @click="reset"><Plus />准备新面试</button>
      </div>
      <details v-for="group in visibleUnfiled" :key="group.mission" class="lz-card retained-files">
        <summary>待核对的原文件 · {{ group.files.length }}份 · {{ group.files[0]?.name }}</summary>
        <p class="lz-note">只把选中的文件重新整理一遍。以前的面试、你手改过的内容和撤回的信息不会回来。</p>
        <label v-for="file in group.files" :key="file.id">
          <input type="checkbox" v-model="selectedFiles" :value="file.id" />{{ file.name }}
        </label>
        <button class="lz-secondary" :disabled="!group.files.some(f => selectedFiles.includes(f.id)) || !!busy"
          @click="recoverFiles(group)">按所选文件重新整理</button>
        <button class="lz-link drop-unfiled" @click="dropDelivery(group.mission, '这组原文件')"><Trash2 />删除这组文件</button>
      </details>
      <div v-if="!visibleItems.length && !visibleUnfiled.length" class="lz-card history-empty">
        <img src="/lychee-glass.webp" alt="" width="84" height="84" />
        <h2>还没有保存的面试</h2>
        <p class="lz-note">先建立一份档案。以后换岗位可以沿用项目和经历，面试记录按投递分开。</p>
        <button class="lz-link" @click="reset">准备第一份档案<ArrowUpRight /></button>
        <button class="lz-link" @click="watchSample">先看一场录好的面试<ArrowUpRight /></button>
      </div>
      <div v-if="visibleItems.length > 1" class="target-filter">
        <div class="search-target">
          <Search aria-hidden="true" />
          <input type="search" v-model="targetSearch" aria-label="搜索投递" placeholder="搜索公司、岗位或项目" />
        </div>
        <small class="lz-note" role="status">{{ targets.length }}个投递目标</small>
      </div>
      <p class="lz-note" v-if="visibleItems.length && !targets.length">没有匹配的投递，请换个关键词。</p>
      <div v-if="targets.length" class="lz-card target-list">
        <article
          v-for="t in targets"
          :key="t.id"
          class="lz-target"
          :data-phase="isInProgress(t) ? 'active' : t.finished ? 'finished' : 'draft'"
        >
          <div class="target-badge" aria-hidden="true">
            <Pause v-if="t.status === 'paused'" />
            <AudioLines v-else-if="t.status === 'running'" />
            <BookMarked v-else-if="t.finished" />
            <FolderOpen v-else />
          </div>
          <div class="target-context">
            <h2 :id="'target-' + t.mission" tabindex="-1">{{ t.title.replaceAll(' · ', '\xa0· ') }}</h2>
            <p>{{ t.profile.projects.map((p) => p.name).join(' · ') || '岗位练习' }}</p>
            <p class="history-status">
              {{
                t.status === 'running'
                  ? '正在面试'
                  : t.status === 'paused'
                    ? '进度已保存'
                    : t.finished
                      ? '已完成' + t.finished + '场'
                      : '已保存档案'
              }}<span v-if="day(t)"> · {{ day(t) }}</span><span v-if="t.profile.priority"> · 本次重点：{{ t.profile.priority }}</span>
            </p>
          </div>
          <div class="lz-row">
            <button class="lz-secondary" @click="perform('正在读取…', () => open(t))">
              查看档案
            </button>
            <button class="lz-secondary" @click="perform('正在读取…', () => open(t, 'case'))">面试官知道什么</button>
            <button
              v-if="t.finished"
              :class="isInProgress(t) ? 'lz-secondary' : 'lz-primary'"
              @click="perform('正在读取…', () => open(t, 'report'))"
            >
              复盘
            </button>
            <button v-if="isInProgress(t)" class="lz-primary" @click="perform('正在读取…', () => open(t, 'resume'))">
              继续面试
            </button>
            <button class="target-drop" :aria-label="'删除投递：' + t.title" title="删除投递" @click="dropDelivery(t.mission, '投递“' + t.title + '”', [t.latest, t.last_finished])"><Trash2 /></button>
          </div>
          <PastSessions
            :target="t"
            @open="(s) => perform('正在读取…', () => open(t, s.status === 'finished' ? 'report' : 'resume', [s.id]))"
            @rename="tools?.rename($event)"
            @remove="tools?.remove($event)"
          />
        </article>
      </div>
      <p v-if="guest" class="lz-note guest-keep">
        <ShieldCheck aria-hidden="true" />体验身份退出后无法找回。<button class="lz-link" @click="showAccount(true)">注册并保留档案与复盘</button>
      </p>
      <p class="lz-note classic-entry">
        早先版本的源码验证记录还在：<a href="?classic=1" target="_blank" rel="noopener" class="lz-link"><BookOpen />打开旧版工作区<ArrowUpRight /></a>
      </p>
      <SessionTools ref="tools" @renamed="perform('正在更新列表…', refresh)" @removed="sessionRemoved($event)" />
    </main>
    <Room
      ref="room"
      v-show="screen === 'room'"
      v-if="(screen === 'room' || (screen === 'workbench' && origin === 'interview')) && state?.interview_session"
      :state="state"
      :prefs="prefs"
      :voice="info.voice"
      :ai="info.ai"
      :reload="load"
      :key="state.interview_session.session_id"
      @report="report"
      @clip="clips = [...clips, $event]"
      @work="workshop($event, 'interview')"
      @home="history_"
    />
    <Report
      v-if="screen === 'report'"
      ref="review"
      :mid="mid"
      :online="info.ai"
      :voice="info.voice"
      @position="remember"
      :key="mid"
      :clips="clips"
      :sid="reportSession"
      :focus="focusTurn"
      @work="
        (id: string, turn: string, sid: string) => {
          reportSession = sid;
          workshop(id, 'report', turn);
        }
      "
      @again="prepareAgain"
      @echo="openEcho({ session: $event })"
      @retell="openEcho({ gap: $event })"
      @revise="change => {
        const project = profile.projects.find(item => item.id === change.source_id);
        if (!project) { error = '该项目已从档案移除，请重新核对。'; return; }
        project.contribution = change.duty;
        project.result = '';
        project.repository_scan = null;
        profile.scan_id = null;
        prepareAgain();
      }"
      @clear="clearClips"
      @manage="screen = 'case'"
      @removed="sessionRemoved"
    />
    <section v-if="screen === 'workbench'" class="lz-work" :class="{ catalog: !challenge }">
      <Workshop
        :call="
          room?.bridge && state?.interview_session
            ? { sessionId: state.interview_session.session_id, bridge: room.bridge }
            : null
        "
        :key="challenge || 'catalog'"
        :mission-id="origin === 'home' ? practiceMid : mid"
        :challenge-id="challenge"
        @open="openPractice"
        @handback="leaveWorkshop"
        @return-report="leaveWorkshop()"
        @return-interview="leaveWorkshop()"
      />
    </section>
    <UndoBar />
    <div v-if="told" class="lz-undo told" role="status">{{ told }}</div>
    <dialog ref="leaveDialog" class="lz-modal" aria-labelledby="leave-title" @cancel.prevent="decideLeave(false)">
      <section class="lz-card">
        <h2 id="leave-title">先离开面试间？</h2>
        <p>已提交的回答和没发出的草稿都会保留，随时能回来继续。离开期间计时不停。</p>
        <div class="lz-row">
          <button class="lz-secondary" @click="decideLeave(true)">离开</button>
          <button class="lz-primary" autofocus @click="decideLeave(false)">继续面试</button>
        </div>
      </section>
    </dialog>
    <dialog
      ref="logoutDialog"
      class="lz-modal"
      aria-label="退出体验账号"
      v-on="logoutBackdrop.listeners"
      @close="onLogoutClosed"
    >
      <section class="lz-card">
        <h2>退出后无法再找回体验记录</h2>
        <p>如果想继续使用当前档案和复盘，可以先注册。</p>
        <div class="lz-row">
          <button class="lz-link" @click="logoutDialog?.close()">留下</button>
          <button class="lz-secondary" @click="logout">仍然退出</button>
          <button class="lz-primary" @click="showAccount(true)">注册并保留</button>
        </div>
      </section>
    </dialog>
    <dialog
      ref="accountDialog"
      class="lz-modal"
      aria-label="账号"
      @cancel.prevent="!busy && closeAccount()"
      v-on="accountBackdrop.listeners"
      @close="onAccountClosed"
    >
      <form class="lz-card" @submit.prevent="login">
        <div class="account-heading">
          <img :src="brandMark" alt="" width="42" height="44" />
          <h2>{{ register ? (guest ? '保留这次体验' : '创建账号') : '登录砺知' }}</h2>
          <button type="button" aria-label="关闭" :disabled="!!busy" @click="closeAccount"><X /></button>
        </div>
        <p v-if="guest" class="lz-note">
          {{
            register
              ? '设置用户名和密码，已保存的投递、面试和复盘都留在原处。'
              : '登录其他账号不会合并本次体验。登录后无法找回当前的体验记录。'
          }}
        </p>
        <p v-if="accountError" class="lz-error" role="alert">{{ accountError }}</p>
        <label
          >用户名<input
            autofocus
            required
            :readonly="!!busy"
            v-model="account.username"
            autocomplete="username"
            minlength="2"
            maxlength="40"
            pattern="[A-Za-z0-9_.\-]+"
            :aria-describedby="register ? 'username-rule' : undefined"
        /><small v-if="register" id="username-rule" class="lz-note">2到40位，字母、数字、下划线、点、短横线都行</small></label>
        <label
          >密码<input
            required
            :readonly="!!busy"
            v-model="account.password"
            type="password"
            minlength="6"
            maxlength="128"
            placeholder="至少6位"
            :autocomplete="register ? 'new-password' : 'current-password'"
        /></label>
        <div class="lz-split">
          <button
            type="button"
            class="lz-link"
            :disabled="!!busy"
            @click="
              register = !register;
              accountError = '';
              account.password = '';
            "
          >
            {{ register ? '已有账号' : '注册新账号' }}</button
          ><button class="lz-primary" :disabled="!!busy">
            {{ register ? (guest ? '注册并保留' : '注册') : '登录' }}
          </button>
        </div>
      </form>
    </dialog>
  </div>
</template>

<style scoped>
.lz-tools { justify-self: end; display: flex; align-items: center; gap: 8px; }
.lz-theme { position: relative; }
.lz-nav .lz-theme > .lz-secondary { width: 42px; padding: 0; border-radius: 50px; background: var(--lz-glass); border: var(--lz-glass-edge); box-shadow: var(--lz-glass-shadow); }
.classic-entry { display: flex; flex-wrap: wrap; align-items: center; margin-top: 28px; }
.classic-entry a { display: inline-flex; align-items: center; gap: 6px; }
.lz .target-drop { width: 42px; min-height: 42px; display: grid; place-items: center; border-radius: var(--lz-control); color: var(--sub); }
.lz .target-list .lz-target { position: relative; }
.lz .target-drop:hover { background: var(--lz-error-bg); color: var(--lz-error); }
.drop-unfiled { display: inline-flex; margin-left: 14px; }
.told { padding: 13px 22px; }
.account-heading { position: relative; display: flex; align-items: center; gap: 10px; }
.account-heading button {
  margin-left: auto;
  display: grid;
  width: 32px;
  height: 32px;
  place-items: center;
  background: var(--lz-tint);
  border-radius: 50%;
  color: var(--sub);
}
.account-heading button:hover { background: var(--sky); color: var(--lz-accent); }
.lz-modal form .lz-primary { min-width: 124px; min-height: 44px; }
.lz-account .lz-secondary span {
  max-width: min(24vw, 11rem);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.lz-modal button,
.lz-board .lz-link,
.lz-alert button {
  min-height: 28px;
}
.target-filter {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin: 0 0 16px;
}
.search-target { position: relative; width: min(410px, 69%); min-width: 0; }
.search-target svg { position: absolute; top: 50%; left: 15px; transform: translateY(-50%); color: var(--sub); }
.target-filter input {
  width: 100%;
  min-width: 0;
  font-size: 14px;
  background: var(--veil);
  border: 1px solid var(--line);
  padding: 10px 14px 10px 42px;
  border-radius: var(--lz-control);
}
.lz-card > h2 + .lz-note {
  margin: 9px 0 15px;
}

.lz .history-board .target-list { padding: 0 26px; }
.lz .target-list .lz-target {
  display: grid;
  grid-template-columns: 46px minmax(0,1fr) auto;
  gap: 18px;
  margin: 0;
  padding: 24px 0;
  align-items: center;
}
.lz .target-list .lz-target + .lz-target { border-top: 1px solid var(--line); }
.target-context h2 { line-height: 1.45; }
.target-context > p { color: var(--sub); font-size: 14px; margin-top: 4px; }
.target-badge {
  width: 46px;
  height: 46px;
  display: grid;
  place-items: center;
  border-radius: 15px;
  color: var(--sub);
  background: var(--lz-track);
}
.lz .target-badge svg { width: 21px; height: 21px; }
.lz .lz-target[data-phase="active"] :is(.history-status, .target-badge) { color: var(--lz-accent); }
.lz .lz-target[data-phase="active"] .target-badge { background: var(--sky); }
.lz .lz-target[data-phase="finished"] :is(.history-status, .target-badge) { color: var(--lz-success); }
.lz .lz-target[data-phase="finished"] .target-badge { background: var(--lz-success-bg); }
.retained-files { margin-bottom:16px; overflow-wrap:anywhere; }
.retained-files label { display:flex; gap:10px; padding:10px 0; align-items:center; }
.retained-files input { width:18px; height:18px; flex:none; }
.history-empty { text-align: center; display: grid; justify-items: center; padding: 56px 20px; }
.history-empty img { margin-bottom: 16px; }
.lz .guest-keep { display: flex; align-items: center; flex-wrap: wrap; margin: 17px 2px 0; }
.lz .guest-keep button { font-size: inherit; }
.lz .guest-keep svg { width: 15px; margin-right: 7px; }
@media (max-width: 720px) {
  .lz .history-board .target-list { padding-inline: 18px; }
  .lz .target-list .lz-target { grid-template-columns: 34px minmax(0,1fr); gap: 11px; padding-block: 18px; }
  .target-badge { width: 34px; height: 34px; border-radius: 11px; align-self: start; }
  .lz .target-badge svg { width: 17px; height: 17px; }
  .lz-target .lz-row { grid-column: 1 / -1; justify-content: flex-end; }
  /* 删除放到右上角，不和另外三个按钮挤一行。 */
  .lz .target-drop { position: absolute; top: 12px; right: -8px; }
  .target-context { padding-right: 34px; }
  .target-filter .lz-note { font-size: 12px; }
  .target-filter input { padding-left: 34px; }
  .search-target svg { left: 10px; }
}

.service-note {
  display: flex;
  gap: 12px;
  align-items: center;
  justify-content: center;
  flex-wrap: wrap;
  padding: 9px 18px;
  color: var(--sub);
  background: var(--veil);
  font-size: 14px;
}
</style>
