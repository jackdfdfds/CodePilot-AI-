<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import {
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  CodeXml,
  FileCode2,
  Files,
  Folder,
  FolderOpen,
  GitBranch,
  LockKeyhole,
  Plus,
  RefreshCw,
  Search,
  ShieldCheck,
  X,
} from '@lucide/vue'
import type { Catalog, Preview, SearchResult, Workspace } from './types'
import { request } from './useWorkbench'
import OutputText from './OutputText.vue'
import { fmt } from './present'

const props = defineProps<{ space: Workspace; selected: string[]; enabled: boolean; active: boolean }>()
const emit = defineEmits<{ choose: [files: string[]]; create: []; switch: [] }>()
const base = 'workspaces/' + props.space.id
const files = ref<Catalog>()
const error = ref('')
const previewError = ref('')
const loading = ref(false)
const filename = ref('')
const preview = ref<Preview>()
const term = ref('')
const query = ref('')
const results = ref<SearchResult>()
const searching = ref(false)
const highlight = ref(0)
const collapsed = ref(new Set<string>())
const selectedOnly = ref(false)
const previewPane = ref<HTMLElement>()
const earlierPages: number[] = []
let openVersion = 0
let searchVersion = 0
const paths = computed(() => files.value?.files.map((f) => f.path) || [])
const missing = computed(() => (files.value ? props.selected.filter((f) => !paths.value.includes(f)) : []))
const canCreate = computed(
  () => props.enabled && (props.active || (!!files.value && !loading.value && !missing.value.length)),
)
const filtered = computed(() =>
  paths.value.filter(
    (path) =>
      (!selectedOnly.value || props.selected.includes(path)) &&
      path.toLowerCase().includes(term.value.toLowerCase().trim()),
  ),
)
type Row = { name: string; path: string; depth: number; directory: boolean }
const tree = computed(() => {
  const rows: Row[] = []
  const seen = new Set<string>()
  const ordered = [...filtered.value].sort((a, b) => a.localeCompare(b, 'zh-CN', { numeric: true }))
  for (const path of ordered) {
    const parts = path.split('/')
    let prefix = ''
    for (let i = 0; i < parts.length; i++) {
      const name = parts[i]
      prefix = prefix ? prefix + '/' + name : name
      if (!seen.has(prefix)) {
        seen.add(prefix)
        rows.push({ name, path: prefix, depth: i, directory: i !== parts.length - 1 })
      }
      if (collapsed.value.has(prefix)) break
    }
  }
  return rows
})
function toggleFolder(name: string) {
  const set = collapsed.value
  if (set.has(name)) set.delete(name)
  else set.add(name)
}
function toggleSelectedOnly() {
  term.value = ''
  selectedOnly.value = !selectedOnly.value
}
function clearSelection() {
  selectedOnly.value = false
  emit('choose', [])
}
function removeMissing() {
  const keep = props.selected.filter((f) => !missing.value.includes(f))
  if (!keep.length) selectedOnly.value = false
  emit('choose', keep)
}
function toggleFile(file: string) {
  const exists = props.selected.includes(file)
  if (!exists && props.selected.length >= 12) {
    error.value = '每次最多限定 12 个文件，请先取消部分选择。'
    return
  }
  error.value = ''
  const next = exists ? props.selected.filter((item) => item !== file) : [...props.selected, file]
  if (!next.length) selectedOnly.value = false
  emit('choose', next)
}
async function refresh() {
  loading.value = true
  error.value = ''
  previewError.value = ''
  filename.value = ''
  preview.value = undefined
  openVersion++
  term.value = ''
  searchVersion++
  searching.value = false
  results.value = undefined
  collapsed.value.clear()
  selectedOnly.value = false
  try {
    // A deleted selection must never silently turn into "all files".
    files.value = await request<Catalog>(base + '/files')
  } catch (e) {
    files.value = undefined
    error.value = e instanceof Error ? e.message : '目录无法打开。'
  } finally {
    loading.value = false
  }
}
function turnPage(forward: boolean) {
  const current = preview.value
  if (!current) return
  if (forward) earlierPages.push(current.start)
  const start = forward ? current.end + 1 : (earlierPages.pop() ?? Math.max(1, current.start - 160))
  void open(filename.value, start, 0, true)
}
async function open(path: string, start = 1, line = 0, paging = false) {
  if (!paging) earlierPages.length = 0
  const ticket = ++openVersion
  filename.value = path
  preview.value = undefined
  previewError.value = ''
  highlight.value = line
  try {
    const data = await request<Preview>(base + '/preview', { file: path, start_line: start })
    if (ticket !== openVersion) return
    if (line && line > data.end && line > start && line <= data.total) {
      void open(path, line, line)
      return
    }
    if (data.total && data.end < start) {
      previewError.value = '当前行已超出文件范围，请刷新项目确认最新内容。'
      return
    }
    preview.value = data
    await nextTick()
    if (window.matchMedia('(max-width: 800px)').matches) {
      previewPane.value?.scrollIntoView({ block: 'nearest' })
    }
  } catch (e) {
    if (ticket === openVersion) previewError.value = e instanceof Error ? e.message : '暂时无法查看。'
  }
}
async function find() {
  if (term.value.trim().length < 2 || searching.value) return
  const ticket = ++searchVersion
  searching.value = true
  error.value = ''
  try {
    const data = await request<SearchResult>(base + '/search', { query: term.value.trim() })
    if (ticket === searchVersion) {
      query.value = term.value.trim()
      results.value = data
    }
  } catch (e) {
    if (ticket === searchVersion) error.value = e instanceof Error ? e.message : '搜索失败。'
  } finally {
    if (ticket === searchVersion) searching.value = false
  }
}
watch(term, () => {
  collapsed.value.clear()
  results.value = undefined
  searchVersion++
  searching.value = false
})
void refresh()
</script>
<template>
  <section class="task-head">
    <div class="heading">
      <div class="title-line">
        <h1>{{ space.name }}</h1>
        <span class="state completed"><LockKeyhole />只读工作区</span>
      </div>
      <p class="goal location">
        <GitBranch v-if="space.kind === 'github'" /><FolderOpen v-else />{{ space.path }}
      </p>
      <div class="meta">
        <span><Files />{{ files ? fmt(files.files.length) : '…' }} 个可用文件</span>
        <span><ShieldCheck />本机预览 · 逐项审批</span>
      </div>
    </div>
    <button class="primary start-here" :disabled="!canCreate" @click="emit('create')">
      <Plus />{{ active ? '查看当前任务' : '新建任务' }}
    </button>
  </section>
  <div class="notice error-box" v-if="error" role="alert">
    {{ error }} <button class="secondary" @click="emit('switch')">切换工作区</button>
  </div>
  <div class="notice warning scope-warning" v-if="missing.length" role="alert">
    <span>已选文件不可用，请检查文件或移除失效项。{{ missing.join('、') }}</span>
    <button class="secondary" @click="removeMissing">
      {{ missing.length === selected.length ? '清空选择，恢复全部范围' : '移除失效项' }}
    </button>
  </div>
  <div class="explorer">
    <section class="surface project-files">
      <header class="block-h">
        <h2><Files />项目文件</h2>
        <button
          class="icon-btn"
          title="刷新文件"
          aria-label="刷新文件"
          :disabled="loading"
          @click="refresh"
        >
          <RefreshCw :class="{ spin: loading }" />
        </button>
      </header>
      <form class="source-search" @submit.prevent="find">
        <Search /><input
          v-model="term"
          placeholder="筛选文件，回车搜代码"
          aria-label="搜索项目文件与代码"
          maxlength="80"
        />
        <button type="button" v-if="term" aria-label="清空搜索" @click="term = ''"><X /></button>
      </form>
      <div v-if="term.trim()" class="search-scopes">
        <button :aria-pressed="!results" @click="results = undefined">文件名 {{ filtered.length }}</button>
        <button :aria-pressed="!!results" :disabled="term.trim().length < 2 || searching" @click="find">
          {{ searching ? '搜索中…' : '搜索代码' }}
        </button>
      </div>
      <div v-if="loading" class="loading"><span class="spinner" />读取目录…</div>
      <div v-else-if="results" class="tree matches">
        <small
          >“{{ query }}” 匹配 {{ results.matches.length }} 个文件 · 检查 {{ results.scanned }} 个 · 跳过
          {{ results.skipped }} 个</small
        >
        <p v-if="results.limited">达到搜索上限，当前仅展示部分结果。</p>
        <div v-for="hit in results.matches" :key="hit.path" class="match">
          <button :title="hit.path" @click="open(hit.path, Math.max(1, hit.lines[0] - 4), hit.lines[0])">
            <FileCode2 /><span>{{ hit.path }}</span>
          </button>
          <div>
            <button v-for="n in hit.lines" :key="n" @click="open(hit.path, Math.max(1, n - 4), n)">
              第 {{ n }} 行
            </button>
          </div>
        </div>
        <p v-if="!results.matches.length">未在可搜索的内容中找到匹配。</p>
      </div>
      <div v-else class="tree">
        <p v-if="!tree.length">没有匹配的文件</p>
        <div
          v-for="row in tree"
          :key="row.path"
          :class="['entry', { current: row.path === filename }]"
          :style="{ paddingLeft: 7 + Math.min(row.depth, 6) * 13 + 'px' }"
        >
          <button
            v-if="row.directory"
            class="folder-row"
            :aria-expanded="!collapsed.has(row.path)"
            @click="toggleFolder(row.path)"
          >
            <ChevronRight v-if="collapsed.has(row.path)" /><ChevronDown v-else /><Folder /><span>{{
              row.name
            }}</span>
          </button>
          <template v-else>
            <button class="file-row" :title="row.path" @click="open(row.path)">
              <FileCode2 /><span>{{ row.name }}</span>
            </button>
            <input
              type="checkbox"
              :checked="selected.includes(row.path)"
              :aria-label="'选取 ' + row.path"
              @change="toggleFile(row.path)"
              :disabled="!selected.includes(row.path) && selected.length >= 12"
            />
          </template>
        </div>
      </div>
      <div class="scope-footer">
        <button
          v-if="selected.length"
          class="scope-link"
          :aria-pressed="selectedOnly"
          @click="toggleSelectedOnly"
        >
          <Check />已选 {{ selected.length }} / 12
        </button>
        <span v-else>未勾选时使用全部可用文件</span>
        <button v-if="selected.length" class="scope-link" @click="clearSelection">清空</button>
      </div>
    </section>
    <section ref="previewPane" class="surface project-preview">
      <header class="block-h">
        <h2><CodeXml />源码预览</h2>
        <button v-if="preview" class="scope-link" @click="toggleFile(filename)">
          <Check v-if="selected.includes(filename)" /><Plus v-else />{{
            selected.includes(filename) ? '已选入任务' : '选入任务'
          }}
        </button>
        <span v-else class="detail-meta"><LockKeyhole />仅本机可见</span>
      </header>
      <div v-if="!filename" class="explorer-empty">
        <span><FolderOpen /></span>
        <h3>选择文件，查看源码</h3>
        <p>点文件名在本机预览，勾选文件可限定分析范围。<br />也可以输入关键词，按回车跨文件搜索。</p>
        <button class="secondary" :disabled="!canCreate" @click="emit('create')">
          {{
            active
              ? '查看当前任务'
              : selected.length
                ? '分析已选的 ' + selected.length + ' 个文件'
                : '从项目开始分析'
          }}<ChevronRight />
        </button>
      </div>
      <div class="notice error-box" v-else-if="previewError" role="alert">{{ previewError }}</div>
      <div class="preview-content" v-else-if="preview">
        <OutputText
          :key="filename + preview.start"
          kind="file"
          :label="filename"
          :text="preview.text"
          :start="preview.start"
          :highlight="highlight"
        />
        <div class="pager">
          <span v-if="preview.total"
            >第 {{ preview.start }}–{{ preview.end }} 行 / 共 {{ preview.total }} 行{{
              preview.clipped ? ' · 长行已截取' : ''
            }}</span
          >
          <span v-else>空文件</span>
          <button
            class="icon-btn"
            aria-label="上一段"
            :disabled="preview.start <= 1"
            @click="turnPage(false)"
          >
            <ChevronLeft />
          </button>
          <button
            class="icon-btn"
            aria-label="下一段"
            :disabled="preview.end >= preview.total"
            @click="turnPage(true)"
          >
            <ChevronRight />
          </button>
        </div>
      </div>
      <div v-else class="loading"><span class="spinner" />正在读取…</div>
    </section>
  </div>
  <p class="project-hint">
    已过滤隐藏目录、常见密钥文件和依赖目录，单个文件上限 512 KB。{{
      files?.limited ? '项目较大，当前仅列出部分文件。' : ''
    }}真实分析前仍需核对发送范围。
  </p>
</template>
