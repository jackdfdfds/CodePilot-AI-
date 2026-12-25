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
// Model output never loads remote media or opens external URLs. Only approved source snapshots are interactive.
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
markdown.renderer.rules.code_inline = (tokens, i, _options, env: { reads: Action[] }) => {
  const label = tokens[i].content
  const match = /^(.*?)(?:(?::|#L)(\d+)(?:[-–]\d+)?)?$/.exec(label)
  const path = match?.[1]?.replace(/^\.\//, '')
  const line = Number(match?.[2]) || 0
  const source = env.reads.find(
    (a) =>
      a.file === path &&
      (!line ||
        ((a.start_line || 1) <= line && line < (a.start_line || 1) + (a.result || '').split('\n').length)),
  )
  if (!source) return '<code>' + esc(label) + '</code>'
  return (
    '<button type="button" class="citation" data-source="' +
    esc(source.id) +
    '" data-line="' +
    line +
    '">' +
    esc(label) +
    '</button>'
  )
}
export const renderAnswer = (value: string, reads: Action[]) => markdown.render(value, { reads })
