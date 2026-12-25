<script setup lang="ts">
import { computed, ref, nextTick, watch, onBeforeUnmount, onMounted, useId } from 'vue'
import {
  ArrowUp,
  AtSign,
  ChevronDown,
  CircleAlert,
  CornerDownLeft,
  FolderOpen,
  LoaderCircle,
  LockKeyhole,
  Paperclip,
  Settings2,
  X,
  Check,
  FileSearch,
} from '@lucide/vue'
import { shortName, selectionLabel } from './present'
import FileIcon from './FileIcon.vue'

const props = defineProps<{
  modelValue: string
  selected: string[]
  paths: string[]
  online: boolean
  configured: boolean
  busy: boolean
  missing: string[]
  follow: boolean
  model: string
  canSend: boolean
}>()
const emit = defineEmits<{
  'update:modelValue': [value: string]
  scope: [files: string[]]
  files: []
  send: []
  settings: []
}>()
const editor = ref<HTMLTextAreaElement>()
const host = ref<HTMLElement>()
const popup = ref<HTMLElement>()
const mention = ref<{ start: number; end: number; query: string }>()
const index = ref(0)
const list = ref<HTMLElement>()
const position = ref<{ left: string; top: string; width: string; maxHeight: string }>()
const popupId = useId()
const ready = computed(
  () => !!props.modelValue.trim() && props.online && props.canSend && !props.busy && !props.missing.length,
)
const atLimit = computed(() => props.selected.length >= 12)
const matches = computed(() => {
  const m = mention.value
  if (!m) return []
  const q = m.query.toLocaleLowerCase()
  if (!q) return props.paths.slice(0, 10)
  const direct: string[] = [],
    other: string[] = []
  for (const path of props.paths) {
    if (shortName(path).toLocaleLowerCase().startsWith(q)) direct.push(path)
    else if (other.length < 10 && path.toLocaleLowerCase().includes(q)) other.push(path)
    if (direct.length === 10) break
  }
  return direct.concat(other).slice(0, 10)
})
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
  if (!props.selected.includes(path)) {
    if (atLimit.value) return
    emit('scope', [...props.selected, path])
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
function submit() {
  if (!ready.value) return
  close()
  if (props.configured) emit('send')
  else emit('settings')
}
function key(e: KeyboardEvent) {
  if (e.isComposing || e.keyCode === 229) return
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
    <div class="ask-box" ref="host">
      <div class="attachments" v-if="selected.length">
        <button
          v-for="path in selected"
          :key="path"
          :class="{ missing: missing.includes(path) }"
          :title="path"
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
        :placeholder="follow ? '继续提问，输入 @ 引用文件…' : '提问或粘贴报错，输入 @ 引用文件…'"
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
        <button class="tool attach-file" aria-label="选择文件" title="选择项目文件" @click="files()">
          <Paperclip /><span v-if="selected.length">{{ selected.length }}</span>
        </button>
        <span class="tool-separator" />
        <button
          class="tool model"
          title="模型与上下文设置"
          aria-label="模型与上下文设置"
          @click="emit('settings')"
        >
          <span class="model-emblem" aria-hidden="true"
            ><svg viewBox="0 0 24 24" fill="none">
              <path
                d="M3 12 12 3l9 9-9 9Z M3 12h18M12 3v18"
                stroke="currentColor"
                stroke-width="1.7"
                stroke-linejoin="round"
              />
              <path d="m3 12 9-9-2 7L3 12Zm18 0-9 9 2-7 7-2Z" fill="currentColor" /></svg
          ></span>
          <span>{{ model === 'deepseek-chat' ? 'DeepSeek Chat' : model }}</span><ChevronDown />
        </button>
        <span class="grow" />
        <span class="counter" v-if="modelValue.length >= 3500">{{ modelValue.length }} / 4000</span>
        <span class="read-only" v-else title="仅可搜索和读取文件，每次发送前需要确认"
          ><LockKeyhole />只读</span
        >
        <button
          class="send"
          aria-label="发送问题"
          :title="configured ? '发送问题 · Enter' : '查看模型设置'"
          :disabled="!ready"
          @click="submit"
        >
          <LoaderCircle v-if="busy" class="spin" /><ArrowUp v-else />
        </button>
      </div>
    </div>
    <div class="ask-note danger-note" v-if="missing.length">
      <CircleAlert />已选文件不可用，请移除或重新选择。
    </div>
    <div class="ask-note" v-else-if="!configured">
      <CircleAlert />尚未配置模型密钥。<button class="text-btn" @click="emit('settings')">
        <Settings2 />查看设置
      </button>
    </div>
    <div class="ask-note" v-else-if="selected.length">
      仅查询已选的 {{ selected.length }} 个文件<span class="grow" /><button
        class="text-btn"
        @click="emit('scope', [])"
      >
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
          <AtSign />{{ atLimit ? '已选满 12 个文件' : '引用项目文件' }}<span class="grow" /><kbd>↑↓</kbd>
          选择 <kbd>↵</kbd> 确认
        </div>
        <div ref="list" :id="popupId" role="listbox" aria-label="匹配的文件">
          <button
            v-for="(path, i) in matches"
            :id="popupId + '-' + i"
            :key="path"
            :aria-selected="i === index"
            :aria-label="path"
            :disabled="atLimit && !selected.includes(path)"
            :title="path"
            tabindex="-1"
            role="option"
            @pointermove="index = i"
            @click="select(path)"
          >
            <FileIcon :path="path" /><strong>{{ shortName(path) }}</strong>
            <small v-if="path.includes('/')">{{ path.slice(0, path.lastIndexOf('/')) }}</small><span
              class="grow"
            />
            <Check v-if="selected.includes(path)" /><CornerDownLeft v-else-if="index === i" />
          </button>
        </div>
        <p v-if="!matches.length"><FileSearch />没有匹配的文件</p>
        <button class="browse-all" @click="files()" @blur="blur"><FolderOpen />浏览项目文件</button>
      </div>
    </Teleport>
  </div>
</template>
