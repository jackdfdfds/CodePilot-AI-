<script setup lang="ts">
import { computed, defineAsyncComponent, watch, ref, shallowRef, nextTick } from 'vue'
import {
  ArrowLeft,
  Check,
  ChevronDown,
  ChevronRight,
  Files,
  Folder,
  History,
  RefreshCw,
  Search,
  X,
  Plus,
  Maximize2,
  Minimize2,
  LoaderCircle,
} from '@lucide/vue'
import type { Workspace, Catalog, FileTarget, Preview, SearchResult, SearchMode } from './types'
import { addPath, includesPath } from './scope'
import { request } from './useWorkbench'
import { actionName, missingText, fmt, readingRange, sizeText, shortName, sourceLines } from './present'
import FileIcon from './FileIcon.vue'
const SourceCode = defineAsyncComponent(() => import('./SourceCode.vue'))
const props = defineProps<{
  space?: Workspace
  smartEnabled: boolean
  selected: string[]
  selectionLocked: boolean
  catalog?: Catalog
  loading: boolean
  error: string
  expanded: boolean
  target: FileTarget
}>()
const emit = defineEmits<{
  choose: [files: string[]]
  close: []
  expand: []
  refresh: []
  reading: [id?: string]
}>()
const base = 'workspaces/' + props.space?.id
const warning = ref('')
const view = shallowRef<FileTarget>({ path: '' })
const filename = computed(() => view.value.path)
const source = computed(() => view.value.op)
const preview = ref<Preview>()
const unavailable = ref('')
const history = ref<FileTarget[]>([])
const saved = ref(false)
const missingLine = computed(
  () => !!preview.value && (view.value.endLine || view.value.line || 0) > preview.value.total,
)
const excerptStatus = computed(() => {
  if (!props.space) return '项目已归档'
  if (!preview.value) return '当前文件暂不可用'
  if (view.value.preferSnapshot && changed.value) return '文件已变更，显示回答时的原文'
  return missingLine.value ? '当前文件缺少引用行' : '回答时读取的内容'
})
const changed = computed(() => {
  const op = source.value
  const file = preview.value
  if (!op?.result || !file) return false
  // Compare only what the agent saw, preserving blank lines across different line endings.
  const start = (op.start_line || 1) - 1
  const lines = sourceLines(file.text)
  if (op.warning?.includes('超过字符上限')) return !lines[start]?.startsWith(op.result)
  return sourceLines(op.result, true).some((line, i) => lines[start + i] !== line)
})
const listing = ref<HTMLElement>()
let treeTop = 0
const parentPath = computed(() => filename.value.split('/').slice(0, -1).join(' / '))
const highlight = computed(() =>
  view.value.preferSnapshot && changed.value
    ? 0
    : (view.value.line || 0) <= (preview.value?.total || 0)
      ? view.value.line
      : 0,
)
const term = ref('')
const input = ref<HTMLInputElement>()
const results = ref<SearchResult>()
const finding = ref(false)
const searchMode = ref<SearchMode>('exact')
const modes = computed<SearchMode[]>(() => (props.smartEnabled ? ['exact', 'smart'] : ['exact']))
const smart = computed(() => results.value?.engine === 'hybrid' || results.value?.engine === 'bm25')
const selectedOnly = ref(false)
const collapsed = ref(new Set<string>())
let searchID = 0
let ticket = 0
const paths = computed(() => props.catalog?.files.map((f) => f.path) || [])
const sizes = computed(() => new Map(props.catalog?.files.map((f) => [f.path, sizeText(f.size)])))
const filtered = computed(() =>
  paths.value.filter(
    (p) =>
      (!selectedOnly.value || includesPath(props.selected, p)) &&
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
function inherited(path: string) {
  return includesPath(props.selected, path) && !props.selected.includes(path)
}
function selectionDisabled(path: string) {
  return (
    props.selectionLocked ||
    inherited(path) ||
    (props.selected.length >= 12 && addPath(props.selected, path).length > 12)
  )
}
function toggle(path: string) {
  const has = props.selected.includes(path)
  const next = has ? props.selected.filter((f) => f !== path) : addPath(props.selected, path)
  if (next.length > 12) {
    warning.value = '最多引用 12 个文件或目录。'
    return
  }
  warning.value = ''
  if (!next.length) selectedOnly.value = false
  emit('choose', next)
}
function back() {
  ticket++
  history.value = []
  view.value = { path: '' }
  emit('reading')
  warning.value = ''
  preview.value = undefined
  saved.value = false
  nextTick(() => listing.value?.scrollTo(0, treeTop))
}
function refresh() {
  back()
  term.value = ''
  results.value = undefined
  collapsed.value.clear()
  emit('refresh')
}
function navigate(path: string, section: string, top: number) {
  history.value.push({ path: filename.value, op: source.value, scroll: top })
  if (history.value.length > 20) history.value.shift()
  void open({ path, anchor: section })
}
function previous() {
  const item = history.value.pop()
  if (item) void open(item)
  else back()
}
async function open(file: FileTarget) {
  const { path, op } = file
  if (!path && !op) {
    back()
    return
  }
  if (listing.value) treeTop = listing.value.scrollTop
  const tag = ++ticket
  view.value = file
  emit('reading', op?.id)
  saved.value = !props.space && !!op
  preview.value = undefined
  unavailable.value = ''
  warning.value = ''
  if (!path || !props.space) return
  try {
    const result = await request<Preview>(base + '/preview', {
      file: path,
      whole: true,
      version: file.version,
    })
    if (tag !== ticket) return
    preview.value = result
    if (file.preferSnapshot && changed.value) saved.value = true
    if (missingLine.value) {
      if (op) saved.value = true
      else warning.value = '此行已不存在，已打开当前文件。'
    }
  } catch (e) {
    if (tag !== ticket) return
    if (op) {
      unavailable.value = missingText(e)
      saved.value = true
    } else warning.value = missingText(e)
  }
}
async function search(mode: SearchMode) {
  if (!props.space || (finding.value && searchMode.value === mode) || term.value.trim().length < 2) return
  const tag = ++searchID
  results.value = undefined
  searchMode.value = mode
  finding.value = true
  warning.value = ''
  try {
    const data = await request<SearchResult>(base + '/search', {
      query: term.value.trim(),
      mode: mode === 'smart' ? mode : undefined,
      selected_files: props.smartEnabled && selectedOnly.value ? props.selected : undefined,
    })
    if (tag === searchID) results.value = data
  } catch (e) {
    if (tag === searchID) warning.value = missingText(e)
  } finally {
    if (tag === searchID) finding.value = false
  }
}
function showFiles() {
  warning.value = ''
  searchID++
  results.value = undefined
  finding.value = false
}
function restrict() {
  term.value = ''
  showFiles()
  selectedOnly.value = !selectedOnly.value
  collapsed.value.clear()
}
watch(term, () => {
  showFiles()
  collapsed.value.clear()
})
watch(
  () => props.selected,
  (selected, prior) => {
    // Creating a turn restores a new array even when the selected paths haven't changed.
    if (selected.length === prior.length && selected.every((path, i) => path === prior[i])) return
    if (selectedOnly.value) showFiles()
    if (!selected.length) selectedOnly.value = false
  },
)
watch(
  () => props.target,
  (t) => {
    history.value = []
    void open(t)
    if (!t.path && !t.op) nextTick(() => input.value?.focus())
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
  <aside class="files-pane" :class="{ expanded }" aria-label="项目文件面板" tabindex="-1">
    <header class="pane-header" :class="{ 'reading-file': filename || source }">
      <template v-if="filename || source">
        <button
          v-if="space"
          class="icon"
          :aria-label="history.length ? '返回上一文件' : '返回文件列表'"
          :title="history.length ? '返回上一文件' : '返回文件列表'"
          @click="previous"
        >
          <ArrowLeft />
        </button>
        <FileIcon v-if="filename" :path="filename" />
        <Search v-else-if="source?.tool === 'search_code'" />
        <Folder v-else />
        <div v-if="filename" class="reader-title" :title="filename" aria-live="polite">
          <h2>{{ shortName(filename) }}</h2>
          <small v-if="parentPath">{{ parentPath }}</small>
        </div>
        <div v-else-if="source" class="reader-title" :title="actionName(source)">
          <h2>{{ actionName(source) }}</h2>
          <small>本次操作结果</small>
        </div>
      </template>
      <template v-else
        ><h2>项目文件</h2>
        <small v-if="catalog">{{ fmt(catalog.files.length) }}</small></template
      >
      <button
        v-if="history.length"
        class="icon"
        title="返回文件列表"
        aria-label="返回文件列表"
        @click="back"
      >
        <Files />
      </button>
      <span class="grow" />
      <button
        v-if="!filename && !source"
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
    <div v-if="warning || (error && !source)" class="alert" role="alert">{{ warning || error }}</div>
    <template v-if="filename">
      <template v-if="saved && source">
        <SourceCode
          :text="source.result || ''"
          :filename="filename"
          :start="source.start_line || 1"
          :line="view.line"
          :end-line="view.endLine"
          :excerpt="readingRange(source)"
        />
        <div class="pager">
          <small role="status" :title="unavailable || undefined">{{ excerptStatus }}</small>
          <button v-if="preview" class="secondary" @click="saved = false">查看当前文件</button>
          <button v-else-if="space" class="text-btn" @click="open(view)"><RefreshCw />重试</button>
        </div>
      </template>
      <template v-else-if="preview">
        <SourceCode
          :text="preview.text"
          :filename="filename"
          :start="preview.start"
          :line="highlight"
          :end-line="view.endLine"
          :total="preview.total"
          :paths="paths"
          :workspace="space?.kind === 'local' ? space.id : undefined"
          :anchor="view.anchor"
          :scroll="view.scroll"
          @navigate="navigate"
        />
        <div class="pager">
          <small v-if="changed" role="status" class="source-changed">引用内容已变化</small>
          <small v-else
            >{{ filename.toLowerCase().endsWith('.json') ? '原文 ' : '' }}{{ fmt(preview.total) }} 行<span
              v-if="!source && sizes.has(filename)"
            >
              · {{ sizes.get(filename) }}</span
            ></small
          >
          <button
            v-if="source"
            class="text-btn show-excerpt"
            aria-label="查看读取片段"
            :title="'查看回答时读取的内容 · ' + readingRange(source)"
            @click="saved = true"
          >
            <History />读取片段
          </button>
          <button
            class="secondary"
            :aria-pressed="includesPath(selected, filename)"
            :disabled="selectionDisabled(filename)"
            @click="toggle(filename)"
          >
            <Check v-if="includesPath(selected, filename)" /><Plus v-else />{{
              inherited(filename) ? '目录已选' : selected.includes(filename) ? '已选择' : '选择文件'
            }}
          </button>
        </div>
      </template>
      <div v-else-if="!warning" class="empty"><LoaderCircle class="spin" />正在读取…</div>
    </template>
    <pre v-else-if="source" :key="source.id" class="raw-result" tabindex="0">{{
      source.result || '没有返回内容'
    }}</pre>
    <template v-else>
      <form class="search-field" @submit.prevent="search('exact')">
        <Search /><input
          ref="input"
          v-model="term"
          aria-label="搜索文件或代码"
          :placeholder="smartEnabled ? '文件名或问题，回车精确搜索' : '查找文件，按回车搜索代码'"
          maxlength="80"
        />
        <button type="button" class="icon" v-if="term" aria-label="清空搜索" @click="term = ''">
          <X />
        </button>
      </form>
      <div class="search-options" v-if="term.trim()">
        <button :aria-pressed="!results && !finding" @click="showFiles">
          文件名 {{ filtered.length }}
        </button>
        <button
          v-for="mode in modes"
          :key="mode"
          :aria-pressed="(!!results || finding) && searchMode === mode"
          :disabled="(finding && searchMode === mode) || term.trim().length < 2"
          @click="search(mode)"
        >
          {{ mode === 'smart' ? '智能检索' : '精确搜索' }}
        </button>
      </div>
      <div class="empty" v-if="loading"><LoaderCircle class="spin" />正在读取目录…</div>
      <div class="empty" role="status" v-else-if="finding">
        <LoaderCircle class="spin" />{{ searchMode === 'smart' ? '正在更新本地索引并检索…' : '搜索中…' }}
      </div>
      <div ref="listing" class="tree matches" v-else-if="results">
        <small role="status">
          {{
            smart ? '相关片段 ' + results.matches.length : '命中 ' + results.matches.length + ' 个文件'
          }}，已检查 {{ results.scanned }} 个，跳过 {{ results.skipped }} 个{{
            results.limited ? '，仅展示部分结果' : ''
          }}</small
        >
        <small v-if="results.warning" class="search-warning">{{ results.warning }}</small>
        <section v-for="hit in results.matches" :key="hit.path + ('start' in hit ? ':' + hit.start : '')">
          <template v-if="'lines' in hit">
            <button
              class="match"
              :title="hit.path"
              @click="open({ path: hit.path, line: hit.lines[0], version: hit.version })"
            >
              <FileIcon :path="hit.path" />{{ hit.path }}
            </button>
            <div class="hits">
              <button
                v-for="line in hit.lines"
                :key="line"
                @click="open({ path: hit.path, line, version: hit.version })"
              >
                第 {{ line }} 行
              </button>
            </div>
          </template>
          <button
            v-else
            class="located"
            :title="hit.path"
            @click="open({ path: hit.path, line: hit.start, endLine: hit.end, version: hit.version })"
          >
            <span class="match"><FileIcon :path="hit.path" />{{ hit.path }}</span>
            <span class="location"
              ><code>{{ hit.symbol || '模块 / 文本' }}</code
              ><span>第 {{ hit.start }}{{ hit.end === hit.start ? '' : '–' + hit.end }} 行</span></span
            >
          </button>
        </section>
        <div class="empty" v-if="!results.matches.length">未找到匹配的代码</div>
      </div>
      <div ref="listing" class="tree" v-else>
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
          <input
            v-if="row.folder"
            type="checkbox"
            :aria-label="'选取目录 ' + row.path"
            :title="inherited(row.path + '/') ? '已包含在上级目录中' : '引用整个目录（包含子目录）'"
            :checked="includesPath(selected, row.path + '/')"
            :disabled="selectionDisabled(row.path + '/')"
            @change="toggle(row.path + '/')"
          />
          <template v-else>
            <button class="tree-file" :title="row.path" @click="open({ path: row.path })">
              <FileIcon :path="row.path" /><span>{{ row.name }}</span>
            </button>
            <small class="file-size">{{ sizes.get(row.path) }}</small>
            <input
              type="checkbox"
              :aria-label="'选取 ' + row.path"
              :checked="includesPath(selected, row.path)"
              :title="inherited(row.path) ? '已包含在所选目录中' : '选择此文件'"
              :disabled="selectionDisabled(row.path)"
              @change="toggle(row.path)"
            />
          </template>
        </div>
      </div>
      <div class="pane-footer">
        <button class="text-btn" v-if="selected.length" :aria-pressed="selectedOnly" @click="restrict">
          {{ selectedOnly ? '显示全部' : '已选 ' + selected.length + ' / 12' }}
        </button>
        <small v-else>{{ catalog?.limited ? '已达到目录显示上限' : '勾选文件或目录来限定范围' }}</small>
        <button class="secondary" @click="emit('close')">完成</button>
      </div>
    </template>
  </aside>
</template>
