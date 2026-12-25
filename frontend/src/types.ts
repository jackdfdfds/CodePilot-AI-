export type Status = 'running' | 'waiting' | 'completed' | 'cancelled' | 'failed' | 'incomplete'
export type Tool = 'list_files' | 'read_file' | 'search_code'
export type ActionStatus =
  'queued' | 'waiting' | 'approved' | 'done' | 'failed' | 'rejected' | 'cancelled' | 'skipped'

export type Strategy = 'compact' | 'truncate' | 'full'
export interface Policy {
  strategy: Strategy
  window: number
  threshold: number
  keep_ratio: number
}
export interface ContextStats {
  before: number
  after: number
  effect: 'none' | 'compact' | 'truncate' | 'skipped'
  removed_turns: number
  detail: string
}
export interface Workspace {
  id: string
  name: string
  path: string
  kind: 'local' | 'github'
}
export interface Catalog {
  files: { path: string; size: number }[]
  limited: boolean
}
export interface SearchResult {
  matches: { path: string; lines: number[] }[]
  limited: boolean
  skipped: number
  scanned: number
}
export interface Preview {
  text: string
  start: number
  end: number
  clipped: boolean
  total: number
}
export interface Action {
  scoped: boolean
  query: string | null
  start_line: number | null
  end_line: number | null
  id: string
  tool: Tool
  label: string
  command: string
  file: string | null
  status: ActionStatus
  result: string | null
  returncode: number | null
  feedback: string | null
  warning: string | null
}
export interface Round {
  kind: 'analysis' | 'summary'
  context: ContextStats | null
  summary: string | null
  number: number
  title: string
  note: string
  warning: string | null
  usage: { prompt: number; completion: number } | null
  actions: Action[]
}
export interface RunHead {
  workspace_id: string
  id: string
  parent_id: string | null
  title: string
  status: Status
  created_at: string | null
  revision: number
}
export interface Run extends RunHead {
  allow_selected: boolean
  context: Policy | null
  selected_files: string[]
  max_calls: number
  goal: string
  project: string
  model: string
  rounds: Round[]
  answer: string | null
  error: string | null
  exit_status: string | null
}
export interface Setup {
  version: string
  output_limit: number
  deepseek_enabled: boolean
  model: string
  max_calls: number
  request_limit: number
  workspaces: Workspace[]
  runs: RunHead[]
  cursor: number
}
export interface NewTask {
  workspace_id: string
  selected_files: string[]
  context: Policy
  max_calls: number
  parent_id: string | null
  allow_selected: boolean
  goal: string
  consent: boolean
  request_id: string
}
