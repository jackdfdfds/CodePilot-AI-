export type Mode = 'recording' | 'replay' | 'demo' | 'deepseek'
export type Status =
  'running' | 'waiting' | 'completed' | 'cancelled' | 'failed' | 'incomplete' | 'submitted'
export type Tool = 'list_files' | 'read_file' | 'test' | 'edit' | 'submit' | 'inspect'
export type ActionStatus =
  'queued' | 'waiting' | 'approved' | 'done' | 'failed' | 'rejected' | 'cancelled' | 'skipped'
export type Tone = 'ok' | 'error' | 'wait' | 'off' | 'active'

export interface Action {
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
  number: number
  title: string
  note: string
  warning: string | null
  usage: { prompt: number; completion: number } | null
  actions: Action[]
}
export interface RunHead {
  id: string
  mode: Mode
  title: string
  status: Status
  created_at: string | null
  revision: number
}
export interface Run extends RunHead {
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
  project: string
  files: string[]
  deepseek_enabled: boolean
  model: string
  max_calls: number
  runs: RunHead[]
  cursor: number
}
export interface NewTask {
  mode: 'demo' | 'deepseek'
  goal: string
  consent: boolean
  request_id: string
}
