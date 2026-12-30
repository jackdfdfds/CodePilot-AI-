<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { editor } from 'monaco-editor/editor'
import type { ReaderPosition } from './types'
import { LoaderCircle } from '@lucide/vue'

const props = defineProps<{
  filename: string
  text: string
  original?: string
  wrap: boolean
  split?: boolean
  position?: ReaderPosition
}>()
const emit = defineEmits<{ ready: [count: number]; failure: [] }>()
const host = ref<HTMLElement>()
const waiting = ref(true)
const failed = ref(false)
const focusLine = ref(0)
let surface: editor.IStandaloneCodeEditor | undefined
let diff: editor.IStandaloneDiffEditor | undefined
let marks: editor.IEditorDecorationsCollection | undefined
let models: editor.ITextModel[] = []
let observer: MutationObserver | undefined
let disposed = false
function go({ line = 0, endLine = line, scrollLine }: ReaderPosition = {}) {
  if (!surface) return
  const model = surface.getModel()
  const scrollTop = scrollLine && scrollLine > 1 ? surface.getTopForLineNumber(scrollLine) : 0
  if (!model || line < 1 || line > model.getLineCount()) {
    marks?.clear()
    focusLine.value = 0
    surface.setScrollPosition({ scrollTop, scrollLeft: 0 })
    return
  }
  focusLine.value = line
  const end = Math.min(model.getLineCount(), Math.max(line, endLine))
  marks?.set([
    {
      range: {
        startLineNumber: line,
        startColumn: 1,
        endLineNumber: end,
        endColumn: model.getLineMaxColumn(end),
      },
      options: {
        isWholeLine: true,
        className: 'source-highlight',
        linesDecorationsClassName: 'source-highlight-margin',
      },
    },
  ])
  surface.setPosition({ lineNumber: line, column: 1 })
  if (scrollLine) surface.setScrollPosition({ scrollTop, scrollLeft: 0 })
  else if (end - line > 10) surface.revealLineNearTop(line)
  else surface.revealLinesInCenter(line, end)
}
function scrollAnchor() {
  if (!surface) return props.position?.scrollLine
  const visible = surface.getVisibleRanges()
  if (visible.some((r) => r.startLineNumber <= focusLine.value && focusLine.value <= r.endLineNumber))
    return undefined
  return visible[0]?.startLineNumber || props.position?.scrollLine
}
function move(direction: 'next' | 'previous') {
  diff?.goToDiff(direction)
}
function ready(count: number) {
  if (disposed) return
  waiting.value = false
  emit('ready', count)
}
function dispose() {
  observer?.disconnect()
  if (diff) {
    diff.setModel(null)
    diff.dispose()
  } else surface?.dispose()
  models.forEach((m) => m.dispose())
  models = []
  surface = undefined
  diff = undefined
}
onMounted(async () => {
  try {
    const { editor, theme, languageOf } = await import('./monaco')
    if (disposed || !host.value) return
    const language = languageOf(props.filename)
    const options: editor.IStandaloneEditorConstructionOptions = {
      theme: theme(),
      autoDetectHighContrast: false,
      readOnly: true,
      domReadOnly: true,
      automaticLayout: true,
      minimap: { enabled: false },
      scrollBeyondLastLine: false,
      scrollBeyondLastColumn: 4,
      wordWrap: props.wrap ? 'on' : 'off',
      wrappingIndent: 'same',
      lineNumbersMinChars: 3,
      lineDecorationsWidth: 10,
      renderLineHighlight: 'none',
      renderWhitespace: 'none',
      padding: { top: 14, bottom: 18 },
      fontFamily: "'Cascadia Code','SFMono-Regular',Consolas,'Microsoft YaHei',monospace",
      fontSize: 13.5,
      lineHeight: 23,
      fontLigatures: false,
      glyphMargin: false,
      folding: false,
      links: false,
      stickyScroll: { enabled: false },
      smoothScrolling: false,
      contextmenu: false,
      overviewRulerLanes: 0,
      overviewRulerBorder: false,
      hideCursorInOverviewRuler: true,
      matchBrackets: 'never',
      unicodeHighlight: { ambiguousCharacters: false, nonBasicASCII: false },
      unusualLineTerminators: 'off',
      scrollbar: { verticalScrollbarSize: 9, horizontalScrollbarSize: 9 },
      ariaLabel: '源文件内容 ' + props.filename,
    }
    const modified = editor.createModel(props.text, language)
    models.push(modified)
    if (props.original !== undefined) {
      const original = editor.createModel(props.original, language)
      models.push(original)
      diff = editor.createDiffEditor(host.value, {
        ...options,
        originalEditable: false,
        renderSideBySide: !!props.split,
        useInlineViewWhenSpaceIsLimited: false,
        diffWordWrap: props.wrap ? 'on' : 'off',
        renderOverviewRuler: false,
        renderMarginRevertIcon: false,
        renderGutterMenu: false,
        ignoreTrimWhitespace: false,
        renderIndicators: true,
        renderValidationDecorations: 'off',
        originalAriaLabel: '修改前 ' + props.filename,
        modifiedAriaLabel: '修改后 ' + props.filename,
      })
      diff.onDidUpdateDiff(() => {
        if (!diff || disposed) return
        const changes = diff.getLineChanges()
        if (changes !== null) ready(changes.length)
      })
      diff.setModel({ original, modified })
      diff.revealFirstDiff()
    } else {
      surface = editor.create(host.value, { ...options, model: modified })
      marks = surface.createDecorationsCollection()
      go(props.position)
      ready(0)
    }
    observer = new MutationObserver(() => editor.setTheme(theme()))
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] })
  } catch {
    dispose()
    if (!disposed) {
      failed.value = true
      waiting.value = false
      emit('failure')
    }
  }
})
watch(() => props.position, go)
watch(
  () => [props.wrap, props.split],
  () => {
    const wordWrap = props.wrap ? 'on' : 'off'
    surface?.updateOptions({ wordWrap })
    diff?.updateOptions({ wordWrap, diffWordWrap: wordWrap, renderSideBySide: !!props.split })
  },
)
onBeforeUnmount(() => {
  disposed = true
  dispose()
})
defineExpose({ scrollAnchor, move })
</script>
<template>
  <div class="monaco-container" :aria-busy="waiting" :data-focus-line="focusLine || undefined">
    <div class="monaco-surface" ref="host" />
    <div v-if="waiting" class="monaco-wait"><LoaderCircle class="spin" />正在加载代码…</div>
    <div v-else-if="failed && original !== undefined" class="diff-fallback">
      <p>对比视图无法加载，以下显示完整原文和提案。</p>
      <h3>修改前</h3>
      <pre>{{ original || '（空）' }}</pre>
      <h3>修改后</h3>
      <pre>{{ text || '（空）' }}</pre>
    </div>
  </div>
</template>
