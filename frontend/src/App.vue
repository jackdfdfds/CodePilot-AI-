<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref, shallowRef, watch, nextTick } from 'vue'
import { ElDialog } from 'element-plus/es/components/dialog/index'
import {
  ArrowRight,
  ArrowUpRight,
  Check,
  ChevronDown,
  ChevronRight,
  CircleAlert,
  Clipboard,
  Files,
  Folder,
  FolderOpen,
  FolderPlus,
  Gauge,
  History,
  LoaderCircle,
  Menu,
  MessageSquare,
  Moon,
  PanelLeft,
  PanelRight,
  Paperclip,
  Plus,
  Search,
  Settings2,
  Square,
  SquarePen,
  Sun,
  X,
} from '@lucide/vue'
import { useWorkbench, request } from './useWorkbench'
import {
  actionName,
  date,
  defaultPolicy,
  fmt,
  isActive,
  missingText,
  sizeText,
  statusText,
} from './present'
import type { Action, Catalog, NewTask, Policy, Run, Workspace } from './types'
import ProjectView from './ProjectView.vue'
import WorkspaceDialog from './WorkspaceDialog.vue'
import TaskDialog from './TaskDialog.vue'
import TraceView from './TraceView.vue'
import ContextDialog from './ContextDialog.vue'
import OpenProject from './OpenProject.vue'
import SettingsDialog from './SettingsDialog.vue'
import AskBox from './AskBox.vue'
import FileIcon from './FileIcon.vue'
import FlightArt from './FlightArt.vue'
import GitMark from './GitMark.vue'
import SourceCode from './SourceCode.vue'

const {
  setup,
  spaces,
  workspace,
  current,
  previous,
  heads,
  conversations,
  threadTitle,
  online,
  active,
  error,
  busy,
  loading,
  selectedFiles,
  selectFiles,
  browse,
  choose,
  create,
  decide,
  cancel,
  openId,
} = useWorkbench()
const dialog = ref<'' | 'settings' | 'context' | 'projects' | 'send' | 'search' | 'cancel' | 'source'>('')
const search = ref('')
const archive = ref(false)
const searchInput = ref<HTMLInputElement>()
const askBox = ref<InstanceType<typeof AskBox>>()
const viewport = ref<HTMLElement>()
const collapsed = ref(localStorage.getItem('cp.collapsed') === 'yes')
const narrow = window.matchMedia('(max-width: 940px)')
const small = ref(narrow.matches)
const drawer = ref(false)
const navShown = computed(() => (small.value ? drawer.value : !collapsed.value))
const dark = ref(document.documentElement.dataset.theme === 'dark')
const panel = ref(false)
const expanded = ref(false)
const target = ref({ path: '', line: 0 })
const snapshot = shallowRef<{ op: Action; line: number }>()
const usageTask = shallowRef<Run>()
const catalog = shallowRef<Catalog>()
const catalogError = ref('')
const reading = ref(false)
let catalogId = 0
const copied = ref('')
const sending = shallowRef<NewTask>()
const drafts = reactive<Record<string, string>>({})
const draftKey = computed(() => openId.value || workspace.value?.id || '')
const text = computed({
  get: () => drafts[draftKey.value] || '',
  set: (value: string) => (drafts[draftKey.value] = value),
})
const running = computed(() => !!current.value && isActive(current.value))
const scopeMissing = computed(() =>
  !catalog.value
    ? []
    : selectedFiles.value.filter((p) => !catalog.value?.files.some((file) => file.path === p)),
)
const recent = computed(() => conversations.value.filter((h) => h.workspace_id === workspace.value?.id))
const hasArchive = computed(() =>
  heads.value.some((h) => !spaces.value.some((w) => w.id === h.workspace_id)),
)
const results = computed(() => {
  const query = search.value.trim().toLocaleLowerCase()
  const entries = query ? heads.value : conversations.value
  return entries.filter((h) => {
    const project = spaces.value.find((w) => w.id === h.workspace_id)
    if (archive.value ? project : !project) return false
    return !query || [project?.name || '', h.title].join(' ').toLocaleLowerCase().includes(query)
  })
})
const turns = computed(() => (current.value ? [...previous.value, current.value] : []))
const parent = computed(() => (current.value?.answer ? current.value : previous.value.at(-1)))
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
  model: setup.value?.model || 'deepseek-chat',
  configured: !!setup.value?.deepseek_enabled,
  selected: selectedFiles.value,
  online: online.value,
  busy: busy.value,
  canSend: canSend.value,
  missing: scopeMissing.value,
  follow: !!parent.value,
}))
const topFiles = computed(() => {
  const files = catalog.value?.files || []
  const priority =
    /^(readme(\..+)?|package\.json|pom\.xml|pyproject\.toml|cargo\.toml|go\.mod|build\.gradle|main\.\w+|index\.\w+|app\.\w+|requirements\.txt|run\.py)$/i
  return [
    ...files.filter((f) => priority.test(f.path)),
    ...files.filter((f) => !priority.test(f.path)),
  ].slice(0, 4)
})
function alert(message: string) {
  error.value = message
}
function resize() {
  small.value = narrow.matches
  drawer.value = false
}
function toggleSide() {
  if (small.value) {
    drawer.value = !drawer.value
    return
  }
  collapsed.value = !collapsed.value
  localStorage.setItem('cp.collapsed', collapsed.value ? 'yes' : 'no')
}
function theme() {
  dark.value = !dark.value
  document.documentElement.dataset.theme = dark.value ? 'dark' : 'light'
  localStorage.setItem('cp.theme', document.documentElement.dataset.theme)
}
function show(d: typeof dialog.value) {
  drawer.value = false
  dialog.value = d
  if (d === 'search') {
    search.value = ''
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
function showSource(op: Action, line: number) {
  snapshot.value = { op, line }
  show('source')
}
function files(path = '', line = 0) {
  if (!workspace.value) return
  panel.value = true
  target.value = { path, line }
}
function closeFiles() {
  panel.value = false
  expanded.value = false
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
watch([loading, () => current.value?.id, () => current.value?.revision], async () => {
  if (loading.value || !current.value) return
  await nextTick()
  const v = viewport.value
  if (!v || !current.value) return
  const response = v.querySelector<HTMLElement>('.exchange:last-child .assistant')
  if (isActive(current.value) || !response || response.offsetHeight < v.clientHeight - 32) {
    v.scrollTop = v.scrollHeight
  } else {
    // Reopening a long answer should show its first paragraph, including after a reload.
    response.scrollIntoView({ block: 'start' })
  }
})
function toggleFile(path: string) {
  if (selectedFiles.value.includes(path)) selectFiles(selectedFiles.value.filter((f) => f !== path))
  else if (selectedFiles.value.length < 12) selectFiles([...selectedFiles.value, path])
  else alert('每次最多选择 12 个文件。')
}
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
function prepare() {
  if (!workspace.value || !canSend.value || !text.value.trim() || !online.value || busy.value) return
  const data = {
    workspace_id: workspace.value.id,
    goal: text.value.trim(),
    selected_files: [...selectedFiles.value],
    max_calls: limit.value,
    context: { ...policy.value },
    parent_id: parent.value?.id || null,
    allow_selected: false,
    consent: false,
    request_id: '',
  }
  sending.value = data
  error.value = ''
  show('send')
}
async function submit(data: NewTask) {
  if (!canSend.value || busy.value) return
  const details = JSON.stringify(data)
  if (fingerprint !== details || !requestKey) requestKey = crypto.randomUUID()
  fingerprint = details
  const key = draftKey.value
  if (await create({ ...data, request_id: requestKey })) {
    requestKey = ''
    drafts[key] = ''
    close()
    if (small.value) closeFiles()
  }
}
async function stop() {
  if (current.value && (await cancel(current.value.id))) close()
}
async function copyPath() {
  if (!workspace.value) return
  try {
    await navigator.clipboard.writeText(workspace.value.path)
    copied.value = '已复制'
  } catch {
    copied.value = '复制失败'
  }
  window.setTimeout(() => (copied.value = ''), 1500)
}
function key(e: KeyboardEvent) {
  if (dialog.value) return
  if (e.key === 'Escape') {
    if (drawer.value) drawer.value = false
    else closeFiles()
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
  narrow.addEventListener('change', resize)
  window.addEventListener('keydown', key)
})
onUnmounted(() => {
  narrow.removeEventListener('change', resize)
  window.removeEventListener('keydown', key)
})
</script>

<template>
  <div
    class="shell"
    :class="{ 'rail-closed': !navShown, 'has-files': panel, 'max-files': panel && expanded }"
  >
    <button v-if="small && drawer" class="scrim" aria-label="关闭侧栏" @click="drawer = false" />
    <aside v-show="navShown" class="sidebar" aria-label="导航栏">
      <div class="brand">
        <img src="/pilot.svg" alt="" width="32" height="32" /><strong>CodePilot</strong
        ><span class="grow" /><button
          class="icon"
          aria-label="收起侧栏"
          title="收起侧栏 · Ctrl B"
          @click="toggleSide"
        >
          <PanelLeft />
        </button>
      </div>
      <nav class="shortcuts">
        <button class="new-chat" @click="fresh" :disabled="busy">
          <SquarePen />新建对话<kbd>Ctrl K</kbd>
        </button>
        <button class="nav-btn" @click="show('search')"><Search />搜索对话<kbd>Ctrl P</kbd></button>
      </nav>
      <section class="projects-nav">
        <div class="nav-label">
          项目<button
            class="icon"
            aria-label="添加项目"
            title="添加项目"
            :disabled="!online"
            @click="show('projects')"
          >
            <Plus />
          </button>
        </div>
        <div class="project-list">
          <button
            v-for="w in spaces"
            :key="w.id"
            :class="['nav-btn', { selected: w.id === workspace?.id }]"
            :title="w.path"
            @click="project(w)"
          >
            <GitMark v-if="w.kind === 'github'" /><FolderOpen v-else-if="w.id === workspace?.id" /><Folder
              v-else
            /><span>{{ w.name }}</span
            ><span class="current-dot" v-if="workspace?.id === w.id" />
          </button>
          <button v-if="!spaces.length" class="nav-btn" :disabled="!online" @click="show('projects')">
            <FolderPlus />打开项目
          </button>
        </div>
      </section>
      <section class="history-nav">
        <div class="nav-label">
          最近对话<button class="icon" title="全部对话" aria-label="全部对话" @click="show('search')">
            <History />
          </button>
        </div>
        <nav class="chat-list" aria-label="最近对话">
          <button
            class="nav-btn"
            v-for="h in recent"
            :key="h.id"
            :aria-current="current?.id === h.id ? 'page' : undefined"
            :title="[threadTitle(h), date(h.created_at), statusText[h.status]].join(' · ')"
            @click="open(h.id)"
          >
            <LoaderCircle v-if="h.status === 'running'" class="spin" /><span
              class="state-dot amber"
              v-else-if="h.status === 'waiting'"
            /><MessageSquare v-else />
            <span class="thread-info"
              ><span>{{ threadTitle(h) }}</span>
              <small :class="'status-' + h.status"
                >{{ date(h.created_at) }}<em>{{ statusText[h.status] }}</em></small
              ></span
            >
          </button>
          <p v-if="!recent.length" class="empty-history">暂无对话</p>
        </nav>
      </section>
      <div class="rail-footer">
        <button class="nav-btn" :disabled="!setup" @click="show('settings')"><Settings2 />设置</button>
        <button
          class="icon"
          :aria-label="dark ? '切换浅色' : '切换深色'"
          :title="dark ? '切换浅色' : '切换深色'"
          @click="theme"
        >
          <Sun v-if="dark" /><Moon v-else />
        </button>
      </div>
    </aside>
    <div class="desk" :inert="small && drawer">
      <header class="topbar">
        <button v-if="!navShown || small" class="icon" aria-label="展开侧栏" @click="toggleSide">
          <Menu v-if="small" /><PanelLeft v-else />
        </button>
        <button
          class="workspace-switch"
          aria-label="切换项目"
          @click="show('projects')"
          :disabled="!online"
        >
          <GitMark v-if="workspace?.kind === 'github'" /><Folder v-else /><span>{{
            workspace?.name || (current ? '历史对话' : '项目空间')
          }}</span
          ><ChevronDown />
        </button>
        <template v-if="workspace"
          ><span class="slash">/</span
          ><span class="page-name">{{ current ? threadTitle(current) : '新对话' }}</span></template
        >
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
        <button class="mobile-new icon" v-if="small" aria-label="新建对话" @click="fresh">
          <SquarePen />
        </button>
        <button
          v-if="workspace"
          class="toggle-files"
          :aria-pressed="panel"
          aria-label="项目文件"
          @click="panel ? closeFiles() : files()"
        >
          <PanelRight /><span>项目文件</span>
        </button>
        <button
          v-else
          class="icon"
          title="设置"
          aria-label="模型设置"
          @click="show('settings')"
          :disabled="!setup"
        >
          <Settings2 />
        </button>
      </header>
      <div class="desk-body">
        <main ref="viewport" :inert="small && panel">
          <div v-if="error && !dialog" class="alert global" role="alert">
            <CircleAlert /><span>{{ error }}</span
            ><button class="icon" aria-label="关闭提示" @click="error = ''"><X /></button>
          </div>
          <button
            v-if="active && active.id !== current?.id"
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
            <div class="welcome-content">
              <FlightArt />
              <h1>打开一个项目</h1>
              <p>选择代码仓库，开始和 CodePilot 对话。</p>
              <OpenProject v-if="online" @open="project" />
              <div v-else class="empty"><LoaderCircle class="spin" />连接本地服务…</div>
            </div>
          </div>
          <div v-else-if="workspace && !current" class="home">
            <section class="intro">
              <FlightArt />
              <div class="intro-text">
                <div class="project-kind">
                  <GitMark v-if="workspace.kind === 'github'" /><Folder v-else />{{
                    workspace.kind === 'github' ? 'GitHub 仓库' : '本地项目'
                  }}<i />{{
                    catalog
                      ? fmt(catalog.files.length) + (catalog.limited ? '+' : '') + ' 个文件'
                      : reading
                        ? '正在读取…'
                        : '暂不可用'
                  }}
                </div>
                <h1 :title="workspace.name">{{ workspace.name }}</h1>
                <div class="path-line">
                  <span :title="workspace.path">{{ workspace.path }}</span><button
                    class="icon"
                    title="复制项目路径"
                    aria-label="复制项目路径"
                    @click="copyPath"
                  >
                    <Check v-if="copied === '已复制'" /><Clipboard v-else /></button
                  ><small v-if="copied">{{ copied }}</small>
                </div>
              </div>
            </section>
            <div v-if="catalogError" class="alert">
              <CircleAlert /><span>{{ catalogError }}</span
              ><button class="text-btn" @click="loadFiles">重试</button
              ><button class="text-btn" @click="show('projects')">切换项目</button>
            </div>
            <AskBox
              v-else
              ref="askBox"
              v-model="text"
              v-bind="boxProps"
              @scope="selectFiles"
              @files="files()"
              @send="prepare"
              @settings="show('settings')"
            />
            <section v-if="catalog" class="quick-files">
              <header class="line-spread">
                <h2><Files />项目文件</h2>
                <button class="text-btn" @click="files()">查看全部<ChevronRight /></button>
              </header>
              <div v-for="file in topFiles" :key="file.path" class="file-link">
                <button class="file-open" :title="file.path" @click="files(file.path)">
                  <FileIcon :path="file.path" /><span>{{ file.path }}</span
                  ><ArrowUpRight />
                </button>
                <small>{{ sizeText(file.size) }}</small>
                <button
                  class="icon attach"
                  :aria-pressed="selectedFiles.includes(file.path)"
                  :aria-label="(selectedFiles.includes(file.path) ? '取消选择 ' : '添加 ') + file.path"
                  :title="selectedFiles.includes(file.path) ? '移除文件' : '添加到问题'"
                  @click="toggleFile(file.path)"
                >
                  <Check v-if="selectedFiles.includes(file.path)" /><Paperclip v-else />
                </button>
              </div>
            </section>
          </div>
          <div v-else-if="current" class="conversation">
            <TraceView
              v-for="run in turns"
              :key="run.id"
              :task="run"
              :last="run.id === current.id"
              :editable="!!workspace"
              :busy="busy || !online"
              @decide="decide"
              @context="showContext"
              @source="showSource"
              @edit="edit"
            />
          </div>
        </main>
        <div class="reply" v-if="current && !loading" :inert="small && panel">
          <div class="reply-frame">
            <div v-if="running" class="running-strip">
              <span class="state-dot" :class="{ amber: current.status === 'waiting' }" />{{
                statusText[current.status]
              }}<button class="secondary" :disabled="busy || !online" @click="show('cancel')">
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
              @scope="selectFiles"
              @files="files()"
              @send="prepare"
              @settings="show('settings')"
            />
          </div>
        </div>
        <ProjectView
          v-if="panel && workspace"
          :key="workspace.id"
          :space="workspace"
          :selected="selectedFiles"
          :catalog="catalog"
          :loading="reading"
          :error="catalogError"
          :expanded="expanded"
          :target="target"
          @choose="selectFiles"
          @close="closeFiles"
          @expand="expanded = !expanded"
          @refresh="loadFiles"
        />
      </div>
    </div>
  </div>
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
    @save="saveSettings"
    @close="close"
  />
  <ContextDialog
    v-if="dialog === 'context' && usageTask"
    :task="usageTask.id === current?.id ? current : usageTask"
    @close="close"
    @settings="show('settings')"
  />
  <TaskDialog
    v-if="dialog === 'send' && sending && workspace && setup"
    :space="workspace"
    :task="sending"
    :busy="busy"
    :online="online && !active"
    :output-limit="setup.output_limit"
    :error="error"
    @close="close"
    @submit="submit"
    @settings="show('settings')"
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
        @keydown.enter="results.length && open(results[0].id)"
      />
    </div>
    <div class="history-filter" v-if="hasArchive">
      <button :aria-pressed="!archive" @click="archive = false">项目对话</button>
      <button :aria-pressed="archive" @click="archive = true">已归档</button>
    </div>
    <div class="search-list">
      <button v-for="r in results" :key="r.id" @click="open(r.id)">
        <MessageSquare /><span
          ><strong>{{ search.trim() ? r.title : threadTitle(r) }}</strong
          ><small
            >{{ spaces.find((w) => w.id === r.workspace_id)?.name || '旧版对话' }} ·
            {{ date(r.created_at) }}</small
          ></span
        >
        <small :class="'status-' + r.status">{{ statusText[r.status] }}</small>
      </button>
      <div class="empty" v-if="!results.length">暂无匹配的对话</div>
    </div>
  </ElDialog>
  <ElDialog
    v-if="dialog === 'cancel'"
    :model-value="true"
    title="停止当前分析？"
    align-center
    width="410px"
    @close="close"
  >
    <p>会保留已完成的操作。已经发送的模型请求可能仍会计费。</p>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <template #footer
      ><button class="secondary" @click="close">返回</button
      ><button class="danger" :disabled="busy" @click="stop">确认停止</button></template
    >
  </ElDialog>
  <ElDialog
    v-if="dialog === 'source' && snapshot"
    :model-value="true"
    title="本次读取结果"
    align-center
    width="850px"
    @close="close"
  >
    <div class="snapshot" v-if="snapshot.op.tool === 'read_file'">
      <SourceCode
        :text="snapshot.op.result || ''"
        :filename="snapshot.op.file || ''"
        :start="snapshot.op.start_line || 1"
        :line="snapshot.line"
      />
    </div>
    <template v-else
      ><h3>{{ actionName(snapshot.op) }}</h3>
      <pre class="raw-result">{{ snapshot.op.result || '没有返回内容' }}</pre>
    </template>
    <template #footer>
      <button class="secondary" @click="close">关闭</button>
      <button
        v-if="workspace && snapshot.op.file"
        class="primary"
        @click="(files(snapshot.op.file, snapshot.line || snapshot.op.start_line || 1), close())"
      >
        <FolderOpen />查看当前文件
      </button>
    </template>
  </ElDialog>
</template>
