<script setup lang="ts">
import { computed, ref, onBeforeUnmount } from 'vue'
import {
  Check,
  Copy,
  ChevronRight,
  Code2,
  FileSearch,
  Folder,
  Gauge,
  LoaderCircle,
  RefreshCw,
  AlertCircle,
  Ban,
  Layers3,
  ArrowRight,
  ArrowUpRight,
  PenLine,
  GitPullRequest,
  Pause,
  Route,
} from '@lucide/vue'
import {
  actionName,
  patchStatus,
  modelLabel,
  providerLabel,
  fmt,
  isActive,
  readingRange,
  shortName,
  selectionLabel,
  statusText,
  usage,
} from './present'
import type { Run, Action, Decision, Provider, FileTarget, ProgressChoice, Round } from './types'
import ActionPanel from './ActionPanel.vue'
import CodePilotBrand from './CodePilotBrand.vue'
import FileIcon from './FileIcon.vue'
import { createAnswerRenderer } from './markdown'

const props = defineProps<{
  task: Run
  draft: string
  providers: Provider[]
  busy: boolean
  last: boolean
  editable: boolean
  readingSource?: string
  reviewing?: boolean
  retryFolder?: string
}>()
const emit = defineEmits<{
  decide: [id: string, action: string, decision: Decision]
  progress: [id: string, round: number, choice: ProgressChoice]
  cancel: [id: string]
  context: [run: Run]
  source: [file: FileTarget, button: HTMLElement]
  review: [task: Run, button: HTMLElement]
  edit: [value: string]
  retryFolder: []
  credentials: [provider: string]
}>()
const open = ref(false)
const copied = ref('')
const active = computed(() => isActive(props.task))
const ops = computed(() => props.task.rounds.flatMap((s) => s.actions))
const progress = computed(
  () => ops.value.filter((o) => ['done', 'rejected', 'failed'].includes(o.status)).length,
)
const waiting = computed(() => ops.value.find((a) => a.status === 'waiting'))
// Guard only the transition between actions, never delay the first decision.
const deciding = ref(false)
let unlock: number | undefined
function decide(action: string, decision: Decision) {
  if (deciding.value || props.busy || waiting.value?.id !== action) return
  deciding.value = true
  unlock = window.setTimeout(() => (deciding.value = false), 350)
  emit('decide', props.task.id, action, decision)
}
onBeforeUnmount(() => window.clearTimeout(unlock))
const reads = computed(() =>
  ops.value.filter((a) => a.tool === 'read_file' && a.status === 'done' && a.file && a.result),
)
const references = computed(() => {
  const unique = new Map<string, Action>()
  for (const op of reads.value) {
    const key = op.file + ':' + (op.start_line || 1)
    if (!unique.has(key)) unique.set(key, op)
  }
  const paths = [...new Set(reads.value.map((op) => op.file!))]
  return [...unique.values()].map((op) => {
    const path = op.file!
    const parts = path.split('/')
    let name = parts.pop()!
    while (parts.length && paths.some((p) => p !== path && (p === name || p.endsWith('/' + name))))
      name = parts.pop() + '/' + name
    return { op, path, name }
  })
})
const render = createAnswerRenderer()
const blocks = computed(() => render(props.task.answer || props.draft, reads.value, !!props.draft))
const errorText = computed(() =>
  props.task.error?.includes('该工具、路径或参数不在本次工作区授权范围内')
    ? '有一项文件查询未能完成。选择要分析的文件或目录后，可以重新提问。'
    : props.task.error,
)
const lastStep = computed(() => props.task.rounds.at(-1))
const paused = computed(() => {
  const step = lastStep.value
  return props.last &&
    props.task.status === 'waiting' &&
    step?.progress?.kind === 'pause' &&
    !step.progress.choice
    ? step
    : null
})
const remaining = computed(() => props.task.max_calls - (paused.value?.number || 0))
const lastActionStep = computed(() =>
  props.task.rounds
    .slice()
    .reverse()
    .find((s) => s.actions.length),
)
function rejectedProposal(step?: Round) {
  return step?.actions.find((op) => op.tool === 'propose_patch' && op.status === 'failed')
}
function continueLabel(step: Round) {
  if (rejectedProposal(step)) return '继续修正提案'
  if (props.task.max_calls - step.number > 1) return '继续查找'
  return props.task.intent === 'edit' ? '尝试生成修改' : '继续处理'
}
function progressLabel(step: Round) {
  const notice = step.progress
  if (notice?.kind === 'warning') return '已提醒模型调整方法'
  if (notice?.kind === 'recovered') return '已恢复'
  if (notice?.choice === 'answer') return '已选择直接回答'
  if (notice?.choice === 'continue') return '已选择' + continueLabel(step)
  return active.value ? '等待选择' : '任务已停止'
}
function chooseProgress(event: MouseEvent, choice: ProgressChoice | 'stop') {
  if (event.detail > 1 || !paused.value || props.busy) return
  if (choice === 'stop') emit('cancel', props.task.id)
  else emit('progress', props.task.id, paused.value.number, choice)
}
const operation = computed(() => ops.value.find((a) => a.status === 'approved'))
const loadingLabel = computed(() => {
  if (operation.value) return actionName(operation.value)
  if (lastStep.value?.kind === 'summary') return '正在压缩上下文…'
  const notice = lastActionStep.value?.progress
  if (notice?.choice === 'answer') return '正在根据已有信息回答…'
  if (rejectedProposal(lastActionStep.value)) return '正在修正提案…'
  if (notice?.kind === 'warning' || notice?.choice === 'continue') return '正在调整查找方式…'
  if (!ops.value.length) return '正在分析问题…'
  if (props.task.intent === 'auto') return '正在处理…'
  return props.task.intent === 'edit' ? '正在准备修改…' : '正在整理回答…'
})
const status = {
  queued: '排队中',
  approved: '读取中',
  rejected: '已拒绝',
  done: '已完成',
  waiting: '等待确认',
  cancelled: '已停止',
  skipped: '已跳过',
  failed: '失败',
}
async function copy() {
  try {
    await navigator.clipboard.writeText(props.task.answer || '')
    copied.value = '已复制'
  } catch {
    copied.value = '复制失败'
  }
  window.setTimeout(() => (copied.value = ''), 1800)
}
function showSource(op: Action, e: MouseEvent) {
  const button = (e.target as HTMLElement).closest('button')
  if (!button) return
  const start = op.start_line || 1
  const line = Number(button.dataset.line) || (start > 1 ? start : 0)
  const endLine = Number(button.dataset.endLine) || undefined
  const preferSnapshot = ops.value.some((item) => item.tool === 'search_code' && item.mode === 'smart')
  emit(
    'source',
    { path: op.tool === 'read_file' ? op.file || '' : '', line, endLine, op, preferSnapshot },
    button,
  )
}
async function handleClick(e: MouseEvent) {
  const target = (e.target as HTMLElement).closest('button')
  if (!target) return
  if (target.dataset.source) {
    const op = reads.value.find((a) => a.id === target.dataset.source)
    if (op) showSource(op, e)
  } else if (target.hasAttribute('data-copy')) {
    const text = target.closest('.codeblock')?.querySelector('code')?.textContent
    if (!text) return
    try {
      await navigator.clipboard.writeText(text)
      target.textContent = '已复制'
    } catch {
      target.textContent = '复制失败'
    }
    window.setTimeout(() => (target.textContent = '复制代码'), 1800)
  }
}
</script>
<template>
  <article class="exchange">
    <div class="question">
      <button
        class="icon edit-question"
        v-if="editable && last && !active"
        title="重新编辑问题"
        aria-label="重新编辑问题"
        @click="emit('edit', task.goal)"
      >
        <PenLine />
      </button>
      <div>
        <div v-if="task.selected_files.length" class="asked-files">
          <span v-for="file in task.selected_files" :key="file" :title="file"
            ><FileIcon :path="file" />{{ selectionLabel(file, task.selected_files) }}</span
          >
        </div>
        <p>{{ task.goal }}</p>
      </div>
    </div>
    <div class="assistant">
      <header>
        <h2><CodePilotBrand /></h2>
        <span class="turn-model" :title="providerLabel(task.provider, providers) + ' · ' + task.model">{{
          modelLabel(task, providers)
        }}</span>
        <span v-if="task.status === 'cancelled'" class="quiet">{{ statusText[task.status] }}</span>
        <div v-if="task.rounds.length" class="summary-line">
          <button class="details-toggle" :aria-expanded="open" @click="open = !open">
            <ChevronRight :class="{ rotate: open }" />{{ task.rounds.length }} 次请求
            <template v-if="ops.length">
              · {{ active ? progress + '/' + ops.length : progress }} 项操作</template
            >
          </button>
          <button
            v-if="task.rounds.some((step) => step.usage)"
            class="usage-link"
            title="上下文与用量"
            @click="emit('context', task)"
          >
            <Gauge />{{ usage(task).label }} Token
          </button>
        </div>
      </header>
      <div v-if="open" class="trace">
        <section v-for="s in task.rounds" :key="s.number">
          <div class="trace-meta">
            <span>请求 {{ s.number }} · {{ s.title }}</span>
            <small v-if="s.usage">{{ fmt(s.usage.prompt + s.usage.completion) }} Token</small>
          </div>
          <button
            v-if="s.context && s.context.effect !== 'none'"
            class="trace-effect"
            @click="emit('context', task)"
          >
            <Layers3 />{{
              s.context.effect === 'compact'
                ? '压缩历史'
                : s.context.effect === 'truncate'
                  ? '截断历史'
                  : '保留最近一轮'
            }}
            · {{ fmt(s.context.before) }} <ArrowRight /> {{ fmt(s.context.after) }}
          </button>
          <p v-if="s.summary">{{ s.summary }}</p>
          <p v-if="s.note">{{ s.note }}</p>
          <div v-for="op in s.actions" :key="op.id" class="trace-op">
            <button
              class="op-target"
              :disabled="op.status !== 'done'"
              @click="
                op.tool === 'propose_patch'
                  ? emit('review', task, $event.currentTarget as HTMLElement)
                  : showSource(op, $event)
              "
            >
              <GitPullRequest v-if="op.tool === 'propose_patch'" />
              <Folder v-else-if="op.tool === 'list_files'" /><FileSearch
                v-else-if="op.tool === 'search_code'"
              /><Code2 v-else />
              <span
                >{{ actionName(op) }} <small>{{ readingRange(op) }}</small></span
              ><ArrowUpRight v-if="op.status === 'done'" />
            </button>
            <small :title="op.report ? '工作副本 ' + op.report.version : undefined"
              >{{ op.report && op.status === 'done' ? op.report.summary + ' · ' : ''
              }}{{ op.id === task.read_grant_id ? '本次都允许 · ' : op.scoped ? '已授权 · ' : ''
              }}{{ status[op.status] }}</small
            >
            <p v-if="op.feedback">反馈 · {{ op.feedback }}</p>
            <p v-if="op.warning">{{ op.warning }}</p>
          </div>
          <p v-if="s.progress" class="progress-note" :data-kind="s.progress.kind">
            <Check v-if="s.progress.kind === 'recovered'" /><Route v-else />
            <span>{{ progressLabel(s) }} · {{ s.progress.message }}</span>
          </p>
        </section>
      </div>
      <ActionPanel
        v-if="waiting && last"
        :key="waiting.id"
        :run="task"
        :provider="providerLabel(task.provider, providers)"
        :op="waiting"
        :busy="busy || deciding"
        @decide="decide"
      />
      <section v-else-if="paused" class="progress-pause" aria-label="任务已暂停" aria-live="polite">
        <div class="pause-heading">
          <span><Pause />已暂停</span>
          <small>剩余 {{ remaining }} 次请求</small>
        </div>
        <p>{{ paused.progress?.message }}</p>
        <p v-if="remaining === 1 && task.intent === 'auto' && !rejectedProposal(paused)">
          最后一次请求不能再查文件。继续处理可按原要求生成提案，直接回答只返回文字。
        </p>
        <div v-if="paused.actions.length === 1" class="pause-target">
          {{ actionName(paused.actions[0]!) }} {{ readingRange(paused.actions[0]!) }}
          <div v-if="paused.actions[0]?.tool === 'propose_patch'">{{ paused.actions[0].warning }}</div>
        </div>
        <div class="pause-actions">
          <button class="text-btn" :disabled="busy" @click="chooseProgress($event, 'stop')">
            停止任务
          </button>
          <button
            v-if="remaining > 1 || task.intent !== 'ask'"
            class="secondary"
            :disabled="busy"
            @click="chooseProgress($event, 'continue')"
          >
            {{ continueLabel(paused) }}
          </button>
          <button class="primary" :disabled="busy" @click="chooseProgress($event, 'answer')">
            直接回答<ArrowRight />
          </button>
        </div>
      </section>
      <div v-else-if="active && !draft" class="response-loading">
        <LoaderCircle class="spin" />{{ loadingLabel }}
      </div>
      <div v-if="task.answer || draft" class="answer" :aria-busy="!!draft" @click="handleClick">
        <div v-for="(html, index) in blocks" :key="index" class="answer-block" v-html="html"></div>
      </div>
      <div v-if="task.unverified_citations" class="inline-status">
        <AlertCircle />有 {{ task.unverified_citations }} 处引用未能核实行号，仅显示文件名。
      </div>
      <div class="alert" v-if="task.error" role="alert">
        <AlertCircle /><span>{{ errorText }}</span>
        <button
          v-if="last && editable && task.error.includes('HTTP 401')"
          class="text-btn"
          :disabled="busy"
          @click="emit('credentials', task.provider)"
        >
          更换密钥
        </button>
      </div>
      <div class="inline-status" v-else-if="task.status === 'cancelled'">
        <Ban />{{ task.answer ? '已停止生成，已保留以上内容。' : '已停止，已完成的操作仍可查看。' }}
      </div>
      <div class="inline-status" v-else-if="task.status === 'incomplete'">
        <AlertCircle />{{
          task.exit_status === 'Interrupted'
            ? '连接中断，已保留以上内容。'
            : '回答已达到长度上限，以上为已返回的内容。'
        }}
      </div>
      <div
        class="references"
        v-if="references.length && (task.answer || draft || !active)"
        role="group"
        aria-label="引用文件"
      >
        <button
          v-for="{ op, path, name } in references"
          :key="op.id"
          :title="path + ' · ' + readingRange(op)"
          :aria-current="readingSource === op.id ? 'true' : undefined"
          @click="showSource(op, $event)"
        >
          <FileIcon :path="path" /><span>{{ name }}</span
          ><small v-if="op.start_line && op.start_line > 1">L{{ op.start_line }}</small>
        </button>
      </div>
      <button
        v-if="task.patch"
        class="patch-card"
        :aria-expanded="reviewing"
        :aria-label="task.patch.status === 'pending' ? '审查修改' : '查看修改'"
        @click="emit('review', task, $event.currentTarget as HTMLElement)"
      >
        <GitPullRequest class="patch-mark" />
        <strong>{{ task.patch.files }} 个文件</strong>
        <span class="plus-count">+{{ task.patch.additions }}</span>
        <span class="minus-count">−{{ task.patch.deletions }}</span>
        <span class="grow" />
        <span class="patch-status" :data-status="task.patch.status">{{
          patchStatus[task.patch.status]
        }}</span>
        <ChevronRight />
      </button>
      <p v-else-if="task.intent === 'edit' && !active" class="no-patch">未生成修改，项目文件保持原样。</p>
      <footer v-if="!active">
        <button v-if="task.answer" title="复制回答" aria-label="复制回答" class="text-btn" @click="copy">
          <Check v-if="copied === '已复制'" /><Copy v-else />{{ copied || '复制' }}
        </button>
        <template v-if="last && editable">
          <button
            class="text-btn"
            v-if="task.status === 'incomplete'"
            @click="emit('edit', '请从上次中断处继续回答，避免重复已有内容。')"
          >
            <ArrowRight />继续回答
          </button>
          <button
            class="text-btn"
            v-if="task.status === 'failed' || task.status === 'cancelled'"
            @click="emit('edit', task.goal)"
          >
            <RefreshCw />重新提问
          </button>
          <button
            v-if="retryFolder"
            class="text-btn retry-folder"
            :title="'将 ' + retryFolder + ' 和原问题放回输入框'"
            :disabled="busy"
            @click="emit('retryFolder')"
          >
            <Folder /><span>引用 {{ shortName(retryFolder) }}</span>
          </button>
        </template>
      </footer>
    </div>
  </article>
</template>
