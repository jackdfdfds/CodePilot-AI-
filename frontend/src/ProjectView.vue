<script setup lang="ts">
import { computed, watch, ref, nextTick } from 'vue'
import {
  ArrowLeft,
  Check,
  ChevronDown,
  ChevronRight,
  ChevronLeft,
  Folder,
  RefreshCw,
  Search,
  X,
  Plus,
  Maximize2,
  Minimize2,
  LoaderCircle,
} from '@lucide/vue'
import type { Workspace, Catalog, Preview, SearchResult } from './types'
import { request } from './useWorkbench'
import { missingText, fmt, sizeText } from './present'
import SourceCode from './SourceCode.vue'
import FileIcon from './FileIcon.vue'
const props = defineProps<{
  space: Workspace
  selected: string[]
  catalog?: Catalog
  loading: boolean
  error: string
  expanded: boolean
  target: { path: string; line: number }
}>()
const emit = defineEmits<{ choose: [files: string[]]; close: []; expand: []; refresh: [] }>()
const base = 'workspaces/' + props.space.id
const warning = ref('')
const filename = ref('')
const preview = ref<Preview>()
const earlier: number[] = []
const highlight = ref(0)
const term = ref('')
const input = ref<HTMLInputElement>()
const results = ref<SearchResult>()
const finding = ref(false)
const selectedOnly = ref(false)
const collapsed = ref(new Set<string>())
let searchID = 0
let ticket = 0
const paths = computed(() => props.catalog?.files.map((f) => f.path) || [])
const sizes = computed(() => new Map(props.catalog?.files.map((f) => [f.path, sizeText(f.size)])))
const filtered = computed(() =>
  paths.value.filter(
    (p) =>
      (!selectedOnly.value || props.selected.includes(p)) &&
      p.toLowerCase().includes(term.value.trim().toLowerCase()),
  ),
)
const compare = new Intl.Collator('zh-CN', { numeric: true })
type Row = { path: string; name: string; folder: boolean; depth: number }
const tree = computed(() => {
  const list: Row[] = []
  const seen = new Set<string>()
  const ordered = filtered.value
    .map((p) => p.split('/'))
    .sort((a, b) => {
      for (let i = 0; i < Math.min(a.length, b.length); i++) {
        if (a[i] === b[i]) continue
        const diff = Number(a.length === i + 1) - Number(b.length === i + 1)
        return diff || compare.compare(a[i], b[i])
      }
      return a.length - b.length
    })
  for (const parts of ordered) {
    let path = ''
    for (let i = 0; i < parts.length; i++) {
      const name = parts[i]
      path = path ? path + '/' + name : name
      if (!seen.has(path)) {
        seen.add(path)
        list.push({ path, name, folder: i < parts.length - 1, depth: i })
      }
      if (collapsed.value.has(path)) break
    }
  }
  return list
})
function fold(path: string) {
  if (collapsed.value.has(path)) collapsed.value.delete(path)
  else collapsed.value.add(path)
}
function toggle(path: string) {
  const has = props.selected.includes(path)
  if (!has && props.selected.length >= 12) {
    warning.value = '最多选择 12 个文件。'
    return
  }
  warning.value = ''
  const next = has ? props.selected.filter((f) => f !== path) : [...props.selected, path]
  if (!next.length) selectedOnly.value = false
  emit('choose', next)
}
function back() {
  ticket++
  filename.value = ''
  warning.value = ''
  preview.value = undefined
}
function refresh() {
  back()
  term.value = ''
  results.value = undefined
  collapsed.value.clear()
  emit('refresh')
}
async function open(path: string, start = 1, line = 0, paging = false) {
  if (!path) {
    back()
    return
  }
  if (!paging) earlier.length = 0
  const tag = ++ticket
  filename.value = path
  highlight.value = line
  preview.value = undefined
  warning.value = ''
  try {
    const result = await request<Preview>(base + '/preview', { file: path, start_line: start })
    if (tag !== ticket) return
    if (line > result.end && line > start && line <= result.total) {
      void open(path, line, line)
      return
    }
    if (result.total && result.end < start) {
      warning.value = '此行已不存在，请刷新文件。'
      return
    }
    preview.value = result
  } catch (e) {
    if (tag === ticket) warning.value = missingText(e)
  }
}
function page(forward: boolean) {
  const p = preview.value
  if (!p) return
  if (forward) earlier.push(p.start)
  const start = forward ? p.end + 1 : (earlier.pop() ?? Math.max(1, p.start - 160))
  void open(filename.value, start, 0, true)
}
async function search() {
  if (finding.value || term.value.trim().length < 2) return
  const tag = ++searchID
  finding.value = true
  warning.value = ''
  try {
    const data = await request<SearchResult>(base + '/search', { query: term.value.trim() })
    if (tag === searchID) results.value = data
  } catch (e) {
    if (tag === searchID) warning.value = missingText(e)
  } finally {
    if (tag === searchID) finding.value = false
  }
}
function showFiles() {
  searchID++
  results.value = undefined
  finding.value = false
}
function restrict() {
  term.value = ''
  selectedOnly.value = !selectedOnly.value
  collapsed.value.clear()
}
watch(term, () => {
  showFiles()
  collapsed.value.clear()
})
watch(
  () => props.selected.length,
  (n) => {
    if (!n) selectedOnly.value = false
  },
)
watch(
  () => props.target,
  (t) => {
    void open(t.path, Math.max(1, t.line - 4), t.line)
    if (!t.path) nextTick(() => input.value?.focus())
  },
  { immediate: true },
)
watch(
  () => props.catalog,
  () => {
    if (paths.value.length > 75 && !term.value)
      collapsed.value = new Set(paths.value.filter((p) => p.includes('/')).map((p) => p.split('/')[0]))
  },
  { immediate: true },
)
</script>
<template>
  <aside class="files-pane" :class="{ expanded }" aria-label="项目文件面板">
    <header class="pane-header">
      <button class="icon" v-if="filename" aria-label="返回文件列表" @click="back"><ArrowLeft /></button>
      <h2>{{ filename ? '文件预览' : '项目文件' }}</h2>
      <small v-if="filename">{{ sizes.get(filename) }}</small>
      <small v-else-if="catalog">{{ fmt(catalog.files.length) }}</small>
      <span class="grow" />
      <button
        v-if="!filename"
        class="icon"
        title="刷新文件"
        aria-label="刷新文件"
        :disabled="loading"
        @click="refresh"
      >
        <RefreshCw :class="{ spin: loading }" />
      </button>
      <button
        class="icon expand"
        :title="expanded ? '收起面板' : '放大面板'"
        :aria-label="expanded ? '收起面板' : '放大面板'"
        @click="emit('expand')"
      >
        <Minimize2 v-if="expanded" /><Maximize2 v-else />
      </button>
      <button class="icon" aria-label="关闭项目文件" @click="emit('close')"><X /></button>
    </header>
    <div v-if="error || warning" class="alert" role="alert">{{ warning || error }}</div>
    <template v-if="filename">
      <template v-if="preview">
        <SourceCode :text="preview.text" :filename="filename" :start="preview.start" :line="highlight" />
        <div class="pager">
          <small v-if="preview.total"
            >{{ preview.start }}–{{ preview.end }} / {{ preview.total }} 行{{
              preview.clipped ? ' · 长行已截取' : ''
            }}</small
          >
          <small v-else>空文件</small>
          <button class="icon" aria-label="上一段" :disabled="preview.start <= 1" @click="page(false)">
            <ChevronLeft />
          </button>
          <button
            class="icon"
            aria-label="下一段"
            :disabled="preview.end >= preview.total"
            @click="page(true)"
          >
            <ChevronRight />
          </button>
          <button class="secondary" :aria-pressed="selected.includes(filename)" @click="toggle(filename)">
            <Check v-if="selected.includes(filename)" /><Plus v-else />{{
              selected.includes(filename) ? '已选择' : '选择文件'
            }}
          </button>
        </div>
      </template>
      <div v-else-if="!warning" class="empty"><LoaderCircle class="spin" />正在读取…</div>
    </template>
    <template v-else>
      <form class="search-field" @submit.prevent="search">
        <Search /><input
          ref="input"
          v-model="term"
          aria-label="搜索文件或代码"
          placeholder="查找文件，按回车搜索代码"
          maxlength="80"
        />
        <button type="button" class="icon" v-if="term" aria-label="清空搜索" @click="term = ''">
          <X />
        </button>
      </form>
      <div class="search-options" v-if="term.trim()">
        <button :aria-pressed="!results" @click="showFiles">文件名 {{ filtered.length }}</button>
        <button :aria-pressed="!!results" :disabled="finding || term.trim().length < 2" @click="search">
          {{ finding ? '搜索中…' : '项目代码' }}
        </button>
      </div>
      <div class="empty" v-if="loading"><LoaderCircle class="spin" />正在读取目录…</div>
      <div class="tree matches" v-else-if="results">
        <small
          >命中 {{ results.matches.length }} 个文件，已检查 {{ results.scanned }} 个，跳过
          {{ results.skipped }} 个{{ results.limited ? '，仅展示部分结果' : '' }}</small
        >
        <section v-for="hit in results.matches" :key="hit.path">
          <button
            class="match"
            :title="hit.path"
            @click="open(hit.path, Math.max(1, hit.lines[0] - 4), hit.lines[0])"
          >
            <FileIcon :path="hit.path" />{{ hit.path }}
          </button>
          <div class="hits">
            <button
              v-for="line in hit.lines"
              :key="line"
              @click="open(hit.path, Math.max(1, line - 4), line)"
            >
              第 {{ line }} 行
            </button>
          </div>
        </section>
        <div class="empty" v-if="!results.matches.length">未找到匹配的代码</div>
      </div>
      <div class="tree" v-else>
        <p v-if="!tree.length" class="empty">没有匹配的文件</p>
        <div
          v-for="row in tree"
          :key="row.path"
          :style="{ paddingLeft: Math.min(row.depth, 8) * 15 + 'px' }"
          class="tree-row"
        >
          <button
            class="tree-dir"
            v-if="row.folder"
            :title="row.path"
            :aria-expanded="!collapsed.has(row.path)"
            @click="fold(row.path)"
          >
            <ChevronRight v-if="collapsed.has(row.path)" /><ChevronDown v-else /><Folder /><span>{{
              row.name
            }}</span>
          </button>
          <template v-else>
            <button class="tree-file" :title="row.path" @click="open(row.path)">
              <FileIcon :path="row.path" /><span>{{ row.name }}</span>
            </button>
            <small class="file-size">{{ sizes.get(row.path) }}</small>
            <input
              type="checkbox"
              :aria-label="'选取 ' + row.path"
              :checked="selected.includes(row.path)"
              :disabled="!selected.includes(row.path) && selected.length >= 12"
              @change="toggle(row.path)"
            />
          </template>
        </div>
      </div>
      <div class="pane-footer">
        <button class="text-btn" v-if="selected.length" :aria-pressed="selectedOnly" @click="restrict">
          {{ selectedOnly ? '显示全部' : '已选 ' + selected.length + ' / 12' }}
        </button>
        <small v-else>{{ catalog?.limited ? '已达到目录显示上限' : '勾选文件可限定提问范围' }}</small>
        <button class="secondary" @click="emit('close')">完成</button>
      </div>
    </template>
  </aside>
</template>
