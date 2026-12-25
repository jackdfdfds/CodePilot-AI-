<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref } from 'vue'
import { ElDialog } from 'element-plus/es/components/dialog/index'
import {
  ArrowRight,
  BookOpen,
  ChevronRight,
  ChevronsUpDown,
  Files,
  Gauge,
  CircleAlert,
  CircleCheck,
  Cpu,
  FileSearch,
  FlaskConical,
  Folder,
  History,
  KeyRound,
  Laptop,
  LockKeyhole,
  PanelLeft,
  Plus,
  Radio,
  Search,
  ShieldCheck,
  X,
} from '@lucide/vue'
import { date, isActive, isReplay, modes, statusText } from './present'
import { useWorkbench } from './useWorkbench'
import TaskDialog from './TaskDialog.vue'
import TraceView from './TraceView.vue'
import ProjectView from './ProjectView.vue'
import WorkspaceDialog from './WorkspaceDialog.vue'
import ContextDialog from './ContextDialog.vue'
import type { NewTask, Workspace, Policy } from './types'

const {
  setup,
  current,
  heads,
  active,
  online,
  error,
  busy,
  choose,
  create,
  decide,
  cancel,
  spaces,
  workspace,
  browse,
  browsing,
  selectedFiles,
  selectFiles,
} = useWorkbench()
const dialog = ref<'' | 'guide' | 'environment' | 'create' | 'stop' | 'workspace' | 'context'>('')
const preset = ref<Policy>()
const phone = window.matchMedia('(max-width: 940px)')
const narrow = ref(phone.matches)
const drawer = ref(false)
const compact = ref(false)
const filtering = ref(false)
const query = ref('')
const filterInput = ref<HTMLInputElement>()
const main = ref<HTMLElement>()
const recorded = computed(() => heads.value.filter(isReplay))
const history = computed(() =>
  heads.value.filter((h) => !isReplay(h) && h.workspace_id === workspace.value?.id),
)
const results = computed(() =>
  history.value.filter((h) => h.title.toLowerCase().includes(query.value.trim().toLowerCase())),
)
const shown = computed(() => (narrow.value ? drawer.value : !compact.value))

function toggleSearch() {
  filtering.value = !filtering.value
  if (filtering.value) nextTick(() => filterInput.value?.focus())
  else query.value = ''
}
function changeSize() {
  narrow.value = phone.matches
  drawer.value = false
}
function showInfo(section: 'guide' | 'environment') {
  drawer.value = false
  dialog.value = section
}
function closeCreate() {
  dialog.value = ''
  error.value = ''
}
function open(id: string) {
  drawer.value = false
  main.value?.scrollTo(0, 0)
  if (id !== current.value?.id) void choose(id)
}
function switchSpace(space: Workspace) {
  dialog.value = ''
  drawer.value = false
  query.value = ''
  filtering.value = false
  main.value?.scrollTo(0, 0)
  browse(space)
}
function practice(policy: Policy) {
  switchSpace(spaces.value.find((w) => w.kind === 'practice')!)
  taskButton()
  preset.value = policy
}
function taskButton() {
  preset.value = undefined
  if (active.value) {
    open(active.value.id)
    return
  }
  if (!setup.value || !online.value) return
  error.value = ''
  drawer.value = false
  dialog.value = 'create'
}
async function start(task: NewTask) {
  if (await create(task)) {
    dialog.value = ''
    query.value = ''
    main.value?.scrollTo(0, 0)
  }
}
async function stop() {
  if (current.value && (await cancel(current.value.id))) dialog.value = ''
}
function keydown(e: KeyboardEvent) {
  if (e.key === 'Escape' && !dialog.value) drawer.value = false
  if (
    dialog.value ||
    (e.target instanceof HTMLElement && e.target.matches('input,textarea,[contenteditable]'))
  )
    return
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault()
    taskButton()
  }
}
onMounted(() => {
  phone.addEventListener('change', changeSize)
  window.addEventListener('keydown', keydown)
})
onUnmounted(() => {
  phone.removeEventListener('change', changeSize)
  window.removeEventListener('keydown', keydown)
})
</script>

<template>
  <div class="shell" :class="{ hiddenRail: !shown }">
    <button
      v-if="narrow && drawer"
      type="button"
      class="scrim"
      aria-label="关闭侧栏"
      @click="drawer = false"
    ></button>
    <aside v-show="shown" class="rail" aria-label="任务导航">
      <div class="brand">
        <img src="/pilot.svg" alt="" width="33" height="33" />
        <strong>CodePilot</strong><span>AI</span>
        <button class="icon-btn" v-if="narrow" aria-label="收起侧栏" @click="drawer = false"><X /></button>
      </div>
      <button type="button" class="primary create" :disabled="!online && !active" @click="taskButton">
        <Radio v-if="active" /><Plus v-else />
        {{ active ? '查看当前任务' : '新建任务' }}
        <kbd>Ctrl K</kbd>
      </button>

      <div class="rail-heading">示例回放</div>
      <nav class="rail-list samples" aria-label="示例回放">
        <button
          v-for="h in recorded"
          :key="h.id"
          :aria-current="h.id === current?.id ? 'page' : undefined"
          @click="open(h.id)"
        >
          <FlaskConical v-if="h.mode === 'replay'" /><FileSearch v-else />
          <span>
            <strong>{{ h.mode === 'replay' ? '区间解析修复' : '项目文件分析' }}</strong>
            <small>{{ h.mode === 'replay' ? '离线回放' : 'DeepSeek 记录' }}</small>
          </span>
          <ChevronRight v-if="h.id === current?.id" />
        </button>
      </nav>

      <div class="rail-heading history-h">
        我的任务
        <button
          type="button"
          v-if="history.length"
          class="icon-btn"
          :aria-label="filtering ? '关闭搜索' : '搜索任务'"
          @click="toggleSearch"
        >
          <X v-if="filtering" /><Search v-else />
        </button>
      </div>
      <input
        v-if="filtering"
        v-model="query"
        ref="filterInput"
        class="filter"
        aria-label="筛选我的任务"
        placeholder="输入任务名称"
      />
      <nav class="rail-list recent" aria-label="我的任务">
        <div class="no-tasks" v-if="!history.length"><History /><span>还没有运行记录</span></div>
        <div class="no-tasks" v-else-if="!results.length">没有匹配的任务</div>
        <button
          v-for="h in results"
          :key="h.id"
          :aria-current="h.id === current?.id ? 'page' : undefined"
          :title="h.title"
          @click="open(h.id)"
        >
          <span class="recent-dot" :class="h.status"></span>
          <span
            ><strong>{{ h.title }}</strong>
            <small
              >{{ isActive(h) ? statusText[h.status] : modes[h.mode] }} ·
              {{ h.created_at ? date(h.created_at) : '' }}</small
            >
          </span>
        </button>
      </nav>

      <div class="rail-end">
        <button type="button" @click="showInfo('guide')"><BookOpen />使用指南</button>
        <button type="button" @click="showInfo('environment')">
          <Cpu />运行环境 <span v-if="setup">v{{ setup.version }}</span>
        </button>
      </div>
    </aside>

    <div class="workspace" :inert="drawer && narrow">
      <header class="bar">
        <button
          type="button"
          class="icon-btn"
          :aria-expanded="shown"
          aria-label="切换任务侧栏"
          @click="narrow ? (drawer = !drawer) : (compact = !compact)"
        >
          <PanelLeft />
        </button>
        <i class="bar-separator"></i>
        <span class="crumb">工作台</span><ChevronRight class="crumb-arrow" />
        <button
          class="project"
          :title="workspace?.path"
          aria-label="切换工作区"
          :disabled="!workspace || !online"
          @click="dialog = 'workspace'"
        >
          <Folder /><span>{{ workspace?.name || '加载中' }}</span
          ><ChevronsUpDown />
        </button>
        <button
          class="files-link"
          v-if="workspace && workspace.kind !== 'practice' && !browsing"
          @click="switchSpace(workspace)"
          aria-label="项目文件"
        >
          <Files /><span>项目文件</span>
        </button>
        <div class="bar-end">
          <button
            class="context-link"
            aria-label="上下文管理"
            title="上下文管理与策略对比"
            @click="dialog = 'context'"
          >
            <Gauge /><span>上下文</span>
          </button>
          <button
            v-if="narrow"
            type="button"
            aria-label="打开任务"
            @click="taskButton"
            class="icon-btn quick-create"
            :disabled="!online"
          >
            <Radio v-if="active" /><Plus v-else />
          </button>
          <button
            type="button"
            class="connection"
            :class="{ offline: !online }"
            @click="dialog = 'environment'"
          >
            <i></i>{{ online ? '本地服务已连接' : '正在连接' }}
          </button>
        </div>
      </header>

      <main ref="main">
        <div class="canvas">
          <div class="notice error-box" role="alert" v-if="error && !dialog">
            <CircleAlert /><span>{{ error }}</span>
            <button class="icon-btn" aria-label="关闭提示" @click="error = ''"><X /></button>
          </div>
          <button class="return-live" v-if="active && current?.id !== active.id" @click="open(active.id)">
            <Radio />{{ statusText[active.status] }} · 返回当前任务 <ArrowRight />
          </button>
          <ProjectView
            v-if="browsing && workspace"
            :key="workspace.id"
            :space="workspace"
            :selected="selectedFiles"
            :enabled="online"
            :active="!!active"
            @choose="selectFiles"
            @create="taskButton"
            @switch="dialog = 'workspace'"
          />
          <TraceView
            v-else-if="current"
            :key="current.id"
            :task="current"
            :online="online"
            :busy="busy"
            :paused="!!dialog || drawer"
            @decide="decide"
            @cancel="dialog = 'stop'"
            @context="dialog = 'context'"
            @new="taskButton"
          />
          <div v-else class="loading" role="status">
            <div class="spinner"></div>
            正在加载工作台
          </div>
        </div>
      </main>
    </div>
  </div>

  <WorkspaceDialog
    v-if="workspace && dialog === 'workspace'"
    :current="workspace"
    :spaces="spaces"
    @select="switchSpace"
    @close="dialog = ''"
  />
  <ContextDialog
    v-if="dialog === 'context'"
    :task="current"
    :can-practice="online && !active"
    @practice="practice"
    @close="dialog = ''"
  />
  <TaskDialog
    v-if="setup && workspace && dialog === 'create'"
    :setup="setup"
    :workspace="workspace"
    :selected-files="selectedFiles"
    :preset="preset"
    :busy="busy"
    :error="error"
    :online="online"
    @close="closeCreate"
    @start="start"
  />
  <ElDialog
    v-if="dialog === 'stop'"
    :model-value="true"
    width="420px"
    title="停止这次任务？"
    align-center
    @close="dialog = ''"
  >
    <p>已完成的步骤会保留。后续动作都将取消，已发给模型的请求可能仍会计费。</p>
    <p v-if="error" class="error-text">{{ error }}</p>
    <template #footer>
      <button type="button" class="secondary" @click="dialog = ''">继续任务</button>
      <button type="button" class="danger" :disabled="busy" @click="stop">确认停止</button>
    </template>
  </ElDialog>
  <ElDialog
    v-if="dialog === 'guide'"
    :model-value="true"
    width="515px"
    title="使用指南"
    align-center
    @close="dialog = ''"
  >
    <div class="help-grid">
      <div>
        <Folder />
        <div>
          <b>打开项目</b>
          <p>
            点击顶部工作区名称，选择本地文件夹或导入公开 GitHub 快照。勾选文件可限定本次任务的访问范围。
          </p>
        </div>
      </div>
      <div>
        <Gauge />
        <div>
          <b>管理上下文</b>
          <p>在新建任务中选择策略。点击顶部“上下文”核对用量、压缩前后变化，或运行免费的策略对比。</p>
        </div>
      </div>
      <div>
        <History />
        <div>
          <b>查看回放</b>
          <p>选一个示例，点击轮次查看结果，或使用左右方向键逐步浏览。回放只展示记录，不会执行历史命令。</p>
        </div>
      </div>
      <div>
        <ShieldCheck />
        <div>
          <b>练习审批</b>
          <p>新建任务并选择离线练习。你可以逐项同意、拒绝、填写反馈或停止任务。刷新后可接着审批。</p>
        </div>
      </div>
      <div>
        <KeyRound />
        <div>
          <b>使用 DeepSeek</b>
          <p>在后端配置 DEEPSEEK_API_KEY 后重启服务。每次运行前需确认发送范围。请勿把密钥粘贴到问题里。</p>
        </div>
      </div>
    </div>
    <template #footer><button class="primary" @click="dialog = ''">知道了</button></template>
  </ElDialog>
  <ElDialog
    v-if="dialog === 'environment'"
    :model-value="true"
    title="运行环境"
    width="490px"
    align-center
    @close="dialog = ''"
  >
    <div class="env-info">
      <div>
        <Laptop />本地服务 <strong>{{ online ? '已连接' : '正在重连' }}</strong>
      </div>
      <div>
        <Cpu />模型 <strong>{{ setup?.model || '未知' }}</strong>
      </div>
      <div>
        <KeyRound />后端密钥 <strong>{{ setup?.deepseek_enabled ? '已配置' : '未配置' }}</strong>
      </div>
      <div>
        <Folder />当前工作区 <strong>{{ workspace?.name }}</strong>
      </div>
      <div><LockKeyhole />工具权限 <strong>只读 · 逐项审批</strong></div>
    </div>
    <p class="env-hint"><CircleCheck />任务记录保存在本机 SQLite 中。离线练习和回放均不调用外部模型。</p>
    <template #footer><button class="secondary" @click="dialog = ''">关闭</button></template>
  </ElDialog>
</template>
