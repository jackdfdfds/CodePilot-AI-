export type Status = 'running' | 'waiting' | 'completed' | 'cancelled' | 'failed' | 'incomplete'
export type Tool = 'list_files' | 'read_file' | 'search_code' | 'propose_patch'
export type ProgressChoice = 'answer' | 'continue'
export interface ToolReport {
  operation: Tool | 'view_diff' | 'run_tests'
  target: string
  version: string
  outcome: 'data' | 'empty' | 'error' | 'denied' | 'changed'
  summary: string
  fingerprint: string
}
export interface ProgressNotice {
  kind: 'warning' | 'pause' | 'recovered'
  count: number
  message: string
  choice: ProgressChoice | null
}
export type Intent = 'ask' | 'edit' | 'auto'
export type PatchAction = 'apply' | 'discard' | 'revert'
export interface PatchInfo {
  status: 'pending' | 'applied' | 'discarded' | 'reverted'
  files: number
  additions: number
  deletions: number
  updated_at: string
}
export interface PatchFile {
  path: string
  kind: 'added' | 'deleted' | 'modified'
  additions: number
  deletions: number
  before: string | null
  after: string | null
  risks: string[]
  conflict: { reason: string; current?: string | null } | null
}
export interface TestCounts {
  total: number
  passed: number
  failed: number
  skipped: number
  acceptance: number
  acceptance_passed: number
}
export interface Verification {
  status: 'running' | 'passed' | 'failed' | 'unverified'
  message: string
  started_at: string
  elapsed_ms: number
  image: string
  snapshot: string
  frozen_changes: number
  before: TestCounts | null
  after: TestCounts | null
  fixed: number
  regressions: number
  failures: string[]
}
export interface PatchDetail {
  can_verify?: boolean
  verification_stale?: boolean
  report?: ToolReport
  run_id: string
  revision: number
  patch: PatchInfo
  files: PatchFile[]
}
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
export type SearchMode = 'exact' | 'smart'
export interface LocatedChunk {
  path: string
  symbol: string
  start: number
  end: number
  version: string
}
type Match = { path: string; lines: number[]; version?: string } | LocatedChunk
export interface SearchResult {
  matches: Match[]
  engine?: 'exact' | 'bm25' | 'hybrid'
  warning?: string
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
export interface FileTarget {
  path: string
  version?: string
  preferSnapshot?: boolean
  line?: number
  endLine?: number
  op?: Action
  anchor?: string
  scroll?: number
}
export interface ReaderPosition {
  line?: number
  endLine?: number
  // Only used for free scrolling. It must never become a new highlight.
  scrollLine?: number
}
export interface Action {
  mode?: SearchMode
  report?: ToolReport | null
  scoped: boolean
  path: string | null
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
  progress?: ProgressNotice | null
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
export interface ModelChoice {
  provider: string
  model: string
}
export interface Model {
  id: string
  name: string
}
export interface Provider {
  id: string
  name: string
  host: string
  env: string
  configured: boolean
  has_environment: boolean
  source: 'none' | 'environment' | 'session' | 'windows' | 'unreadable' | 'conflict'
  output_limit: number
  models: Model[]
}
export interface ModelCatalog {
  providers: Provider[]
  can_remember: boolean
  offline: boolean
}
export interface RunHead extends ModelChoice {
  intent: Intent
  patch: PatchInfo | null
  workspace_id: string
  id: string
  parent_id: string | null
  title: string
  status: Status
  created_at: string | null
  revision: number
}
export interface Run extends RunHead {
  verification?: Verification | null
  read_grant_id: string | null
  allow_selected: boolean
  allow_project: boolean
  context: Policy | null
  selected_files: string[]
  max_calls: number
  goal: string
  project: string
  share_history: boolean
  rounds: Round[]
  answer: string | null
  unverified_citations: number | null
  error: string | null
  exit_status: string | null
}
export interface HistorySnapshot {
  runs: RunHead[]
  history_version: number
}
export interface Setup extends ModelCatalog, HistorySnapshot {
  version: string
  smart_search?: boolean
  unified_tasks?: boolean
  max_calls: number
  request_limit: number
  workspaces: Workspace[]
  cursor: number
}
export interface Decision {
  allow: boolean
  allow_for_run?: boolean
  feedback?: string
}
export type HistoryChoice = 'same-provider' | 'share' | 'new'
export interface NewTask extends ModelChoice {
  intent: Intent
  share_history: boolean
  workspace_id: string
  selected_files: string[]
  context: Policy
  max_calls: number
  parent_id: string | null
  allow_selected: boolean
  allow_project: boolean
  goal: string
  consent: boolean
  request_id: string
}
