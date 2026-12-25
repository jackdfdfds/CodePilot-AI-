import type { Action, Mode, Round, Run, RunHead, Status, Tone, Strategy } from './types'
export const strategies: Record<Strategy, string> = {
  compact: '智能压缩',
  truncate: '历史截断',
  full: '全量保留',
}
export const effectText = { compact: '已压缩', truncate: '已截断', skipped: '已跳过', none: '完整保留' }

export const modes: Record<Mode, string> = {
  recording: 'DeepSeek 记录',
  replay: '离线回放',
  demo: '审批练习',
  deepseek: 'DeepSeek',
}
export const statusText: Record<Status, string> = {
  running: '运行中',
  waiting: '待审批',
  completed: '已完成',
  submitted: '已提交',
  cancelled: '已取消',
  failed: '未完成',
  incomplete: '未记录结束',
}
export const isReplay = (run: RunHead) => ['recording', 'replay'].includes(run.mode)
export const isActive = (run: RunHead) => ['running', 'waiting'].includes(run.status)
export const fmt = (number: number) => number.toLocaleString('en-US')
export const two = (n: number) => String(n).padStart(2, '0')
export const date = (value: string) =>
  new Date(value).toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  })

export function usage(run: Run) {
  const known = run.rounds.filter((s) => s.usage)
  const prompt = known.reduce((n, s) => n + s.usage!.prompt, 0)
  const completion = known.reduce((n, s) => n + s.usage!.completion, 0)
  const complete = known.length === run.rounds.length && known.length > 0
  return {
    label: complete ? fmt(prompt + completion) : known.length ? '≥ ' + fmt(prompt + completion) : '未知',
    description: known.length
      ? '输入 ' + fmt(prompt) + ' · 输出 ' + fmt(completion) + (complete ? '' : ' · 部分轮次缺失用量')
      : '记录中没有 Token 用量',
  }
}

export function tests(op?: Action) {
  if (op?.tool !== 'test' || !op.result) return []
  return Array.from(op.result.matchAll(/^(test_\w+).*? \.\.\. (ok|FAIL|ERROR)\s*$/gm), (m) => ({
    name: m[1],
    passed: m[2] === 'ok',
  }))
}

export function summarize(step: Round, run: Run): { tone: Tone; text: string } {
  const a = step.actions
  const isLast = run.rounds.length === step.number
  if (isLast && run.status === 'failed') return { tone: 'error', text: '任务中断' }
  if (isLast && run.status === 'cancelled') return { tone: 'off', text: '已停止' }
  if (step.kind === 'summary')
    return step.summary ? { tone: 'ok', text: '摘要已生成' } : { tone: 'active', text: '压缩中' }
  if (step.warning) return { tone: 'wait', text: '格式错误' }
  if (a.some((x) => x.status === 'waiting')) return { tone: 'wait', text: '待审批' }
  if (a.some((x) => x.status === 'queued' || x.status === 'approved'))
    return { tone: 'active', text: '处理中' }
  if (!a.length) return run.answer ? { tone: 'ok', text: '已完成' } : { tone: 'active', text: '请求中' }
  if (a.some((x) => x.status === 'rejected')) return { tone: 'off', text: '含已拒绝动作' }
  const cases = tests(a[0])
  if (cases.length) {
    const failed = cases.filter((t) => !t.passed).length
    return failed
      ? { tone: 'error', text: failed + ' 项失败' }
      : { tone: 'ok', text: cases.length + ' 项通过' }
  }
  if (a.some((x) => x.status === 'failed')) return { tone: 'error', text: '执行失败' }
  if (a.some((x) => x.warning)) {
    if (!isReplay(run)) return { tone: 'wait', text: '请核对读取范围' }
    return { tone: 'wait', text: a[0].result ? '编码异常' : '输出为空' }
  }
  if (a[0].tool === 'submit') return { tone: 'ok', text: '已提交' }
  if (a[0].tool === 'edit') return { tone: 'ok', text: '已修改' }
  return { tone: 'ok', text: a.length > 1 ? a.length + ' 个动作' : '执行成功' }
}
