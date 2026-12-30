<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import {
  Check,
  Copy,
  WrapText,
  ListTree,
  CornerDownLeft,
  Hash,
  CodeXml,
  BookOpenText,
  History,
  PanelsTopLeft,
} from '@lucide/vue'
import { languageName, localTarget, prettyJson, renderDocument } from './reader'
import type { ReaderPosition } from './types'
import CodeLines from './CodeLines.vue'
import MonacoSurface from './MonacoSurface.vue'

const props = defineProps<{
  text: string
  filename: string
  start: number
  line?: number
  endLine?: number
  excerpt?: string
  paths?: string[]
  workspace?: string
  total?: number
  anchor?: string
  scroll?: number
}>()
const emit = defineEmits<{ navigate: [path: string, anchor: string, scroll: number] }>()
// Only current files get the catalog. Saved excerpts keep their original text and line numbers.
const local = computed(() => !!props.paths)
const language = computed(() => languageName(props.filename))
const md = computed(() => local.value && language.value === 'Markdown' && (props.total || 0) <= 12000)
const article = computed(() =>
  md.value ? renderDocument(props.text, props.filename, props.workspace) : undefined,
)
const json = computed(() => (local.value && language.value === 'JSON' ? prettyJson(props.text) : undefined))
const plain = computed(() => local.value && ['纯文本', 'reStructuredText'].includes(language.value))
const readable = computed(() => md.value || plain.value || json.value !== undefined)
const raw = ref(!!props.line || !readable.value)
const previewing = computed(() => !raw.value && readable.value)
const prose = computed(() => previewing.value && (md.value || plain.value))
const wrap = ref(localStorage.getItem('cp.wrap') !== 'off')
const displayed = computed(() => (previewing.value ? (json.value ?? props.text) : props.text))
const source = ref<InstanceType<typeof CodeLines> | InstanceType<typeof MonacoSurface>>()
const editorFailed = ref(false)
const editorChoice = ref<boolean>()
const desktop = window.matchMedia('(min-width: 760px)').matches
const useEditor = computed(
  () =>
    local.value &&
    !previewing.value &&
    !editorFailed.value &&
    (editorChoice.value ?? (desktop && !readable.value && (props.total || 0) <= 1600)),
)
// The reader owns the requested range, including manual jumps. Either renderer
// can be torn down (or fail to load) without losing it.
const position = shallowRef<ReaderPosition>({})
watch(
  () => [props.filename, props.text, props.line, props.endLine],
  () => {
    position.value = { line: props.line, endLine: props.endLine }
  },
  { immediate: true },
)
function rememberPosition() {
  position.value = { ...position.value, scrollLine: source.value?.scrollAnchor() }
}
function toggleEditor() {
  rememberPosition()
  editorChoice.value = !useEditor.value
}
const scroll = ref<HTMLElement>()
const feedback = ref('')
const popover = ref<'' | 'outline' | 'line'>('')
const toolbar = ref<HTMLElement>()
const jumpInput = ref<HTMLInputElement>()
const jump = ref<number>()
let timer: number | undefined

function toggleWrap() {
  wrap.value = !wrap.value
  localStorage.setItem('cp.wrap', wrap.value ? 'on' : 'off')
}
function notify(message: string) {
  feedback.value = message
  clearTimeout(timer)
  timer = window.setTimeout(() => (feedback.value = ''), 1900)
}
async function copy(value: string) {
  try {
    await navigator.clipboard.writeText(value)
    notify('已复制')
  } catch {
    notify('复制失败，请手动选择内容')
  }
}
function closePopup() {
  const name = popover.value
  popover.value = ''
  toolbar.value?.querySelector<HTMLButtonElement>('[data-menu="' + name + '"]')?.focus()
}
function outside(event: Event) {
  if (!toolbar.value?.contains(event.target as Node)) popover.value = ''
}
function showJump() {
  popover.value = 'line'
  jump.value = undefined
  nextTick(() => jumpInput.value?.focus())
}
function shortcut(event: KeyboardEvent) {
  if (
    event.isComposing ||
    !toolbar.value ||
    toolbar.value.closest('[inert]') ||
    document.querySelector('[role=dialog]')
  )
    return
  if (popover.value && event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    closePopup()
  } else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'g' && props.total) {
    event.preventDefault()
    showJump()
  }
}
function go(line: number, endLine?: number) {
  if (!line || line > (props.total || 0)) {
    notify('原文件中没有这一行')
    return
  }
  if (popover.value) closePopup()
  raw.value = true
  position.value = { line, endLine }
}
function selectHeading(line: number) {
  closePopup()
  scrollToBlock(line)
}
function scrollToBlock(line: number) {
  const el = scroll.value
  if (!el) return
  let block: HTMLElement | undefined
  for (const node of el.querySelectorAll<HTMLElement>('[data-line]')) {
    if (Number(node.dataset.line) > line) break
    block = node
  }
  el.scrollTop = block
    ? block.getBoundingClientRect().top - el.getBoundingClientRect().top + el.scrollTop - 22
    : 0
}
function anchorTo(name: string) {
  if (!name) {
    scroll.value?.scrollTo(0, 0)
    return
  }
  const row = /^L(\d+)(?:-L?(\d+))?$/i.exec(name)
  if (row) {
    void go(Number(row[1]), Number(row[2]) || undefined)
    return
  }
  const heading = article.value?.headings.find((h) => h.anchor === name.toLowerCase())
  if (heading) scrollToBlock(heading.line)
  else notify('没有找到对应章节')
}
function topLine() {
  const el = scroll.value
  if (!el) return 1
  const top = el.getBoundingClientRect().top + 24
  for (const node of el.querySelectorAll<HTMLElement>('[data-line]')) {
    if (node.getBoundingClientRect().bottom > top) return Number(node.dataset.line)
  }
  return 1
}
let previewLine: number | undefined
async function mode(showSource: boolean) {
  popover.value = ''
  if (raw.value === showSource) return
  if (!showSource) rememberPosition()
  else if (md.value) {
    // A rendered paragraph may represent many source lines. Only follow
    // a different block if the reader navigated while previewing.
    const line = topLine()
    if (line !== previewLine) position.value = { line: line > 1 ? line : 0 }
  }
  raw.value = showSource
  if (!showSource && md.value) {
    await nextTick()
    const line = position.value.scrollLine || position.value.line
    if (line && line > 1) scrollToBlock(line)
    previewLine = topLine()
  }
}
function imageError(event: Event) {
  const img = event.target
  if (!(img instanceof HTMLImageElement)) return
  const alt = document.createElement('span')
  alt.textContent = img.alt
  alt.className = 'image-alt'
  img.replaceWith(alt)
}
function docClick(e: MouseEvent) {
  const el = e.target as HTMLElement
  const button = el.closest('button[data-copy]')
  if (button) {
    void copy(button.closest('.doc-snippet')?.querySelector('code')?.textContent || '')
    return
  }
  const link = el.closest<HTMLAnchorElement>('a[data-link]')
  if (!link) return
  e.preventDefault()
  const to = localTarget(props.filename, link.dataset.link || '', props.paths || [])
  if (!to) return notify('项目中没有找到这个文件')
  if (to.path === props.filename) anchorTo(to.anchor)
  else emit('navigate', to.path, to.anchor, scroll.value?.scrollTop || 0)
}
onMounted(() => {
  if (!local.value) return
  document.addEventListener('pointerdown', outside)
  document.addEventListener('focusin', outside)
  document.addEventListener('keydown', shortcut, true)
  if (props.anchor) anchorTo(props.anchor)
  else if (scroll.value && props.scroll) scroll.value.scrollTop = props.scroll
})
onBeforeUnmount(() => {
  clearTimeout(timer)
  document.removeEventListener('pointerdown', outside)
  document.removeEventListener('focusin', outside)
  document.removeEventListener('keydown', shortcut, true)
})
</script>
<template>
  <div ref="toolbar" class="source-heading reader-tools">
    <div v-if="!local" class="reader-language">
      <History />读取片段<span v-if="excerpt">· {{ excerpt }}</span>
    </div>
    <div v-else-if="readable" class="reader-tabs" role="group" aria-label="阅读模式">
      <button :aria-pressed="previewing" @click="mode(false)">
        <BookOpenText />{{ json !== undefined ? '格式化' : '预览' }}
      </button>
      <button :aria-pressed="!previewing" @click="mode(true)"><CodeXml />源码</button>
    </div>
    <div v-else class="reader-language"><CodeXml />{{ language }}</div>
    <div class="grow" />
    <button
      v-if="previewing && article?.headings.length"
      class="icon outline-button"
      data-menu="outline"
      :aria-expanded="popover === 'outline'"
      aria-label="文档大纲"
      title="文档大纲"
      @click="popover = popover === 'outline' ? '' : 'outline'"
    >
      <ListTree /><span>大纲</span>
    </button>
    <button
      v-if="local && !readable && text && !editorFailed"
      class="icon"
      :aria-pressed="useEditor"
      :title="useEditor ? '切换轻量视图' : '切换 Monaco 代码视图'"
      :aria-label="useEditor ? '切换轻量视图' : '切换 Monaco 代码视图'"
      @click="toggleEditor"
    >
      <PanelsTopLeft />
    </button>
    <button
      v-if="local && total"
      data-menu="line"
      class="icon"
      title="跳转到行 (Ctrl+G)"
      aria-label="跳转到行"
      :aria-expanded="popover === 'line'"
      @click="popover === 'line' ? closePopup() : showJump()"
    >
      <Hash />
    </button>
    <button
      v-if="!prose"
      class="icon"
      :aria-pressed="wrap"
      title="自动换行"
      aria-label="自动换行"
      @click="toggleWrap"
    >
      <WrapText />
    </button>
    <button
      class="icon"
      :title="local ? '复制全文' : '复制代码'"
      :aria-label="local ? '复制全文' : '复制代码'"
      @click="copy(displayed)"
    >
      <Check v-if="feedback === '已复制'" /><Copy v-else />
    </button>
    <nav v-if="popover === 'outline'" class="reader-popup outline-list" aria-label="文档大纲">
      <button
        v-for="h in article?.headings"
        :key="h.anchor"
        :title="h.text"
        :style="{ paddingLeft: 10 + (h.level - 1) * 12 + 'px' }"
        @click="selectHeading(h.line)"
      >
        <span>{{ h.text }}</span><small>{{ h.line }}</small>
      </button>
    </nav>
    <form v-if="popover === 'line'" class="reader-popup line-form" @submit.prevent="go(Number(jump))">
      <label
        >跳转到行<input
          ref="jumpInput"
          type="number"
          v-model="jump"
          required
          min="1"
          :max="total"
          :placeholder="'1 – ' + total"
          inputmode="numeric"
      /></label>
      <button type="submit" class="icon" aria-label="跳转"><CornerDownLeft /></button>
    </form>
    <small v-if="feedback" class="reader-feedback" role="status">{{ feedback }}</small>
  </div>
  <div v-if="!text" class="empty">{{ local ? '空文件' : '本次读取没有内容' }}</div>
  <div v-else-if="prose" ref="scroll" class="doc-scroll" tabindex="0" aria-label="文档内容">
    <article
      v-if="article"
      class="project-doc"
      v-html="article.html"
      @click="docClick"
      @error.capture="imageError"
    />
    <article v-else class="project-doc plain-text">{{ text }}</article>
  </div>
  <MonacoSurface
    v-else-if="useEditor"
    ref="source"
    :key="filename"
    :filename="filename"
    :text="displayed"
    :wrap="wrap"
    :position="position"
    @failure="editorFailed = true"
  />
  <CodeLines
    v-else
    ref="source"
    :filename="filename"
    :text="displayed"
    :wrap="wrap"
    :start="start"
    :position="previewing ? undefined : position"
    :excerpt="!local"
  />
</template>
