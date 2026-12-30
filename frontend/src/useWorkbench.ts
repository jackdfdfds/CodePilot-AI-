import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import type {
  HistorySnapshot,
  Decision,
  NewTask,
  ProgressChoice,
  Run,
  RunHead,
  Setup,
  Workspace,
} from './types'
import { isActive, missingText } from './present'

const maxParents = 20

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
  const live = shallowRef<{ id: string; revision: number; text: string }>()
  // Deltas can arrive before the POST or the request's REST snapshot. Bind them
  // to both IDs so a previous step can never overwrite a newer turn or a stop.
  const streamingText = computed(() => {
    const run = current.value
    const draft = live.value
    return run?.status === 'running' && draft?.id === run.id && draft.revision === run.revision
      ? draft.text.trimStart()
      : ''
  })
  const spaceId = ref('')
  const workspace = computed(() => spaces.value.find((w) => w.id === spaceId.value))
  const online = ref(false)
  const error = ref('')
  const busy = ref(false)
  // WebSocket snapshots can beat the create response. Match by run ID, never by title.
  const pendingCreation = shallowRef<Map<string, Run>>()
  const loading = ref(false)
  const openId = ref('')
  const selectedFiles = ref<string[]>([])
  const selectionKey = () => 'cp.files.' + spaceId.value + '.' + openId.value
  const index = computed(() => new Map(heads.value.map((h) => [h.id, h])))
  const stale = (run: Run) => (index.value.get(run.id)?.revision ?? 0) > run.revision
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
  // One undo action per tab, without extending the lifetime of older deletions.
  const removals = shallowRef<{ token: string; until: number }[]>([])
  let expiryTimer: number | undefined
  const deleted = new Set<string>()
  let historyVersion = 0
  function applyHistory(snapshot: HistorySnapshot, reconnect = false) {
    if (!reconnect && snapshot.history_version <= historyVersion) return
    historyVersion = snapshot.history_version
    const remaining = new Set(snapshot.runs.map((r) => r.id))
    if (live.value && !remaining.has(live.value.id)) live.value = undefined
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
  function expireRemovals() {
    window.clearTimeout(expiryTimer)
    const now = Date.now()
    removals.value = removals.value.filter((entry) => entry.until > now)
    const first = removals.value[0]
    if (first) expiryTimer = window.setTimeout(expireRemovals, first.until - now)
  }
  function dismiss() {
    window.clearTimeout(expiryTimer)
    removals.value = []
  }
  // Removing a row moves the next trash button under the pointer, even during a double click.
  let lastRemoval = -Infinity
  async function removeConversation(leaf: RunHead) {
    if (!online.value || busy.value || isActive(leaf) || performance.now() - lastRemoval < 350) return
    lastRemoval = performance.now()
    const started = Date.now()
    busy.value = true
    error.value = ''
    try {
      const data = await request<HistorySnapshot & { token: string; undo_seconds: number }>(
        'conversations/' + encodeURIComponent(leaf.id),
        {},
        'DELETE',
      )
      applyHistory(data)
      const until = started + (data.undo_seconds - 1) * 1000
      removals.value = [...removals.value, { token: data.token, until }]
      expireRemovals()
    } catch (e) {
      error.value = missingText(e)
    } finally {
      busy.value = false
    }
  }
  async function undoRemoval() {
    if (!online.value || busy.value) return
    expireRemovals()
    const [token, ...also] = removals.value.map((entry) => entry.token)
    if (!token) return
    busy.value = true
    error.value = ''
    try {
      applyHistory(await request<HistorySnapshot>('conversations/restore', { token, also }))
      dismiss()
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
    const {
      id,
      title,
      workspace_id,
      parent_id,
      status,
      created_at,
      revision,
      provider,
      model,
      intent,
      patch,
    } = run
    if (live.value?.id === id && revision > live.value.revision) live.value = undefined
    const head = {
      id,
      title,
      workspace_id,
      parent_id,
      status,
      created_at,
      revision,
      provider,
      model,
      intent,
      patch,
    }
    heads.value = i < 0 ? [head, ...heads.value] : heads.value.map((h) => (h.id === id ? head : h))
    if (id === openId.value) current.value = run
    else if (previous.value.some((prior) => prior.id === id))
      previous.value = previous.value.map((prior) => (prior.id === id ? run : prior))
    else pendingCreation.value?.set(id, run)
  }
  const load = (id: string) => request<Run>('runs/' + encodeURIComponent(id))
  function append(created: Run) {
    const early = pendingCreation.value?.get(created.id)
    const run = early && early.revision > created.revision ? early : created
    // A cancelled turn may be skipped. Keep only the visible chain up to the
    // actual parent, or no history at all for an explicitly independent question.
    const visible = current.value ? [...previous.value, current.value] : []
    const end = visible.findIndex((r) => r.id === run.parent_id) + 1
    const parents = visible.slice(Math.max(0, end - maxParents), end)
    if (
      (run.parent_id && !end) ||
      parents.some((r) => r.workspace_id !== run.workspace_id || stale(r)) ||
      stale(run)
    ) {
      // A reconnect can leave only a newer history header or an incomplete chain.
      accept(run)
      return choose(run.id)
    }
    ++ticket
    setLocation(run.workspace_id, run.id)
    previous.value = parents
    accept(run)
    restore(run.selected_files)
  }
  async function choose(id: string) {
    const n = ++ticket
    const head = index.value.get(id)
    if (!head) return
    setLocation(spaces.value.find((w) => w.id === head.workspace_id)?.id || '', id)
    error.value = ''
    loading.value = true
    current.value = undefined
    previous.value = []
    try {
      let run = await load(id)
      if (n !== ticket) return
      if (stale(run) && !current.value) {
        run = await load(id)
        if (n !== ticket) return
      }
      accept(run)
      restore(run.selected_files)
      const list: Run[] = []
      let parent = run.parent_id
      while (parent && list.length < maxParents) {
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
        if (current.value?.id === target) {
          accept(await load(target))
          for (const prior of previous.value) {
            if (stale(prior)) accept(await load(prior.id))
          }
        } else await choose(target)
      } else if (!workspace.value && spaces.value.length) browse(saved || spaces.value[0])
      if (disposed) return
      const ws = new WebSocket(
        `ws://${window.location.host}/api/updates?after=${cursor}&history=${historyVersion}&stream=1`,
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
          | { type: 'answer'; run_id: string; revision: number; reset: boolean; delta: string }
          | { type: 'events'; cursor: number; events: { run_id: string }[] } = JSON.parse(event.data)
        if (packet.type === 'history') return applyHistory(packet)
        if (packet.type === 'answer') {
          const { run_id: id, revision, reset, delta } = packet
          if (deleted.has(id) || (index.value.get(id)?.revision ?? 0) > revision) return
          const prior = live.value
          if (!reset && (prior?.id !== id || prior.revision !== revision)) return
          const text = reset ? delta : (prior?.text || '') + delta
          live.value = { id, revision, text }
          return
        }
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
    if (creating) pendingCreation.value = new Map()
    error.value = ''
    const origin = ticket
    const previousSelection = creating && !openId.value ? selectionKey() : ''
    try {
      const run = await request<Run>(path, body)
      // A late POST must not navigate away from a project the user just opened.
      if (creating && origin === ticket && !deleted.has(run.id)) {
        if (previousSelection) sessionStorage.removeItem(previousSelection)
        await append(run)
      } else accept(run)
      return run.id
    } catch (e) {
      error.value = missingText(e)
      if (current.value)
        await load(current.value.id)
          .then(accept)
          .catch(() => {})
      return false
    } finally {
      pendingCreation.value = undefined
      busy.value = false
    }
  }
  onMounted(connect)
  onBeforeUnmount(() => {
    disposed = true
    window.clearTimeout(expiryTimer)
    window.clearTimeout(retryTimer)
    socket?.close()
  })
  return {
    setup,
    heads,
    spaces,
    active,
    current,
    streamingText,
    previous,
    workspace,
    online,
    error,
    busy,
    submitting: computed(() => !!pendingCreation.value),
    loading,
    openId,
    selectedFiles,
    conversations,
    threadTitle,
    removalCount: computed(() => removals.value.length),
    removeConversation,
    undoRemoval,
    dismiss,
    selectFiles,
    browse,
    choose,
    accept,
    create: (data: NewTask) => send('runs', data, true),
    decide: (id: string, action: string, decision: Decision) =>
      send('runs/' + id + '/actions/' + action, decision),
    decideProgress: (id: string, round_number: number, choice: ProgressChoice) =>
      send('runs/' + id + '/progress', { round_number, choice }),
    cancel: (id: string) => send('runs/' + id + '/cancel', {}),
  }
}
