import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import type { HistorySnapshot, Decision, NewTask, Run, RunHead, Setup, Workspace } from './types'
import { isActive, missingText } from './present'

export async function request<T>(path: string, body?: unknown, method = 'POST'): Promise<T> {
  const response = await fetch('/api/' + path, {
    cache: 'no-store',
    ...(body === undefined
      ? {}
      : { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
  })
  if (!response.ok) {
    const data = await response.json().catch(() => ({}))
    throw new Error(typeof data.detail === 'string' ? data.detail : '请求未完成，请刷新后重试。')
  }
  return response.json()
}

export function useWorkbench() {
  const setup = shallowRef<Setup>()
  const heads = shallowRef<RunHead[]>([])
  const spaces = shallowRef<Workspace[]>([])
  const active = computed(() => heads.value.find(isActive))
  const current = shallowRef<Run>()
  const previous = shallowRef<Run[]>([])
  const spaceId = ref('')
  const workspace = computed(() => spaces.value.find((w) => w.id === spaceId.value))
  const online = ref(false)
  const error = ref('')
  const busy = ref(false)
  const loading = ref(false)
  const openId = ref('')
  const selectedFiles = ref<string[]>([])
  const selectionKey = () => 'cp.files.' + spaceId.value + '.' + openId.value
  const index = computed(() => new Map(heads.value.map((h) => [h.id, h])))
  const conversations = computed(() => {
    const parents = new Set(heads.value.map((h) => h.parent_id))
    return heads.value.filter((h) => !parents.has(h.id))
  })
  function threadTitle(leaf: RunHead) {
    let head = leaf
    for (let i = 0; head.parent_id && i < 100; i++) {
      const parent = index.value.get(head.parent_id)
      if (!parent) break
      head = parent
    }
    return head.title
  }
  const notices = ref<{ token: string; title: string }[]>([])
  const noticeTimers = new Map<string, number>()
  const deleted = new Set<string>()
  let historyVersion = 0
  function applyHistory(snapshot: HistorySnapshot, reconnect = false) {
    if (!reconnect && snapshot.history_version <= historyVersion) return
    historyVersion = snapshot.history_version
    const remaining = new Set(snapshot.runs.map((r) => r.id))
    for (const h of heads.value) {
      if (!remaining.has(h.id)) {
        deleted.add(h.id)
        sessionStorage.removeItem('cp.files.' + h.workspace_id + '.' + h.id)
      }
    }
    for (const id of remaining) deleted.delete(id)
    heads.value = snapshot.runs.map((h) => {
      const current = index.value.get(h.id)
      return current && current.revision > h.revision ? current : h
    })
    if (openId.value && !remaining.has(openId.value)) browse(workspace.value || spaces.value[0])
  }
  function dismiss(token: string) {
    notices.value = notices.value.filter((n) => n.token !== token)
    window.clearTimeout(noticeTimers.get(token))
    noticeTimers.delete(token)
  }
  // Removing a row moves the next trash button under the pointer, even during a double click.
  let lastRemoval = -Infinity
  async function removeConversation(leaf: RunHead) {
    if (!online.value || busy.value || isActive(leaf) || performance.now() - lastRemoval < 350) return
    lastRemoval = performance.now()
    const title = threadTitle(leaf)
    busy.value = true
    error.value = ''
    try {
      const data = await request<HistorySnapshot & { token: string; undo_seconds: number }>(
        'conversations/' + encodeURIComponent(leaf.id),
        {},
        'DELETE',
      )
      applyHistory(data)
      const token = data.token
      notices.value.unshift({ token, title })
      noticeTimers.set(
        token,
        window.setTimeout(() => dismiss(token), (data.undo_seconds - 1) * 1000),
      )
    } catch (e) {
      error.value = missingText(e)
    } finally {
      busy.value = false
    }
  }
  async function undoRemoval(token: string) {
    if (!online.value || busy.value) return
    busy.value = true
    error.value = ''
    try {
      applyHistory(await request<HistorySnapshot>('conversations/restore', { token }))
      dismiss(token)
    } catch (e) {
      error.value = missingText(e)
    } finally {
      busy.value = false
    }
  }
  let cursor = 0
  let socket: WebSocket | undefined
  let retryTimer: number | undefined
  let disposed = false
  let reconnectDelay = 600
  let ticket = 0
  let initialized = false
  function selectFiles(files: string[]) {
    selectedFiles.value = files
    sessionStorage.setItem(selectionKey(), JSON.stringify(files))
  }
  function restore(initial: string[] = []) {
    try {
      const raw = JSON.parse(sessionStorage.getItem(selectionKey()) || 'null')
      selectedFiles.value =
        Array.isArray(raw) && raw.every((f) => typeof f === 'string') ? raw : initial.slice()
    } catch {
      selectedFiles.value = initial.slice()
    }
  }
  function setLocation(id: string, run = '') {
    spaceId.value = id
    openId.value = run
    if (id) localStorage.setItem('codepilot.workspace', id)
    const target = new URL(window.location.href)
    target.searchParams.delete('run')
    target.searchParams.delete('workspace')
    if (run) target.searchParams.set('run', run)
    else if (id) target.searchParams.set('workspace', id)
    history.replaceState(null, '', target)
  }
  function browse(space?: Workspace) {
    if (space && !spaces.value.some((w) => w.id === space.id)) spaces.value = [space, ...spaces.value]
    ticket++
    loading.value = false
    error.value = ''
    current.value = undefined
    previous.value = []
    setLocation(space?.id || '')
    restore()
  }
  function accept(run: Run) {
    if (deleted.has(run.id)) return
    const i = heads.value.findIndex((h) => h.id === run.id)
    if (i >= 0 && heads.value[i].revision > run.revision) return
    const { id, title, workspace_id, parent_id, status, created_at, revision, provider, model } = run
    const head = { id, title, workspace_id, parent_id, status, created_at, revision, provider, model }
    heads.value = i < 0 ? [head, ...heads.value] : heads.value.map((h) => (h.id === id ? head : h))
    if (id === openId.value) current.value = run
  }
  const load = (id: string) => request<Run>('runs/' + encodeURIComponent(id))
  async function choose(id: string, snapshot?: Run) {
    const n = ++ticket
    const head = snapshot || index.value.get(id)
    if (!head) return
    setLocation(spaces.value.find((w) => w.id === head.workspace_id)?.id || '', id)
    error.value = ''
    loading.value = true
    current.value = undefined
    previous.value = []
    try {
      let run = snapshot || (await load(id))
      if (n !== ticket) return
      if ((index.value.get(id)?.revision ?? 0) > run.revision && !current.value) {
        run = await load(id)
        if (n !== ticket) return
      }
      accept(run)
      restore(run.selected_files)
      const list: Run[] = []
      let parent = run.parent_id
      while (parent && list.length < 20) {
        const prior = await load(parent)
        if (n !== ticket) return
        if (prior.workspace_id !== run.workspace_id) break
        list.unshift(prior)
        parent = prior.parent_id
      }
      previous.value = list
    } catch (e) {
      if (n === ticket) error.value = missingText(e)
    } finally {
      if (n === ticket) loading.value = false
    }
  }
  function reconnect() {
    online.value = false
    if (disposed) return
    window.clearTimeout(retryTimer)
    retryTimer = window.setTimeout(connect, reconnectDelay)
    reconnectDelay = Math.min(5500, reconnectDelay * 1.7)
  }
  async function connect() {
    if (disposed) return
    try {
      const data = await request<Setup>('bootstrap')
      if (disposed) return
      setup.value = data
      spaces.value = data.workspaces
      applyHistory(data, true)
      cursor = data.cursor
      const params = new URL(window.location.href).searchParams
      const target = openId.value || params.get('run')
      const saved = spaces.value.find(
        (w) => w.id === (params.get('workspace') || localStorage.getItem('codepilot.workspace')),
      )
      if (!initialized) {
        initialized = true
        if (target && index.value.has(target)) await choose(target)
        else if (active.value && !params.has('workspace')) await choose(active.value.id)
        else browse(saved || spaces.value[0])
      } else if (target && index.value.has(target)) {
        if (current.value?.id === target) accept(await load(target))
        else await choose(target)
      } else if (!workspace.value && spaces.value.length) browse(saved || spaces.value[0])
      if (disposed) return
      const ws = new WebSocket(
        'ws://' + window.location.host + '/api/updates?after=' + cursor + '&history=' + historyVersion,
      )
      socket = ws
      ws.onopen = () => {
        online.value = true
        reconnectDelay = 600
        if (error.value.includes('本地服务')) error.value = ''
      }
      ws.onerror = () => ws.close()
      ws.onclose = reconnect
      ws.onmessage = async (event) => {
        if (socket !== ws) return
        const packet:
          | ({ type: 'history' } & HistorySnapshot)
          | { type: 'events'; cursor: number; events: { run_id: string }[] } = JSON.parse(event.data)
        if (packet.type === 'history') return applyHistory(packet)
        if (packet.cursor <= cursor) return
        cursor = packet.cursor
        try {
          await Promise.all(
            [...new Set(packet.events.map((e) => e.run_id))].map((id) => load(id).then(accept)),
          )
          if (
            heads.value.some(
              (h) => h.workspace_id.length === 32 && !spaces.value.some((w) => w.id === h.workspace_id),
            )
          ) {
            spaces.value = await request<Workspace[]>('workspaces')
          }
        } catch {
          ws.close()
        }
      }
    } catch (e) {
      error.value = missingText(e)
      reconnect()
    }
  }
  async function send(path: string, body: unknown, creating = false) {
    if (busy.value) return false
    busy.value = true
    error.value = ''
    const origin = ticket
    const previousSelection = creating && !openId.value ? selectionKey() : ''
    try {
      const run = await request<Run>(path, body)
      // A late POST must not navigate away from a project the user just opened.
      if (creating && origin === ticket && !deleted.has(run.id)) {
        if (previousSelection) sessionStorage.removeItem(previousSelection)
        await choose(run.id, run)
      } else accept(run)
      return true
    } catch (e) {
      error.value = missingText(e)
      if (current.value)
        await load(current.value.id)
          .then(accept)
          .catch(() => {})
      return false
    } finally {
      busy.value = false
    }
  }
  onMounted(connect)
  onBeforeUnmount(() => {
    disposed = true
    noticeTimers.forEach((timer) => window.clearTimeout(timer))
    window.clearTimeout(retryTimer)
    socket?.close()
  })
  return {
    setup,
    heads,
    spaces,
    active,
    current,
    previous,
    workspace,
    online,
    error,
    busy,
    loading,
    openId,
    selectedFiles,
    conversations,
    threadTitle,
    notices,
    removeConversation,
    undoRemoval,
    dismiss,
    selectFiles,
    browse,
    choose,
    create: (data: NewTask) => send('runs', data, true),
    decide: (id: string, action: string, decision: Decision) =>
      send('runs/' + id + '/actions/' + action, decision),
    cancel: (id: string) => send('runs/' + id + '/cancel', {}),
  }
}
