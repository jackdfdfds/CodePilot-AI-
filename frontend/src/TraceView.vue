<script setup lang="ts">
import {
  Activity,
  ArrowRight,
  Check,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  CircleAlert,
  CircleDashed,
  CircleX,
  Cpu,
  Database,
  FolderClosed,
  Gauge,
  ListTree,
  LockKeyhole as LockIcon,
  LoaderCircle,
  Pause,
  Play,
  RotateCcw,
  ShieldCheck,
  Square,
  TriangleAlert,
  Workflow,
  Zap,
} from '@lucide/vue'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { isReplay, isActive, fmt, modes, statusText, summarize, two, usage, strategies } from './present'
import type { Run, Round } from './types'
import ActionPanel from './ActionPanel.vue'
import OutputText from './OutputText.vue'

const props = defineProps<{ task: Run; online: boolean; busy: boolean; paused: boolean }>()
const emit = defineEmits<{
  decide: [task: string, id: string, allow: boolean, feedback: string]
  cancel: []
  new: []
  context: []
}>()
const replay = computed(() => isReplay(props.task))
const active = computed(() => isActive(props.task))
const token = computed(() => usage(props.task))
const actionCount = computed(() => props.task.rounds.reduce((n, step) => n + step.actions.length, 0))
const last = computed(() => Math.max(0, props.task.rounds.length - 1))
const saved = Number(sessionStorage.getItem('view:' + props.task.id))
const index = ref(
  replay.value && saved >= 1 && saved <= last.value + 1
    ? saved - 1
    : props.task.id === 'sample-repair'
      ? 4
      : props.task.id === 'sample-analysis'
        ? 1
        : last.value,
)
const follow = ref(true)
const step = computed(() => props.task.rounds[index.value])
const opIndex = ref(0)
const action = computed(() => step.value?.actions[opIndex.value])
const stepSummary = computed(() => (step.value ? summarize(step.value, props.task) : null))
const playing = ref(false)
const strip = ref<HTMLElement>()
const pending = computed(() => props.task.rounds.at(-1)?.actions.find((a) => a.status === 'waiting'))
const result = computed(() => index.value === last.value && props.task.answer)
let timer: number | undefined
let observer: ResizeObserver | undefined
let started = false

function selectPending() {
  opIndex.value = Math.max(0, step.value?.actions.findIndex((a) => a.status === 'waiting') ?? 0)
}
function scrollMarker() {
  const parent = strip.value
  const child = parent?.querySelector<HTMLElement>('[aria-current="step"]')
  if (child && parent && parent.scrollWidth > parent.clientWidth) {
    parent.scrollLeft = child.offsetLeft - (parent.clientWidth - child.clientWidth) / 2
  }
}
function select(n: number, auto = false) {
  if (n < 0 || n > last.value) return
  if (!auto) {
    playing.value = false
    started = true
  }
  index.value = n
  follow.value = n === last.value
  selectPending()
  if (replay.value) sessionStorage.setItem('view:' + props.task.id, String(n + 1))
  nextTick(scrollMarker)
}
function play() {
  if (playing.value) {
    playing.value = false
    return
  }
  if (index.value === last.value || !started) select(0)
  started = true
  playing.value = true
}
function key(e: KeyboardEvent) {
  if (
    !replay.value ||
    props.paused ||
    e.altKey ||
    e.metaKey ||
    e.ctrlKey ||
    (e.target as HTMLElement)?.matches('input,textarea,select')
  )
    return
  if (e.key === 'ArrowLeft') select(index.value - 1)
  if (e.key === 'ArrowRight') select(index.value + 1)
}
watch(playing, (on) => {
  window.clearInterval(timer)
  if (on)
    timer = window.setInterval(() => {
      if (document.hidden || props.paused) return
      if (index.value < last.value) select(index.value + 1, true)
      if (index.value === last.value) playing.value = false
    }, 2300)
})
watch(
  () => props.task.revision,
  () => {
    if (follow.value) {
      const before = index.value
      index.value = last.value
      if (pending.value || index.value !== before) selectPending()
      nextTick(scrollMarker)
    }
  },
)
watch(
  strip,
  (element) => {
    observer?.disconnect()
    if (element) {
      observer = new ResizeObserver(scrollMarker)
      observer.observe(element)
    }
  },
  { flush: 'post' },
)
onMounted(() => {
  selectPending()
  scrollMarker()
  window.addEventListener('keydown', key)
})
onBeforeUnmount(() => {
  observer?.disconnect()
  window.clearInterval(timer)
  window.removeEventListener('keydown', key)
})
function subtitle(s: Round) {
  if (s.usage) return fmt(s.usage.prompt + s.usage.completion) + ' Token'
  if (s.kind === 'summary') return '上下文压缩'
  if (s.warning && !s.actions.length) return '未执行动作'
  if (!s.actions.length) return props.task.answer ? '最终答复' : '模型请求'
  const a = s.actions[0]
  if (s.actions.length > 1) return s.actions.length + ' 个文件'
  return {
    test: '单元测试',
    read_file: '读取文件',
    edit: '代码修改',
    submit: '任务结束',
    list_files: '目录浏览',
    search_code: '代码搜索',
    inspect: '路径检查',
  }[a.tool]
}
</script>

<template>
  <section class="task-head">
    <div class="heading">
      <div class="title-line">
        <h1>
          {{
            task.mode === 'deepseek'
              ? task.workspace_id === 'practice'
                ? '练习项目只读分析'
                : '项目只读分析'
              : task.title
          }}
        </h1>
        <span :class="['state', task.status]">
          <CheckCircle2 v-if="['completed', 'submitted'].includes(task.status)" />
          <LoaderCircle v-else-if="task.status === 'running'" class="spin" />
          <CircleDashed v-else-if="task.status === 'incomplete'" />
          <ShieldCheck v-else-if="task.status === 'waiting'" />
          <CircleX v-else />
          {{ statusText[task.status] }}
        </span>
      </div>
      <p v-if="task.title !== task.goal || !replay" class="goal">
        {{
          task.mode === 'demo'
            ? '逐项审批目录和源文件的读取请求，查看授权范围对分析结果的影响。'
            : task.goal
        }}
      </p>
      <div class="meta">
        <span :title="task.model"><Cpu />{{ modes[task.mode] }}</span>
        <span class="project-name" :title="task.project"><FolderClosed />{{ task.project }}</span>
        <span v-if="task.workspace_id !== 'practice'" :title="task.selected_files.join('\n')"
          ><LockIcon />{{
            task.selected_files.length ? '限定 ' + task.selected_files.length + ' 个文件' : '全部可用文件'
          }}</span
        >
        <span
          ><Workflow />{{ task.rounds.length }} 轮{{
            task.mode === 'replay' || task.mode === 'demo' ? '预设回复' : '调用'
          }}</span
        >
        <span><Zap />{{ actionCount }} 个动作</span>
        <span v-if="task.mode === 'demo'"><Database />本机练习 · 无计费</span>
        <span v-else :title="token.description"><Database />Token {{ token.label }}</span>
        <button v-if="task.context" class="context-chip" @click="emit('context')">
          <Gauge />{{ strategies[task.context.strategy] }} · {{ task.rounds.length }} /
          {{ task.max_calls }} 次<ChevronRight />
        </button>
      </div>
    </div>
    <div v-if="replay" class="playback" role="group" aria-label="回放控制">
      <button
        class="icon-btn"
        :disabled="!index"
        title="上一轮（←）"
        aria-label="上一轮"
        @click="select(index - 1)"
      >
        <ChevronLeft />
      </button>
      <button class="play" @click="play">
        <Pause v-if="playing" fill="currentColor" /><RotateCcw v-else-if="index === last" /><Play
          v-else
          fill="currentColor"
        />
        {{ playing ? '暂停' : index === last ? '重播' : '播放回放' }}
      </button>
      <button
        class="icon-btn"
        :disabled="index === last"
        title="下一轮（→）"
        aria-label="下一轮"
        @click="select(index + 1)"
      >
        <ChevronRight />
      </button>
    </div>
    <button v-else-if="active" class="secondary stop" :disabled="busy || !online" @click="emit('cancel')">
      <Square />停止任务
    </button>
    <button v-else class="secondary" @click="emit('new')"><ArrowRight />新建任务</button>
  </section>
  <button v-if="active && pending && action?.id !== pending.id" class="return-live" @click="select(last)">
    <ShieldCheck />有动作等待你审批，返回第 {{ last + 1 }} 轮 <ArrowRight />
  </button>
  <div v-if="task.error" class="notice error-box" role="alert"><CircleAlert />{{ task.error }}</div>
  <div v-if="task.status === 'cancelled'" class="notice">
    <CircleDashed />任务已停止。保留已完成的步骤，后续动作均未执行。
  </div>

  <div v-if="step && stepSummary" class="traces">
    <section class="surface timeline">
      <header class="block-h">
        <h2><ListTree />执行轨迹</h2>
        <span class="count">{{ two(index + 1) }} <i>/</i> {{ two(last + 1) }}</span>
      </header>
      <nav class="steps" ref="strip" aria-label="执行轮次">
        <button
          v-for="(s, i) in task.rounds"
          :key="s.number"
          class="step"
          :class="summarize(s, task).tone"
          :aria-label="'第 ' + s.number + ' 轮 ' + s.title"
          :aria-current="i === index ? 'step' : undefined"
          @click="select(i)"
        >
          <i class="dot">
            <Check v-if="summarize(s, task).tone === 'ok'" />
            <CircleX v-else-if="summarize(s, task).tone === 'error'" />
            <LoaderCircle v-else-if="summarize(s, task).tone === 'active'" class="spin" />
            <CircleAlert v-else-if="summarize(s, task).tone === 'wait'" />
            <CircleDashed v-else />
          </i>
          <span class="step-label">
            <span class="step-name"
              ><span>{{ two(i + 1) }}</span
              >{{ s.title }}</span
            >
            <span class="step-meta"
              >{{ subtitle(s) }}<i>·</i><em>{{ summarize(s, task).text }}</em></span
            >
          </span>
          <ChevronRight v-if="i === index" class="step-chevron" />
        </button>
      </nav>
    </section>

    <section class="surface detail">
      <header class="block-h">
        <h2><Activity />轮次详情</h2>
        <span class="detail-meta" v-if="step.usage"
          >输入 {{ fmt(step.usage.prompt) }} · 输出 {{ fmt(step.usage.completion) }} Token</span
        >
        <span class="detail-meta" v-else-if="replay"><LockIcon />只读回放</span>
        <span v-else class="detail-meta"><ShieldCheck />逐项审批</span>
      </header>
      <div class="detail-body" :key="step.number">
        <div class="step-title">
          <span class="n-tag">第 {{ step.number }} 轮</span>
          <h3>{{ step.title }}</h3>
        </div>
        <p v-if="step.note" class="step-note">{{ step.note }}</p>
        <button
          v-if="step.context && step.context.effect !== 'none'"
          class="context-change"
          @click="emit('context')"
        >
          <Gauge />{{
            step.context.effect === 'compact'
              ? '已压缩历史'
              : step.context.effect === 'truncate'
                ? '已截断历史'
                : '保留最近一轮'
          }}
          <span>约 {{ fmt(step.context.before) }} → {{ fmt(step.context.after) }} Token</span
          ><ChevronRight />
        </button>
        <div v-if="step.warning && step.warning !== task.error" class="notice warning">
          <TriangleAlert />{{ step.warning }}
        </div>
        <div v-if="step.actions.length > 1" class="op-picker" role="group" aria-label="轮内动作">
          <button
            v-for="(op, i) in step.actions"
            :key="op.id"
            :aria-pressed="i === opIndex"
            @click="opIndex = i"
          >
            <span :class="['recent-dot', op.status]"></span>{{ op.file || op.label }}
          </button>
        </div>
        <ActionPanel
          v-if="action"
          :key="action.id"
          :op="action"
          :task="task"
          :step="step"
          :busy="busy || !online"
          @decide="(id, allow, feedback) => emit('decide', task.id, id, allow, feedback)"
        />
        <OutputText
          v-else-if="step.summary"
          :label="task.mode === 'demo' ? '本机预设摘要' : '上下文摘要'"
          :text="step.summary"
          kind="answer"
        />
        <OutputText v-else-if="result" label="分析结果" :text="result" kind="answer" />
        <div v-else-if="task.status === 'running'" class="loading" role="status">
          <div class="spinner"></div>
          正在等待模型回复…
        </div>
        <div class="empty-step" v-else><CircleDashed />此轮没有执行工具动作</div>
      </div>
    </section>
  </div>
  <div v-else-if="active" class="surface loading">
    <div class="spinner"></div>
    正在启动任务…
  </div>
</template>
