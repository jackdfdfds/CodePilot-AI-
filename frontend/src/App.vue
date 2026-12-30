<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref, shallowRef, watch, nextTick } from 'vue'
import { ElDialog } from 'element-plus/es/components/dialog/index'
import {
  ArrowDown,
  ArrowRight,
  Bug,
  ChevronDown,
  ChevronRight,
  CircleAlert,
  CircleCheck,
  FileCode2,
  Folder,
  Gauge,
  GitPullRequest,
  LoaderCircle,
  Menu,
  MessageSquare,
  Moon,
  PanelLeft,
  PanelRight,
  Search,
  Settings,
  Square,
  SquarePen,
  Sun,
  Trash2,
  Workflow,
  X,
} from '@lucide/vue'
import { useWorkbench, request } from './useWorkbench'
import { useModels } from './useModels'
import { folders, includesPath, isFolder, leadingFolder } from './scope'
import { date, defaultPolicy, fmt, isActive, missingText, statusText, patchStatus } from './present'
import type {
  Catalog,
  FileTarget,
  HistoryChoice,
  ModelChoice,
  NewTask,
  Policy,
  Run,
  Workspace,
} from './types'
import ProjectView from './ProjectView.vue'
import PatchReview from './PatchReview.vue'
import FileDivider from './FileDivider.vue'
import WorkspaceDialog from './WorkspaceDialog.vue'
import TraceView from './TraceView.vue'
import ContextDialog from './ContextDialog.vue'
import OpenProject from './OpenProject.vue'
import SettingsDialog from './SettingsDialog.vue'
import AskBox from './AskBox.vue'
import ProjectNav from './ProjectNav.vue'
import CodePilotBrand from './CodePilotBrand.vue'
import SignalArt from './SignalArt.vue'

const {
  setup,
  spaces,
  workspace,
  current,
  streamingText,
  previous,
  heads,
  conversations,
  threadTitle,
  removalCount,
  removeConversation,
  undoRemoval,
  dismiss,
  online,
  active,
  error,
  busy,
  submitting,
  loading,
  selectedFiles,
  selectFiles,
  browse,
  choose,
  accept,
  create,
  decide,
  decideProgress,
  cancel,
  openId,
} = useWorkbench()
const dialog = ref<'' | 'settings' | 'context' | 'projects' | 'search'>('')
const search = ref('')
const archive = ref(false)
const changesOnly = ref(false)
function filterHistory(mode: 'all' | 'changes' | 'archived') {
  archive.value = mode === 'archived'
  changesOnly.value = mode === 'changes'
}
const searchInput = ref<HTMLInputElement>()
const navUndo = ref<HTMLElement>()
const searchUndo = ref<HTMLElement>()
const deskUndo = ref<HTMLElement>()
const undoHost = computed(() =>
  dialog.value === 'search' ? searchUndo.value : navUndo.value || deskUndo.value,
)
const askBox = ref<InstanceType<typeof AskBox>>()
const viewport = ref<HTMLElement>()
const signal = ref<InstanceType<typeof SignalArt>>()
// Keep the end of a thread visible when the reader was already there.
let stickToEnd = true
let selecting = false
const showLatest = ref(false)
let sizeObserver: ResizeObserver | undefined
function trackSelection() {
  const selection = window.getSelection()
  const inside = !!(selection && !selection.isCollapsed && viewport.value?.contains(selection.anchorNode))
  if (inside === selecting) return
  selecting = inside
  trackPosition()
}
function trackPosition() {
  const v = viewport.value
  if (!v || !current.value) return
  const distance = v.scrollHeight - v.scrollTop - v.clientHeight
  stickToEnd = !selecting && distance <= 16
  showLatest.value = distance > 48
}
function latest() {
  const v = viewport.value
  if (!v) return
  v.scrollTop = v.scrollHeight
  trackPosition()
}
const collapsed = ref(localStorage.getItem('cp.collapsed') === 'yes')
const narrow = window.matchMedia('(max-width: 940px)')
const small = ref(narrow.matches)
const splitScreen = window.matchMedia('(min-width: 768px)')
const canSplit = ref(splitScreen.matches)
const drawer = ref(false)
const landing = computed(() => !workspace.value && !current.value && !spaces.value.length)
const navShown = computed(() => !landing.value && (small.value ? drawer.value : !collapsed.value))
const dark = ref(localStorage.getItem('cp.theme') !== 'light')
watch(
  dark,
  (enabled) => {
    const root = document.documentElement
    root.dataset.theme = enabled ? 'dark' : 'light'
    document
      .querySelector('meta[name="theme-color"]')
      ?.setAttribute('content', getComputedStyle(root).getPropertyValue('--bg').trim())
  },
  { immediate: true },
)
const target = shallowRef<FileTarget>()
const reviewId = ref('')
const panel = computed(() => !!target.value || !!reviewId.value)
const readingSource = ref<string>()
let sourceButton: HTMLElement | undefined
const panelWidth = ref(0)
const expanded = ref(false)
const coversChat = computed(() => panel.value && (!canSplit.value || expanded.value))
const coverIntro = computed(() => !!dialog.value || drawer.value || coversChat.value)
const usageTask = shallowRef<Run>()
const catalog = shallowRef<Catalog>()
const catalogError = ref('')
const reading = ref(false)
let catalogId = 0
const drafts = reactive<Record<string, string>>({})
const draftKey = computed(() => openId.value || workspace.value?.id || '')
const canPropose = computed(() => workspace.value?.kind === 'local' && !!setup.value?.unified_tasks)
const { choice, service, defaultModel, providers, pickModel, setDefault, applyCatalog, clearChoice } =
  useModels(setup, draftKey, current)
const accessKey = computed(() =>
  workspace.value && service.value ? 'cp.read.' + workspace.value.id + '.' + service.value.id : '',
)
const automatic = ref(false)
function readAccess() {
  automatic.value = !!accessKey.value && localStorage.getItem(accessKey.value) === 'automatic'
}
watch(accessKey, readAccess, { immediate: true, flush: 'sync' })
function changeAccess(value: boolean) {
  if (!accessKey.value) return
  if (value) localStorage.setItem(accessKey.value, 'automatic')
  else localStorage.removeItem(accessKey.value)
  automatic.value = value
}
function syncAccess(e: StorageEvent) {
  if (e.key === accessKey.value || e.key === null) readAccess()
}
const settingsPage = ref<'models' | 'advanced'>('models')
const editProvider = ref('')
function settings(page: 'models' | 'advanced' = 'models', provider = '') {
  editProvider.value = provider
  settingsPage.value = page
  show('settings')
}
function useModel(selected: ModelChoice) {
  pickModel(selected)
  close()
  askBox.value?.focus()
}
const text = computed({
  get: () => drafts[draftKey.value] || '',
  set: (value: string) => (drafts[draftKey.value] = value),
})
const running = computed(() => !!current.value && isActive(current.value))
const scopeMissing = computed(() =>
  !catalog.value
    ? []
    : selectedFiles.value.filter(
        (p) =>
          !catalog.value?.files.some((file) => (isFolder(p) ? file.path.startsWith(p) : file.path === p)),
      ),
)
const recent = computed(() => conversations.value.filter((h) => h.workspace_id === workspace.value?.id))
const hasArchive = computed(() =>
  heads.value.some((h) => !spaces.value.some((w) => w.id === h.workspace_id)),
)
const hasChanges = computed(() => heads.value.some((h) => h.patch))
const leaves = computed(() => new Set(conversations.value.map((h) => h.id)))
watch(heads, (next, old) => {
  // Also refresh this tab's catalog after a decision made in another tab or an older turn.
  const revisions = new Map(old.map((h) => [h.id, h.revision]))
  if (
    workspace.value &&
    next.some(
      (h) =>
        h.workspace_id === workspace.value?.id &&
        (h.patch?.status === 'applied' || h.patch?.status === 'reverted') &&
        revisions.get(h.id) !== h.revision,
    )
  )
    void loadFiles()
  if (next.length >= old.length) return
  const kept = new Set(next.map((h) => h.id))
  for (const h of old)
    if (!kept.has(h.id)) {
      delete drafts[h.id]
      clearChoice(h.id)
      if (usageTask.value?.id === h.id) usageTask.value = undefined
    }
  if (!current.value && dialog.value === 'context') close()
  if (!current.value && (target.value?.op || reviewId.value)) closeFiles()
  if (!hasChanges.value) changesOnly.value = false
})
const results = computed(() => {
  const query = search.value.trim().toLocaleLowerCase()
  const entries = changesOnly.value
    ? heads.value.filter((h) => h.patch)
    : query
      ? heads.value
      : conversations.value
  return entries.filter((h) => {
    const project = spaces.value.find((w) => w.id === h.workspace_id)
    if (archive.value ? project : !project) return false
    return !query || [project?.name || '', h.title].join(' ').toLocaleLowerCase().includes(query)
  })
})
const turns = computed(() => (current.value ? [...previous.value, current.value] : []))
const reviewRun = computed<Run | undefined>((last) => {
  // Keep the diff mounted and locked if a stale thread needs to be reloaded.
  if (loading.value && last?.id === reviewId.value && last.workspace_id === workspace.value?.id) return last
  return turns.value.find((run) => run.id === reviewId.value)
})
const parent = computed(() =>
  current.value?.answer && current.value.status !== 'cancelled' ? current.value : previous.value.at(-1),
)
const runLabel = computed(() => {
  const run = current.value
  if (!run || !isActive(run)) return ''
  if (streamingText.value) return '正在生成回答'
  if (run.status === 'waiting' && run.rounds.at(-1)?.progress?.kind === 'pause')
    return small.value ? '已暂停' : '已暂停 · 等待选择'
  if (run.status === 'running' && (run.read_grant_id || run.allow_selected || run.allow_project))
    return '分析中 · 已允许本次读取'
  return statusText[run.status]
})
const policy = ref<Policy>({ ...defaultPolicy })
const limit = ref(4)
try {
  const saved = JSON.parse(localStorage.getItem('cp.settings') || 'null')
  if (
    saved?.policy &&
    ['compact', 'truncate', 'full'].includes(saved.policy.strategy) &&
    [3, 4, 6, 8, 12].includes(saved.limit)
  ) {
    policy.value = { ...defaultPolicy, ...saved.policy }
    limit.value = saved.limit
  }
} catch {
  /* use defaults */
}
const canSend = computed(
  () => !!workspace.value && !active.value && !catalogError.value && !reading.value && !!catalog.value,
)
const boxProps = computed(() => ({
  providers: providers.value,
  choice: choice.value,
  offline: !!setup.value?.offline,
  configured: !!service.value?.configured,
  selected: selectedFiles.value,
  paths: pickerPaths.value,
  selectedCount: catalog.value?.files.filter((f) => includesPath(selectedFiles.value, f.path)).length || 0,
  project: workspace.value?.name || '',
  canPropose: canPropose.value,
  automatic: automatic.value,
  online: online.value,
  busy: busy.value,
  canSend: canSend.value,
  missing: scopeMissing.value,
  previousProvider: parent.value?.provider,
  limit: limit.value,
  policy: policy.value,
}))
const pickerPaths = computed(() => {
  const files = catalog.value?.files || []
  const priority =
    /^(readme(\..+)?|package\.json|pom\.xml|pyproject\.toml|cargo\.toml|go\.mod|build\.gradle|main\.\w+|index\.\w+|app\.\w+|requirements\.txt|run\.py)$/i
  return [
    ...files.filter((f) => priority.test(f.path)).map((f) => f.path),
    ...folders(files.map((f) => f.path)),
    ...files.filter((f) => !priority.test(f.path)).map((f) => f.path),
  ]
})
const retryFolder = computed(() => {
  const task = current.value
  if (
    !task?.error ||
    task.status !== 'failed' ||
    selectedFiles.value.length ||
    (text.value && text.value !== task.goal)
  )
    return
  return leadingFolder(task.goal, pickerPaths.value)
})
function useRetryFolder() {
  if (!current.value || !retryFolder.value) return
  selectFiles([retryFolder.value])
  edit(current.value.goal)
}
const starters = [
  {
    label: '梳理项目',
    icon: Workflow,
    prompt: '梳理这个项目的目录结构、主要模块和启动入口，说明一次典型请求的处理流程，并标出关键文件。',
  },
  {
    label: '排查报错',
    icon: Bug,
    prompt: '请结合项目代码，分析以下报错的原因，并给出修复方案和验证步骤。\n\n',
  },
  {
    label: '代码审查',
    icon: FileCode2,
    prompt: '请检查代码中的逻辑错误、边界条件和潜在风险，按严重程度列出问题、文件位置和修改建议。',
  },
]
function resize() {
  small.value = narrow.matches
  canSplit.value = splitScreen.matches
  drawer.value = false
}
function toggleSide() {
  if (landing.value) return
  if (small.value) {
    drawer.value = !drawer.value
    return
  }
  collapsed.value = !collapsed.value
  localStorage.setItem('cp.collapsed', collapsed.value ? 'yes' : 'no')
}
function theme() {
  dark.value = !dark.value
  localStorage.setItem('cp.theme', dark.value ? 'dark' : 'light')
}
function show(d: typeof dialog.value) {
  drawer.value = false
  dialog.value = d
  if (d === 'search') {
    search.value = ''
    changesOnly.value = false
    archive.value = !spaces.value.length && hasArchive.value
    nextTick(() => searchInput.value?.focus())
  }
}
function close() {
  dialog.value = ''
}
function showContext(run: Run) {
  usageTask.value = run
  show('context')
}
// Opening the reader reflows long answers. Keep the clicked reference at the same height.
function keepReference(button?: HTMLElement) {
  const main = viewport.value
  if (!main || !button || !main.contains(button) || !canSplit.value) return
  const { top, bottom } = button.getBoundingClientRect()
  const bounds = main.getBoundingClientRect()
  if (bottom < bounds.top || top > bounds.bottom) return
  // Reflow can fire a scroll event before ResizeObserver sees the new width.
  const followEnd = stickToEnd && !!button.closest('.references')
  return () => {
    if (!main.contains(button)) return
    if (followEnd) return latest()
    main.scrollTop += button.getBoundingClientRect().top - top
    trackPosition()
  }
}
function showSource(file: FileTarget, button: HTMLElement) {
  const restore = !panel.value && keepReference(button)
  sourceButton = button
  reviewId.value = ''
  target.value = file
  if (restore) nextTick(restore)
  if (!canSplit.value || button.matches(':focus-visible'))
    nextTick(() => document.querySelector<HTMLElement>('.files-pane')?.focus({ preventScroll: true }))
}
function showReview(run: Run, button?: HTMLElement) {
  if (!run.patch || run.workspace_id !== workspace.value?.id) return
  const restore = !panel.value && keepReference(button)
  sourceButton = button
  readingSource.value = undefined
  target.value = undefined
  reviewId.value = run.id
  if (restore) nextTick(restore)
  if (!canSplit.value || button?.matches(':focus-visible'))
    nextTick(() => document.querySelector<HTMLElement>('.patch-pane')?.focus({ preventScroll: true }))
}
function autoReview(run: Run) {
  // Follow new proposals in an automatically opened pane, without taking over a reader's choice.
  if (canSplit.value && !target.value && !expanded.value && !sourceButton && reviewId.value !== run.id)
    showReview(run)
}
watch(current, (run, prior) => {
  if (run?.patch?.status === 'pending' && prior?.id === run.id && isActive(prior)) autoReview(run)
})
watch([loading, reviewRun], ([pending, run]) => {
  if (!pending && reviewId.value && !run) closeFiles()
})
function files() {
  if (!workspace.value) return
  sourceButton = undefined
  reviewId.value = ''
  readingSource.value = undefined
  target.value = { path: '' }
}
function closeFiles() {
  const button = sourceButton
  const restore = keepReference(button)
  const focus = coversChat.value || document.activeElement?.closest('.files-pane')
  sourceButton = undefined
  reviewId.value = ''
  readingSource.value = undefined
  target.value = undefined
  expanded.value = false
  if (restore) nextTick(restore)
  if (button && focus) nextTick(() => button.focus({ preventScroll: true }))
}
async function loadFiles() {
  const id = ++catalogId
  const w = workspace.value
  catalog.value = undefined
  catalogError.value = ''
  reading.value = !!w
  if (!w) return
  try {
    const data = await request<Catalog>('workspaces/' + w.id + '/files')
    if (id === catalogId) catalog.value = data
  } catch (e) {
    if (id === catalogId) catalogError.value = missingText(e)
  } finally {
    if (id === catalogId) reading.value = false
  }
}
watch(
  () => workspace.value?.id,
  () => {
    closeFiles()
    void loadFiles()
  },
)
function project(w: Workspace) {
  show('')
  browse(w)
  closeFiles()
  void nextTick(() => viewport.value?.scrollTo(0, 0))
}
function fresh() {
  if (dialog.value || busy.value) return
  drawer.value = false
  if (!workspace.value && spaces.value.length) project(spaces.value[0])
  else browse(workspace.value)
  closeFiles()
  nextTick(() => {
    askBox.value?.focus()
    viewport.value?.scrollTo(0, 0)
  })
}
async function open(id: string) {
  show('')
  closeFiles()
  await choose(id)
}
async function openResult(id: string) {
  const review = changesOnly.value
  await open(id)
  if (review && current.value?.id === id) showReview(current.value)
}
watch(
  [loading, () => current.value?.id, () => current.value?.revision, streamingText],
  ([isLoading, id, , draft], [wasLoading, oldId, , previousDraft]) => {
    const v = viewport.value
    if (isLoading || !v || !current.value) return
    const sameRun = !wasLoading && id === oldId
    if (sameRun && current.value.patch && current.value.patch.status !== 'pending') return
    // Preserve a reader's position on both streamed and one-shot results.
    if (sameRun && (draft || previousDraft || (!stickToEnd && current.value.answer))) {
      if (stickToEnd) latest()
      else trackPosition()
      return
    }
    const response = v.querySelector<HTMLElement>('.exchange:last-child .assistant')
    if (isActive(current.value) || !response || response.offsetHeight < v.clientHeight - 32) {
      v.scrollTop = v.scrollHeight
    } else {
      // Only scroll the conversation. An expanded trace can be taller than the whole viewport.
      const start = response.querySelector<HTMLElement>('.trace ~ .answer') ?? response
      const inset = parseFloat(getComputedStyle(response).scrollMarginTop)
      v.scrollTop += start.getBoundingClientRect().top - v.getBoundingClientRect().top - inset
    }
    trackPosition()
  },
  { flush: 'post' },
)
function edit(value: string) {
  text.value = value
  askBox.value?.focus()
}
function saveSettings(next: Policy, max: number) {
  policy.value = next
  limit.value = max
  localStorage.setItem('cp.settings', JSON.stringify({ policy: next, limit: max }))
  close()
  askBox.value?.focus()
}
let fingerprint = ''
let requestKey = ''
async function submit(allowSelected: boolean, history: HistoryChoice) {
  const selected = choice.value
  const w = workspace.value
  const draft = text.value
  if (
    !w ||
    !canSend.value ||
    !draft.trim() ||
    !online.value ||
    busy.value ||
    scopeMissing.value.length ||
    setup.value?.offline
  )
    return
  if (!service.value?.configured || !selected) return settings()
  // A regular Enter never opts a previous exchange into a different service.
  const cross = !!parent.value && parent.value.provider !== selected.provider
  if (cross && history === 'same-provider') return
  if (!cross && history !== 'same-provider') return
  const data: NewTask = {
    intent: canPropose.value ? 'auto' : 'ask',
    provider: selected.provider,
    model: selected.model,
    share_history: history === 'share',
    workspace_id: w.id,
    goal: draft.trim(),
    selected_files: [...selectedFiles.value],
    max_calls: limit.value,
    context: { ...policy.value },
    parent_id: history === 'new' ? null : parent.value?.id || null,
    allow_selected: (allowSelected || automatic.value) && !!selectedFiles.value.length,
    allow_project: automatic.value && !selectedFiles.value.length,
    consent: true,
    request_id: '',
  }
  const details = JSON.stringify(data)
  if (fingerprint !== details || !requestKey) requestKey = crypto.randomUUID()
  fingerprint = details
  const key = draftKey.value
  const submittedId = await create({ ...data, request_id: requestKey })
  if (submittedId) {
    requestKey = ''
    if (drafts[key] === draft) drafts[key] = ''
    // A late response for an identical prompt may belong to a different conversation.
    if (current.value?.id === submittedId && current.value.patch?.status === 'pending')
      autoReview(current.value)
    clearChoice(key)
  }
}
function key(e: KeyboardEvent) {
  if (dialog.value || e.isComposing || e.keyCode === 229) return
  if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === 'f' && workspace.value) {
    e.preventDefault()
    drawer.value = false
    files()
    return
  }
  if (e.key === 'Escape') {
    if (drawer.value) drawer.value = false
    else if (panel.value) closeFiles()
    return
  }
  if ((e.ctrlKey || e.metaKey) && ['k', 'p', 'b'].includes(e.key.toLowerCase())) {
    e.preventDefault()
    if (e.key.toLowerCase() === 'k') fresh()
    if (e.key.toLowerCase() === 'p') show('search')
    if (e.key.toLowerCase() === 'b') toggleSide()
  }
}
onMounted(() => {
  sizeObserver = new ResizeObserver(() => {
    if (!current.value || loading.value) return
    if (stickToEnd) latest()
    else trackPosition()
  })
  if (viewport.value) sizeObserver.observe(viewport.value)
  narrow.addEventListener('change', resize)
  splitScreen.addEventListener('change', resize)
  document.addEventListener('selectionchange', trackSelection)
  window.addEventListener('keydown', key)
  window.addEventListener('storage', syncAccess)
})
onUnmounted(() => {
  sizeObserver?.disconnect()
  narrow.removeEventListener('change', resize)
  splitScreen.removeEventListener('change', resize)
  document.removeEventListener('selectionchange', trackSelection)
  window.removeEventListener('keydown', key)
  window.removeEventListener('storage', syncAccess)
})
</script>

<template>
  <div class="shell" :class="{ 'rail-closed': !navShown, 'has-files': panel && canSplit }">
    <button v-if="small && drawer" class="scrim" aria-label="关闭侧栏" @click="drawer = false" />
    <ProjectNav
      v-if="navShown"
      :spaces="spaces"
      :workspace="workspace"
      :recent="recent"
      :active-id="current?.id"
      :busy="busy"
      :online="online"
      :dark="dark"
      :thread-title="threadTitle"
      @close="toggleSide"
      @fresh="fresh"
      @search="show('search')"
      @settings="settings()"
      @theme="theme"
      @projects="show('projects')"
      @pick="project"
      @open="open"
      @remove="removeConversation"
    >
      <div ref="navUndo" class="undo-host" />
    </ProjectNav>
    <div class="desk" :inert="small && drawer">
      <header class="topbar">
        <CodePilotBrand v-if="landing" />
        <template v-else>
          <template v-if="!navShown || small">
            <button class="icon" aria-label="展开侧栏" title="展开侧栏 · Ctrl B" @click="toggleSide">
              <Menu v-if="small" /><PanelLeft v-else />
            </button>
            <button
              class="workspace-switch"
              aria-label="切换项目"
              @click="show('projects')"
              :disabled="!online"
              :title="workspace?.path"
            >
              <Folder v-if="!small" /><span>{{ workspace?.name || '历史对话' }}</span
              ><ChevronDown />
            </button>
            <ChevronRight class="crumb" v-if="!small" />
          </template>
          <span class="page-name" :title="current ? threadTitle(current) : undefined">
            {{ current ? threadTitle(current) : '新对话' }}
          </span>
        </template>
        <div class="grow" />
        <span
          class="connection"
          :class="{ disconnected: !online }"
          :title="online ? '本地服务已连接' : '正在重新连接本机服务'"
          ><span class="state-dot" :class="{ amber: !online }" /><span>{{
            online ? '已连接' : '重连中'
          }}</span></span
        >
        <button
          v-if="current"
          class="icon usage-icon"
          title="上下文与用量"
          aria-label="上下文与用量"
          @click="showContext(current)"
        >
          <Gauge />
        </button>
        <button
          v-if="!landing && !navShown"
          class="icon"
          aria-label="新建对话"
          title="新建对话 · Ctrl K"
          @click="fresh"
        >
          <SquarePen />
        </button>
        <button
          v-if="workspace"
          class="toggle-files"
          :aria-pressed="!!target"
          aria-label="项目文件"
          title="项目文件 · Ctrl Shift F"
          @click="target ? closeFiles() : files()"
        >
          <PanelRight /><span>项目文件</span>
          <span v-if="catalog" class="project-kind"
            >{{ fmt(catalog.files.length) }}{{ catalog.limited ? '+' : ''
            }}<span class="sr-only"> 个文件</span></span
          >
        </button>
        <template v-else-if="landing">
          <button
            v-if="hasArchive"
            class="icon"
            aria-label="搜索对话"
            title="搜索对话"
            @click="show('search')"
          >
            <Search />
          </button>
          <button class="icon" aria-label="模型设置" title="设置" @click="settings()" :disabled="!setup">
            <Settings />
          </button>
          <button
            class="icon"
            :aria-label="dark ? '切换浅色' : '切换深色'"
            :title="dark ? '切换浅色' : '切换深色'"
            @click="theme"
          >
            <Sun v-if="dark" /><Moon v-else />
          </button>
        </template>
      </header>
      <div ref="deskUndo" class="undo-host desk-undo" />
      <div class="desk-body" :style="{ '--files-width': panelWidth ? panelWidth + 'px' : undefined }">
        <main ref="viewport" @scroll.passive="trackPosition" :inert="coversChat">
          <div v-if="error && !dialog" class="alert global" role="alert">
            <CircleAlert /><span>{{ error }}</span
            ><button class="icon" aria-label="关闭提示" @click="error = ''"><X /></button>
          </div>
          <button
            v-if="active && active.id !== current?.id && !submitting"
            class="return-running"
            @click="open(active.id)"
          >
            <LoaderCircle v-if="active.status === 'running'" class="spin" /><CircleAlert v-else />{{
              statusText[active.status]
            }}
            · 返回当前对话<ArrowRight />
          </button>
          <div v-if="!setup || loading" class="empty loading" role="status">
            <LoaderCircle class="spin" />正在打开…
          </div>
          <div class="welcome" v-else-if="!current && !workspace">
            <div class="welcome-content" @input="signal?.pulse()">
              <div class="intro">
                <SignalArt ref="signal" :suspended="coverIntro" />
                <h1>打开一个项目</h1>
              </div>
              <OpenProject v-if="online" @open="project" />
              <div v-else class="empty"><LoaderCircle class="spin" />连接本地服务…</div>
            </div>
          </div>
          <div v-else-if="workspace && !current" class="home">
            <div class="home-content" @input="signal?.pulse()">
              <div class="intro">
                <SignalArt ref="signal" :suspended="coverIntro" />
                <h1>从哪段代码开始？</h1>
              </div>
              <div v-if="catalogError" class="alert">
                <CircleAlert /><span>{{ catalogError }}</span>
                <button class="text-btn" @click="loadFiles">重试</button>
                <button class="text-btn" @click="show('projects')">切换项目</button>
              </div>
              <template v-else>
                <AskBox
                  :key="workspace.id"
                  ref="askBox"
                  v-model="text"
                  v-bind="boxProps"
                  @scope="selectFiles"
                  @access="changeAccess"
                  @files="files"
                  @send="submit"
                  @pick="useModel"
                  @settings="settings($event)"
                />
                <nav class="starters" aria-label="快捷提问" v-if="!text && !selectedFiles.length">
                  <button
                    v-for="item in starters"
                    :key="item.label"
                    :title="item.prompt"
                    @click="edit(item.prompt)"
                  >
                    <component :is="item.icon" />{{ item.label }}
                  </button>
                </nav>
              </template>
            </div>
          </div>
          <div v-else-if="current" class="conversation">
            <TraceView
              v-for="run in turns"
              :key="run.id"
              :task="run"
              :draft="run.id === current.id ? streamingText : ''"
              :providers="providers"
              :last="run.id === current.id"
              :reading-source="readingSource"
              :reviewing="reviewId === run.id"
              :retry-folder="run.id === current.id ? retryFolder : undefined"
              @retry-folder="useRetryFolder"
              :editable="!!workspace"
              :busy="busy || !online"
              @decide="decide"
              @progress="decideProgress"
              @cancel="cancel"
              @context="showContext"
              @source="showSource"
              @review="showReview"
              @edit="edit"
              @credentials="settings('models', $event)"
            />
          </div>
        </main>
        <button
          class="to-latest icon"
          v-if="current && !loading && showLatest && !coversChat"
          title="回到最新消息"
          aria-label="回到最新消息"
          @click="latest"
        >
          <ArrowDown />
        </button>
        <div class="reply" v-if="current && !loading" :inert="coversChat">
          <div class="reply-frame">
            <div v-if="running && (!workspace || catalogError)" class="running-strip">
              <span class="state-dot" :class="{ amber: current.status === 'waiting' }" />{{ runLabel }}
              <button
                class="secondary"
                :disabled="busy || !online"
                title="立即停止，保留已完成的操作。已发出的请求可能仍会计费。"
                @click="cancel(current.id)"
              >
                <Square />停止
              </button>
            </div>
            <div v-else-if="!workspace" class="running-strip">
              已归档的对话<button class="secondary" @click="show('projects')">打开项目</button>
            </div>
            <div v-else-if="catalogError" class="alert">
              {{ catalogError }}<button class="text-btn" @click="loadFiles">重试</button>
            </div>
            <AskBox
              v-else
              ref="askBox"
              v-model="text"
              v-bind="boxProps"
              :running-label="runLabel"
              @stop="cancel(current.id)"
              @scope="selectFiles"
              @access="changeAccess"
              @files="files"
              @send="submit"
              @pick="useModel"
              @settings="settings($event)"
            />
          </div>
        </div>
        <FileDivider v-if="panel && !coversChat" @width="panelWidth = $event" />
        <PatchReview
          v-if="reviewRun"
          :key="reviewRun.id"
          :run="reviewRun"
          :expanded="expanded"
          :blocked="!!active || busy || loading || !online"
          @updated="accept"
          @close="closeFiles"
          @expand="expanded = !expanded"
        />
        <ProjectView
          v-if="target"
          :smart-enabled="!!setup?.smart_search"
          :key="workspace?.id"
          :space="workspace"
          :selected="selectedFiles"
          :catalog="catalog"
          :loading="reading"
          :error="catalogError"
          :expanded="expanded"
          :target="target"
          :selection-locked="busy"
          @reading="readingSource = $event"
          @choose="selectFiles"
          @close="closeFiles"
          @expand="expanded = !expanded"
          @refresh="loadFiles"
        />
      </div>
    </div>
  </div>
  <Teleport :to="undoHost || 'body'">
    <Transition name="undo">
      <div v-if="removalCount && undoHost" class="undo-notice">
        <CircleCheck aria-hidden="true" />
        <span role="status" aria-atomic="true">{{
          removalCount === 1 ? '对话已删除' : `已删除 ${removalCount} 个对话`
        }}</span>
        <button class="undo-action" :disabled="busy || !online" @click="undoRemoval">
          {{ removalCount === 1 ? '撤销' : '全部撤销' }}
        </button>
        <button class="icon" aria-label="关闭删除提示" title="关闭" @click="dismiss"><X /></button>
      </div>
    </Transition>
  </Teleport>
  <WorkspaceDialog
    v-if="dialog === 'projects'"
    :spaces="spaces"
    :current="workspace"
    @close="close"
    @select="project"
  />
  <SettingsDialog
    v-if="dialog === 'settings' && setup"
    :setup="setup"
    :online="online"
    :policy="policy"
    :limit="limit"
    :initial-page="settingsPage"
    :edit-provider="editProvider"
    :choice="choice"
    :default-model="defaultModel"
    :locked="!!active"
    :has-project="!!workspace"
    @catalog="applyCatalog"
    @default="setDefault"
    @pick="useModel"
    @save="saveSettings"
    @close="close"
  />
  <ContextDialog
    v-if="dialog === 'context' && usageTask"
    :task="usageTask.id === current?.id ? current : usageTask"
    :providers="providers"
    @close="close"
    @settings="settings('advanced')"
  />
  <ElDialog
    v-if="dialog === 'search'"
    :model-value="true"
    title="搜索对话"
    width="595px"
    align-center
    @opened="searchInput?.focus()"
    @close="close"
  >
    <div class="search-field">
      <Search /><input
        v-model="search"
        ref="searchInput"
        placeholder="搜索项目名或问题标题"
        aria-label="搜索全部对话"
        @keydown.enter="results.length && openResult(results[0].id)"
      />
    </div>
    <div class="history-filter" v-if="hasArchive || hasChanges">
      <button :aria-pressed="!archive && !changesOnly" @click="filterHistory('all')">项目对话</button>
      <button v-if="hasChanges" :aria-pressed="changesOnly" @click="filterHistory('changes')">
        变更记录
      </button>
      <button v-if="hasArchive" :aria-pressed="archive" @click="filterHistory('archived')">已归档</button>
    </div>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <div class="search-list">
      <div v-for="r in results" :key="r.id" class="search-entry">
        <button class="open-result" @click="openResult(r.id)">
          <GitPullRequest v-if="r.patch" /><MessageSquare v-else /><span
            ><strong>{{ search.trim() || changesOnly ? r.title : threadTitle(r) }}</strong
            ><small
              >{{ spaces.find((w) => w.id === r.workspace_id)?.name || '旧版对话' }} ·
              {{ date(r.created_at) }}</small
            ></span
          >
          <small :class="'status-' + r.status">{{
            r.patch ? patchStatus[r.patch.status] : statusText[r.status]
          }}</small>
        </button>
        <button
          v-if="leaves.has(r.id) && !isActive(r)"
          class="remove-chat icon"
          :disabled="busy || !online"
          :aria-label="'删除对话 ' + threadTitle(r)"
          title="删除对话"
          @click="$event.detail < 2 && removeConversation(r)"
        >
          <Trash2 />
        </button>
      </div>
      <div class="empty" v-if="!results.length">暂无匹配的对话</div>
    </div>
    <div ref="searchUndo" class="undo-host" />
  </ElDialog>
</template>
