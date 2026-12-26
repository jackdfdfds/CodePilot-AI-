<script setup lang="ts">
import { computed, ref, nextTick, watch, onBeforeUnmount, onMounted, useId } from 'vue'
import {
  ArrowUp,
  AtSign,
  CircleAlert,
  CornerDownLeft,
  FolderOpen,
  GitPullRequest,
  LoaderCircle,
  Paperclip,
  Settings2,
  Square,
  X,
  Check,
  FileSearch,
} from '@lucide/vue'
import { shortName, selectionLabel, providerLabel, fmt, strategies } from './present'
import FileIcon from './FileIcon.vue'
import ModelPicker from './ModelPicker.vue'
import ReadAccess from './ReadAccess.vue'
import { addPath, includesPath, isFolder } from './scope'
import type { HistoryChoice, Intent, ModelChoice, Policy, Provider } from './types'

const props = defineProps<{
  modelValue: string
  selected: string[]
  project: string
  local: boolean
  intent: Intent
  selectedCount: number
  automatic: boolean
  paths: string[]
  online: boolean
  configured: boolean
  busy: boolean
  missing: string[]
  previousProvider?: string
  limit: number
  policy: Policy
  providers: Provider[]
  choice?: ModelChoice
  offline: boolean
  canSend: boolean
  runningLabel?: string
}>()
const emit = defineEmits<{
  'update:modelValue': [value: string]
  scope: [files: string[]]
  access: [value: boolean]
  intent: [value: Intent]
  files: []
  send: [allowSelected: boolean, history: HistoryChoice]
  stop: []
  settings: [page: 'models' | 'advanced']
  pick: [choice: ModelChoice]
}>()
const editor = ref<HTMLTextAreaElement>()
const newQuestion = ref<HTMLButtonElement>()
const allowSelected = ref(false)
const service = computed(() => props.providers.find((p) => p.id === props.choice?.provider))
const cross = computed(
  () => props.configured && !!props.previousProvider && props.previousProvider !== props.choice?.provider,
)
const budget = computed(() => {
  if (!service.value) return ''
  const p = service.value
  const follow = props.previousProvider && !cross.value ? '、上一轮问答' : ''
  return (
    p.name +
    ' 按量计费，发送问题' +
    follow +
    '、工具说明、获准的结果和拒绝反馈。' +
    strategies[props.policy.strategy] +
    '，最多 ' +
    props.limit +
    ' 次请求（含摘要），单次输出上限 ' +
    fmt(p.output_limit) +
    ' Token' +
    (p.id === 'kimi' ? '（含推理）' : '') +
    '。点击调整'
  )
})
// A grant belongs to the reviewed selection and model, never to a later draft.
watch(
  [
    () => props.selected,
    () => props.choice?.provider,
    () => props.choice?.model,
    () => props.configured,
    () => props.automatic,
    () => props.limit,
    () => props.policy,
  ],
  () => {
    allowSelected.value = false
  },
)
const host = ref<HTMLElement>()
const popup = ref<HTMLElement>()
const mention = ref<{ start: number; end: number; query: string }>()
const index = ref(0)
const list = ref<HTMLElement>()
const position = ref<{ left: string; top: string; width: string; maxHeight: string }>()
const popupId = useId()
const ready = computed(
  () =>
    !!props.modelValue.trim() &&
    !props.runningLabel &&
    !props.offline &&
    props.online &&
    props.canSend &&
    !props.busy &&
    !props.missing.length,
)
const atLimit = computed(() => props.selected.length >= 12)
const matches = computed(() => {
  const m = mention.value
  if (!m) return []
  const q = m.query.replaceAll('\\', '/').toLocaleLowerCase()
  if (!q) return props.paths.slice(0, 10)
  const direct: string[] = [],
    other: string[] = []
  for (const path of props.paths) {
    if (path.toLocaleLowerCase() === q) direct.unshift(path)
    else if (shortName(path).toLocaleLowerCase().startsWith(q)) direct.push(path)
    else if (other.length < 10 && path.toLocaleLowerCase().includes(q)) other.push(path)
    if (direct.length > 10) direct.length = 10
  }
  return direct.concat(other).slice(0, 10)
})
function chooseIntent(intent: Intent) {
  emit('intent', intent)
  focus()
}
function focus() {
  nextTick(() => editor.value?.focus())
}
function place() {
  if (!mention.value || !host.value || !popup.value) return
  const rect = host.value.getBoundingClientRect()
  const width = Math.min(rect.width, 428, window.innerWidth - 22)
  const view = window.visualViewport
  const edge = view?.offsetTop ?? 0
  const bottom = edge + (view?.height ?? window.innerHeight)
  const below = bottom - rect.bottom - 16
  const above = rect.top - edge - 16
  // Fit whole options between the heading and the persistent file browser action.
  const fixedHeight = 76
  const row = 34
  const upward = below < fixedHeight + 5 * row && above > below
  const rows = Math.max(1, Math.min(6, Math.floor(((upward ? above : below) - fixedHeight) / row)))
  const height = fixedHeight + row * Math.min(rows, matches.value.length || 1)
  const top = upward ? rect.top - height - 7 : rect.bottom + 7
  position.value = {
    left: Math.max(11, Math.min(rect.left, window.innerWidth - width - 11)) + 'px',
    top: Math.max(edge + 8, Math.min(top, bottom - height - 8)) + 'px',
    width: width + 'px',
    maxHeight: height + 'px',
  }
}
function close() {
  mention.value = undefined
  position.value = undefined
  index.value = 0
}
function syncMention() {
  const el = editor.value
  if (!el || el.selectionStart !== el.selectionEnd) return close()
  const end = el.selectionStart
  const found = /(?:^|[\s，。：“（(]|[\u4e00-\u9fff])@([^\s@]*)$/u.exec(el.value.slice(0, end))
  if (!found) return close()
  const query = found[1]
  const start = end - query.length - 1
  if (mention.value?.query !== query || mention.value?.start !== start) index.value = 0
  mention.value = { start, end, query }
}
function change(e: Event) {
  const el = e.target as HTMLTextAreaElement
  emit('update:modelValue', el.value)
  if (!(e as InputEvent).isComposing) syncMention()
}
function clearQuery() {
  const m = mention.value
  if (!m) return
  emit('update:modelValue', props.modelValue.slice(0, m.start) + props.modelValue.slice(m.end))
  close()
  return m.start
}
function select(path: string) {
  if (!mention.value) return
  if (!includesPath(props.selected, path)) {
    const next = addPath(props.selected, path)
    if (next.length > 12) return
    emit('scope', next)
  }
  const cursor = clearQuery()
  nextTick(() => {
    editor.value?.focus()
    if (cursor !== undefined) editor.value?.setSelectionRange(cursor, cursor)
  })
}
function files() {
  clearQuery()
  emit('files')
}
function move(n: number) {
  if (!matches.value.length) return
  index.value = (index.value + n + matches.value.length) % matches.value.length
  nextTick(() => popup.value?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: 'nearest' }))
}
function resize() {
  const el = editor.value
  if (!el) return
  el.style.height = 'auto'
  el.style.height = Math.min(el.scrollHeight, 200) + 'px'
  place()
}
function submit(history: HistoryChoice = 'same-provider') {
  if (!ready.value) return
  close()
  if (!props.configured) return emit('settings', 'models')
  if (cross.value && history === 'same-provider') {
    newQuestion.value?.focus()
    return
  }
  emit('send', allowSelected.value, history)
}
function key(e: KeyboardEvent) {
  if (e.isComposing || e.keyCode === 229) return
  if (e.key === 'Enter' && e.repeat && !e.shiftKey) {
    e.preventDefault()
    return
  }
  if (mention.value) {
    if (e.key === 'Escape') {
      e.stopPropagation()
      e.preventDefault()
      close()
      return
    }
    if (['ArrowDown', 'ArrowUp'].includes(e.key)) {
      e.preventDefault()
      move(e.key === 'ArrowDown' ? 1 : -1)
      return
    }
    if ((e.key === 'Enter' || e.key === 'Tab') && !e.shiftKey) {
      const path = matches.value[index.value]
      const eligible = path && (!atLimit.value || props.selected.includes(path))
      if (eligible || e.key === 'Enter') e.preventDefault()
      if (eligible) select(path)
      else close()
      return
    }
  }
  if (e.key === 'Enter' && !e.shiftKey && !e.altKey) {
    e.preventDefault()
    submit()
  }
}
function blur(e: FocusEvent) {
  if (!popup.value?.contains(e.relatedTarget as Node)) close()
}
function outside(e: PointerEvent) {
  if (e.target !== editor.value && !popup.value?.contains(e.target as Node)) close()
}
function scroll(e: Event) {
  if (e.target !== list.value) place()
}
watch(
  () => props.modelValue,
  (value) => {
    const m = mention.value
    if (m && value.slice(m.start, m.end) !== '@' + m.query) close()
    nextTick(resize)
  },
  { immediate: true },
)
watch([mention, matches], async () => {
  if (!mention.value) return
  if (index.value >= matches.value.length) index.value = 0
  await nextTick()
  if (list.value) list.value.scrollTop = 0
  place()
})
let boxObserver: ResizeObserver | undefined
onMounted(() => {
  let oldWidth = 0
  boxObserver = new ResizeObserver(([entry]) => {
    if (oldWidth !== entry.contentRect.width) {
      oldWidth = entry.contentRect.width
      resize()
    } else place()
  })
  if (host.value) boxObserver.observe(host.value)
  document.addEventListener('pointerdown', outside)
  window.addEventListener('resize', resize)
  window.visualViewport?.addEventListener('resize', place)
  window.visualViewport?.addEventListener('scroll', place)
  window.addEventListener('scroll', scroll, true)
})
onBeforeUnmount(() => {
  boxObserver?.disconnect()
  document.removeEventListener('pointerdown', outside)
  window.removeEventListener('resize', resize)
  window.visualViewport?.removeEventListener('resize', place)
  window.visualViewport?.removeEventListener('scroll', place)
  window.removeEventListener('scroll', scroll, true)
})
defineExpose({ focus })
</script>
<template>
  <div class="ask-group">
    <div class="ask-box" ref="host" :class="{ 'edit-draft': intent === 'edit' && !runningLabel }">
      <div class="attachments" v-if="selected.length">
        <button
          v-for="path in selected"
          :key="path"
          :class="{ missing: missing.includes(path) }"
          :title="path"
          :disabled="busy"
          :aria-label="'移除 ' + path"
          @click="
            emit(
              'scope',
              selected.filter((f) => f !== path),
            )
          "
        >
          <FileIcon :path="path" /><span>{{ selectionLabel(path, selected) }}</span
          ><X />
        </button>
      </div>
      <textarea
        ref="editor"
        :value="modelValue"
        rows="1"
        :readonly="busy"
        :placeholder="
          runningLabel
            ? '可以先写下追问…'
            : intent === 'edit'
              ? '描述希望修改的代码，输入 @ 限定文件或目录…'
              : previousProvider
                ? '继续提问，输入 @ 引用文件或目录…'
                : '提问或粘贴报错，输入 @ 引用文件或目录…'
        "
        maxlength="4000"
        aria-label="输入问题"
        aria-autocomplete="list"
        :aria-controls="mention ? popupId : undefined"
        :aria-activedescendant="mention && matches.length ? popupId + '-' + index : undefined"
        @input="change"
        @keydown="key"
        @compositionend="syncMention"
        @click="syncMention"
        @blur="blur"
        @keyup.left="syncMention"
        @keyup.right="syncMention"
        @keyup.home="close"
        @keyup.end="close"
      ></textarea>
      <div class="ask-tools">
        <button
          class="tool attach-file"
          :disabled="busy"
          aria-label="选择文件"
          title="选择项目文件"
          @click="files()"
        >
          <Paperclip /><span v-if="selected.length">{{ selected.length }}</span>
        </button>
        <span class="tool-separator" />
        <div v-if="local && !runningLabel" class="intent-switch" role="group" aria-label="任务模式">
          <button
            aria-label="问答模式"
            :aria-pressed="intent === 'ask'"
            title="只读分析项目"
            :disabled="busy"
            @click="chooseIntent('ask')"
          >
            问答
          </button>
          <button
            aria-label="修改模式"
            :aria-pressed="intent === 'edit'"
            title="在副本里生成修改，审查后再应用"
            :disabled="busy"
            @click="chooseIntent('edit')"
          >
            修改
          </button>
        </div>
        <ModelPicker
          :providers="providers"
          :choice="choice"
          :busy="busy"
          @open="close"
          @pick="emit('pick', $event)"
          @settings="emit('settings', $event)"
        />
        <span class="grow" />
        <span class="counter" v-if="modelValue.length >= 3500">{{ modelValue.length }} / 4000</span>
        <ReadAccess
          v-if="configured && service && !offline && !runningLabel"
          :automatic="automatic"
          :provider="service.name"
          :project="project"
          :busy="busy"
          @change="emit('access', $event)"
        />
        <span v-if="runningLabel" class="generation-label" role="status">{{ runningLabel }}</span>
        <button
          v-else-if="configured && !offline"
          class="budget-link"
          :title="budget"
          :aria-label="'调整请求上限，最多 ' + limit + ' 次，按量计费'"
          :disabled="busy"
          @click="emit('settings', 'advanced')"
        >
          <span>按量计费 · </span>最多 {{ limit }} 次<span>请求</span>
        </button>
        <button
          v-if="runningLabel"
          class="send stop-response"
          aria-label="停止"
          title="停止生成，保留已收到的内容。已发出的请求可能仍会计费。"
          :disabled="busy || !online"
          @click="$event.detail < 2 && emit('stop')"
        >
          <Square />
        </button>
        <button
          v-else-if="!cross"
          class="send"
          aria-label="发送问题"
          :title="
            offline
              ? '离线模式'
              : !configured
                ? '查看模型设置'
                : intent === 'edit'
                  ? '生成修改 · Enter'
                  : '发送问题 · Enter'
          "
          :disabled="!ready"
          @click="$event.detail < 2 && submit()"
        >
          <LoaderCircle v-if="busy" class="spin" /><ArrowUp v-else />
        </button>
      </div>
      <div v-if="intent === 'edit' && !runningLabel" class="edit-scope">
        <GitPullRequest />在副本中生成修改，确认应用后才写入项目
      </div>
      <div v-if="!runningLabel && cross && previousProvider && service" class="share-history">
        <span title="上一轮的原问题和回答末尾最多 8,000 字，可能包含源码。"
          >要把 {{ providerLabel(previousProvider, providers) }} 的上一轮问答发给
          {{ service.name }} 吗？</span
        >
        <div>
          <button
            ref="newQuestion"
            class="secondary"
            :disabled="!ready"
            title="新建对话，不附带历史"
            @keydown.enter="$event.repeat && $event.preventDefault()"
            @click="submit('new')"
          >
            仅发新问题
          </button>
          <button class="primary" :disabled="!ready" @click="submit('share')">附上并发送</button>
        </div>
      </div>
    </div>
    <div class="ask-note danger-note" v-if="missing.length">
      <CircleAlert />{{
        missing.some(isFolder) ? '已选目录或文件不可用' : '已选文件不可用'
      }}，请移除或重新选择。
    </div>
    <div class="ask-note" v-else-if="offline"><CircleAlert />离线模式 · 本次仅可浏览项目。</div>
    <div class="ask-note" v-else-if="!configured">
      <CircleAlert />{{ choice ? '当前服务尚未配置密钥。' : '尚未配置模型。'
      }}<button class="text-btn" @click="emit('settings', 'models')"><Settings2 />管理模型</button>
    </div>
    <div class="ask-note" v-else-if="selected.length">
      <span v-if="automatic">仅自动读取所选范围 · {{ selectedCount }} 个文件</span>
      <label
        v-else
        class="permission"
        :title="'仅本次提问，允许向 ' + service?.name + ' 发送所选文件名、搜索结果和读取的代码片段。'"
      >
        <input type="checkbox" v-model="allowSelected" :disabled="busy" />
        本次直接读取所选 {{ selectedCount }} 个文件
      </label>
      <span class="grow" /><button class="text-btn" :disabled="busy" @click="emit('scope', [])">
        清空选择
      </button>
    </div>
    <Teleport to="body">
      <div
        class="mentions"
        @keydown.esc.stop="close"
        v-if="mention"
        ref="popup"
        :style="position"
        @mousedown.prevent
      >
        <div class="mention-title">
          <AtSign />{{ atLimit ? '已选满 12 项' : '引用文件或目录' }}<span class="grow" /><kbd>↑↓</kbd> 选择
          <kbd>↵</kbd> 确认
        </div>
        <div ref="list" :id="popupId" role="listbox" aria-label="匹配的文件">
          <button
            v-for="(path, i) in matches"
            :id="popupId + '-' + i"
            :key="path"
            :aria-selected="i === index"
            :aria-label="path"
            :disabled="atLimit && addPath(selected, path).length > 12"
            :title="path"
            tabindex="-1"
            role="option"
            @pointermove="index = i"
            @click="select(path)"
          >
            <FileIcon :path="path" /><strong>{{ shortName(path) }}</strong>
            <small v-if="isFolder(path)">{{ path.slice(0, -shortName(path).length) }}目录</small>
            <small v-else-if="path.includes('/')">{{ path.slice(0, path.lastIndexOf('/')) }}</small><span
              class="grow"
            />
            <Check v-if="includesPath(selected, path)" /><CornerDownLeft v-else-if="index === i" />
          </button>
        </div>
        <p v-if="!matches.length"><FileSearch />没有匹配的文件</p>
        <button class="browse-all" @click="files()" @blur="blur"><FolderOpen />浏览项目文件</button>
      </div>
    </Teleport>
  </div>
</template>
