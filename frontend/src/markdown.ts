import MarkdownIt from 'markdown-it'
import hljs from 'highlight.js/lib/core'
import python from 'highlight.js/lib/languages/python'
import javascript from 'highlight.js/lib/languages/javascript'
import typescript from 'highlight.js/lib/languages/typescript'
import json from 'highlight.js/lib/languages/json'
import java from 'highlight.js/lib/languages/java'
import xml from 'highlight.js/lib/languages/xml'
import css from 'highlight.js/lib/languages/css'
import bash from 'highlight.js/lib/languages/bash'
import yaml from 'highlight.js/lib/languages/yaml'
import sql from 'highlight.js/lib/languages/sql'
import type { Action } from './types'

for (const [key, language] of Object.entries({
  python,
  javascript,
  typescript,
  json,
  java,
  xml,
  css,
  bash,
  yaml,
  sql,
})) {
  hljs.registerLanguage(key, language)
}
const markdown = new MarkdownIt({ html: false, breaks: true, linkify: false, typographer: false })
const esc = markdown.utils.escapeHtml
const aliases = new Map(
  Object.entries({
    jsx: 'javascript',
    mjs: 'javascript',
    cjs: 'javascript',
    tsx: 'typescript',
    vue: 'xml',
    svelte: 'xml',
    py: 'python',
    pyi: 'python',
    sh: 'bash',
    zsh: 'bash',
    jsonc: 'json',
    h: 'c',
    hpp: 'cpp',
    cc: 'cpp',
    psm1: 'powershell',
    toml: 'ini',
    md: 'markdown',
  }),
)
export function highlight(source: string, language: string) {
  const lang = aliases.get(language) || language
  // Never autodetect untrusted, potentially very long lines.
  if (source.length <= 24000 && lang && hljs.getLanguage(lang)) {
    try {
      return hljs.highlight(source, { language: lang, ignoreIllegals: true }).value
    } catch {
      // A grammar failure should never prevent reading the original text.
    }
  }
  return esc(source)
}
// Model output never loads remote media or opens external URLs. Only approved reads are interactive.
markdown.renderer.rules.image = (t, i) => esc(t[i].content)
markdown.renderer.rules.link_open = () => '<span>'
markdown.renderer.rules.link_close = () => '</span>'
markdown.renderer.rules.fence = (tokens, i) => {
  const token = tokens[i]
  const lang = token.info.trim().split(/\s/)[0].slice(0, 24)
  return (
    '<section class="codeblock"><header><span>' +
    esc(lang || '代码') +
    '</span><button type="button" data-copy>复制代码</button></header><pre><code>' +
    highlight(token.content, lang.toLowerCase()) +
    '</code></pre></section>'
  )
}
markdown.renderer.rules.code_inline = (
  tokens,
  i,
  _options,
  env: { reads: Action[]; streaming: boolean },
) => {
  const label = tokens[i].content
  const match = /^(.*?)(?:(?::|#L)(\d+)(?:[-–]L?(\d+))?)?$/.exec(label)
  const path = match?.[1]?.replace(/^\.\//, '')
  const line = Number(match?.[2]) || 0
  const end = Number(match?.[3] || line)
  // A later token may supply the source excerpt that corrects this number.
  // Keep the raw streaming buffer intact for reconnects, and defer the link.
  if (env.streaming && line && line === end && path && env.reads.some((a) => a.file === path))
    return '<code>' + esc(path) + '</code>'
  const source = env.reads.find(
    (a) =>
      a.file === path &&
      (!match?.[2] ||
        ((a.start_line || 1) <= line &&
          end >= line &&
          end < (a.start_line || 1) + (a.result || '').split('\n').length)),
  )
  if (!source) return '<code>' + esc(label) + '</code>'
  const snippet = line && line === end ? source.result?.split('\n')[line - (source.start_line || 1)] : ''
  return (
    '<button type="button" class="citation" data-source="' +
    esc(source.id) +
    '" data-line="' +
    line +
    '" data-end-line="' +
    end +
    (snippet ? '" title="' + esc(snippet.trim().slice(0, 200)) : '') +
    '">' +
    esc(label) +
    '</button>'
  )
}
// Keep completed top-level blocks intact while the last paragraph, table, list
// or code fence grows. A final full parse resolves cross-block references.
export function createAnswerRenderer() {
  let previous = ''
  let sources: Action[] | undefined
  let offset = 0
  let stable: string[] = []
  return (value: string, reads: Action[], streaming: boolean) => {
    if (!streaming || sources !== reads || !value.startsWith(previous)) {
      offset = 0
      stable = []
    }
    const tail = value.slice(offset)
    const env = { reads, streaming }
    const tokens = markdown.parse(tail, env)
    const blocks = stable.slice()
    let start = 0
    let lastLine = 0
    for (const [index, token] of tokens.entries()) {
      // markdown-it sees an unfinished link as plain text. Keep its label visible
      // while the destination arrives, without modifying code or the saved source.
      if (streaming && token.type === 'inline') {
        const last = token.children?.at(-1)
        if (last?.type === 'text') {
          last.content = last.content.replace(/!?\[([^\[\]\n]+)\]\([^\s)]*$/, '$1')
        }
      }
      if (token.level !== 0 || token.nesting === 1) continue
      lastLine = tokens[start].map?.[0] ?? 0
      blocks.push(markdown.renderer.render(tokens.slice(start, index + 1), markdown.options, env))
      start = index + 1
    }
    if (streaming && lastLine > 0) {
      const lines = /\r\n?|\n/g
      for (let line = 0; line < lastLine; line++) lines.exec(tail)
      offset += lines.lastIndex
      stable = blocks.slice(0, -1)
    }
    previous = streaming ? value : ''
    sources = streaming ? reads : undefined
    return blocks
  }
}
