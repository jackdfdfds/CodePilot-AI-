import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import type { NewTask, Run, RunHead, Setup } from './types'
import { isActive } from './present'

async function request<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch('/api/' + path, {
    cache: 'no-store',
    ...(body === undefined
      ? {}
      : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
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
  const active = computed(() => heads.value.find(isActive))
  const current = shallowRef<Run>()
  const online = ref(false)
  const error = ref('')
  const busy = ref(false)
  const openId = ref('')
  let cursor = 0
  let socket: WebSocket | undefined
  let retryTimer: number | undefined
  let disposed = false
  let reconnectDelay = 600

  function report(reason: unknown) {
    error.value =
      reason instanceof TypeError
        ? '本地服务暂时无法访问，正在重新连接。'
        : reason instanceof Error
          ? reason.message
          : '网络连接异常。'
  }

  function accept(snapshot: Run) {
    const idx = heads.value.findIndex((h) => h.id === snapshot.id)
    if (idx >= 0 && heads.value[idx].revision > snapshot.revision) return
    const head: RunHead = {
      id: snapshot.id,
      title: snapshot.title,
      mode: snapshot.mode,
      created_at: snapshot.created_at,
      status: snapshot.status,
      revision: snapshot.revision,
    }
    heads.value = idx < 0 ? [head, ...heads.value] : heads.value.map((h) => (h.id === head.id ? head : h))
    if (snapshot.id === openId.value) current.value = snapshot
  }

  function load(id: string) {
    return request<Run>('runs/' + encodeURIComponent(id)).then(accept)
  }

  async function choose(id: string, snapshot?: Run) {
    openId.value = id
    error.value = ''
    if (current.value?.id !== id) current.value = undefined
    const location = new URL(window.location.href)
    location.searchParams.set('run', id)
    history.replaceState(null, '', location)
    try {
      if (snapshot) accept(snapshot)
      if (!current.value) await load(id)
    } catch (reason) {
      report(reason)
    }
  }

  function reconnect() {
    online.value = false
    if (disposed) return
    window.clearTimeout(retryTimer)
    retryTimer = window.setTimeout(connect, reconnectDelay)
    reconnectDelay = Math.min(5000, reconnectDelay * 1.7)
  }

  async function connect() {
    if (disposed) return
    try {
      const data = await request<Setup>('bootstrap')
      if (disposed) return
      setup.value = data
      cursor = data.cursor
      heads.value = data.runs
      const target = openId.value || new URL(window.location.href).searchParams.get('run')
      if (target && data.runs.some((h) => h.id === target)) {
        openId.value = target
        await load(target)
      } else {
        await choose(active.value?.id || 'sample-repair')
      }
      if (disposed) return
      const ws = new WebSocket('ws://' + window.location.host + '/api/updates?after=' + cursor)
      socket = ws
      ws.onopen = () => {
        online.value = true
        reconnectDelay = 600
        error.value = ''
      }
      ws.onerror = () => ws.close()
      ws.onclose = reconnect
      ws.onmessage = async (event) => {
        const packet: { cursor: number; events: { run_id: string }[] } = JSON.parse(event.data)
        if (packet.cursor <= cursor || socket !== ws) return
        cursor = packet.cursor
        try {
          await Promise.all(Array.from(new Set(packet.events.map((e) => e.run_id)), load))
        } catch {
          ws.close()
        }
      }
    } catch (err) {
      report(err)
      reconnect()
    }
  }

  async function send(path: string, body: unknown, creating = false) {
    if (busy.value) return false
    busy.value = true
    error.value = ''
    try {
      const task = await request<Run>(path, body)
      if (creating) await choose(task.id, task)
      else accept(task)
      return true
    } catch (err) {
      report(err)
      if (current.value) await load(current.value.id).catch(report)
      return false
    } finally {
      busy.value = false
    }
  }

  onMounted(connect)
  onBeforeUnmount(() => {
    disposed = true
    window.clearTimeout(retryTimer)
    socket?.close()
  })

  return {
    setup,
    current,
    heads,
    active,
    online,
    error,
    busy,
    choose,
    create: (data: NewTask) => send('runs', data, true),
    decide: (task: string, action: string, allow: boolean, feedback: string) =>
      send('runs/' + task + '/actions/' + action, { allow, feedback }),
    cancel: (id: string) => send('runs/' + id + '/cancel', {}),
  }
}
