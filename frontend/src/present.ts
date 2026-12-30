import type { Run, RunHead, Status, Strategy, Policy, Action, ModelChoice, Provider } from './types'

export const strategies: Record<Strategy, string> = {
  compact: '智能压缩',
  truncate: '历史截断',
  full: '全量保留',
}
export const effectText = {
  compact: '压缩历史',
  truncate: '截断历史',
  skipped: '保留最近一轮',
  none: '保留原文',
}
export const defaultPolicy: Policy = { strategy: 'compact', window: 65536, threshold: 90, keep_ratio: 50 }
export const statusText: Record<Status, string> = {
  running: '分析中',
  waiting: '等待确认',
  completed: '已完成',
  incomplete: '回答未完',
  failed: '未完成',
  cancelled: '已停止',
}
export const isActive = (run: RunHead) => ['running', 'waiting'].includes(run.status)
export const patchStatus = {
  pending: '待审查',
  applied: '已应用',
  discarded: '已丢弃',
  reverted: '已撤销',
}
export const fmt = (number: number) => number.toLocaleString('en-US')
// Workspace documents include final line endings. Saved excerpts are already joined by the backend.
export function sourceLines(text: string, excerpt = false) {
  if (excerpt) return text ? text.split('\n') : []
  const lines = text.split(/\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]/)
  if (lines.at(-1) === '') lines.pop()
  return lines
}
export const shortName = (file: string) =>
  file.endsWith('/') ? file.slice(0, -1).split('/').at(-1) + '/' : file.split(/[/\\]/).at(-1) || file
export function selectionLabel(path: string, paths: string[]) {
  const name = shortName(path)
  return paths.some((other) => other !== path && shortName(other) === name) ? path : name
}
export const sizeText = (bytes: number) =>
  bytes < 1024 ? bytes + ' B' : (bytes / 1024).toFixed(bytes < 10240 ? 1 : 0) + ' KB'
export const date = (value: string | null) =>
  value
    ? new Date(value).toLocaleString('zh-CN', {
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        hour12: false,
      })
    : ''
export const actionName = (op: Action) =>
  op.tool === 'propose_patch'
    ? op.status === 'failed' && op.path
      ? op.label + ' · ' + op.path
      : op.label
    : op.tool === 'list_files'
      ? op.path
        ? '查看目录 ' + op.path
        : '查看项目目录'
      : op.tool === 'search_code'
        ? (op.path ? '在 ' + op.path + ' 中' : '') +
          (op.query ? (op.mode === 'smart' ? '智能检索“' : '搜索“') + op.query + '”' : '搜索代码')
        : '读取 ' + (op.file || '文件')
export const readingRange = (op: Action) => {
  if (!op.start_line) return ''
  const end =
    op.status === 'done' && op.result ? op.start_line + op.result.split('\n').length - 1 : op.end_line
  return '第 ' + op.start_line + (end && end !== op.start_line ? '–' + end : '') + ' 行'
}
export function usage(run: Run) {
  const known = run.rounds.filter((s) => s.usage)
  const prompt = known.reduce((n, s) => n + s.usage!.prompt, 0)
  const completion = known.reduce((n, s) => n + s.usage!.completion, 0)
  return {
    prompt,
    completion,
    label: known.length
      ? (known.length === run.rounds.length ? '' : '≥ ') + fmt(prompt + completion)
      : '未知',
  }
}
export function missingText(e: unknown) {
  return e instanceof TypeError
    ? '本地服务连接中断，请检查服务。'
    : e instanceof Error
      ? e.message
      : '操作失败，请重试。'
}
export function modelLabel(choice: ModelChoice, providers: Provider[]) {
  const provider = providers.find((p) => p.id === choice.provider)
  return provider?.models.find((m) => m.id === choice.model)?.name ?? choice.model
}
export const providerLabel = (id: string, providers: Provider[]) =>
  providers.find((p) => p.id === id)?.name ?? id
