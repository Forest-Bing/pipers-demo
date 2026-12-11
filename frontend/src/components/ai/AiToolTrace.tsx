import { useState } from 'react'
import { AlertCircle, Check, ChevronDown, Database, Loader2 } from 'lucide-react'
import { cn } from '@/lib/cn'
import type { UiToolCall } from '@/lib/ai/chat'

/**
 * 工具调用轨迹。
 *
 * 默认收成一行「已查询 N 次 · 聚合统计」——管理人员关心的是结论，
 * 但「数字从哪来的」必须可查，所以展开后给出工具名、参数、耗时与行数。
 */

const TOOL_LABEL: Record<string, string> = {
  aggregate: '聚合统计',
  find_records: '明细查询',
  describe_data: '数据范围',
  run_readonly_sql: '只读 SQL',
}

function labelOf(name: string): string {
  return TOOL_LABEL[name] ?? name
}

function argsText(args: Record<string, unknown>): string {
  const entries = Object.entries(args)
  if (entries.length === 0) return ''
  return entries
    .map(([key, value]) => {
      const text = typeof value === 'object' && value !== null ? JSON.stringify(value) : String(value)
      return `${key}=${text}`
    })
    .join(' · ')
}

export function AiToolTrace({ tools }: { tools: UiToolCall[] }) {
  const [open, setOpen] = useState(false)
  if (tools.length === 0) return null

  const running = tools.some((t) => t.running)
  const failed = tools.filter((t) => !t.running && !t.ok).length
  const summary = Array.from(new Set(tools.map((t) => labelOf(t.name)))).join('、')

  return (
    <div className="overflow-hidden rounded-[10px] border border-card-line bg-canvas/50">
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        className="flex w-full items-center gap-1.5 px-2 py-1.5 text-left transition-colors duration-240 hover:bg-ink/[0.03]"
      >
        {running ? (
          <Loader2 size={11} strokeWidth={2.2} className="shrink-0 animate-spin text-info" />
        ) : (
          <Database size={11} strokeWidth={2} className="shrink-0 text-ink-2" />
        )}

        <span className="shrink-0 text-[10.5px] text-ink-2">
          {running ? '正在查询…' : `已查询 ${tools.length} 次`}
        </span>
        {failed > 0 ? (
          <span className="shrink-0 text-[10.5px] text-alert">{failed} 次失败</span>
        ) : null}

        <span className="ml-auto min-w-0 truncate text-[10px] text-ink-2/80">{summary}</span>
        <ChevronDown
          size={11}
          strokeWidth={2}
          className={cn('shrink-0 text-ink-2 transition-transform duration-240', open && 'rotate-180')}
        />
      </button>

      {open ? (
        <ul className="space-y-1.5 border-t border-card-line px-2 py-1.5">
          {tools.map((tool, index) => (
            <li key={index} className="flex items-start gap-1.5">
              {tool.running ? (
                <Loader2 size={10} strokeWidth={2.2} className="mt-[3px] shrink-0 animate-spin text-info" />
              ) : tool.ok ? (
                <Check size={10} strokeWidth={2.6} className="mt-[3px] shrink-0 text-success" />
              ) : (
                <AlertCircle size={10} strokeWidth={2.2} className="mt-[3px] shrink-0 text-alert" />
              )}

              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-1.5">
                  <span className="shrink-0 text-[10.5px] font-medium text-ink">{labelOf(tool.name)}</span>
                  <span className="shrink-0 font-mono text-[9.5px] text-ink-2/70">{tool.name}</span>
                  <span className="ml-auto shrink-0 text-[9.5px] tabular-nums text-ink-2">
                    {tool.running ? '…' : tool.ok ? `${tool.ms}ms · ${tool.rowCount} 行` : '失败'}
                  </span>
                </div>
                {argsText(tool.args) ? (
                  <p className="mt-0.5 break-all font-mono text-[9.5px] leading-[1.5] text-ink-2">
                    {argsText(tool.args)}
                  </p>
                ) : null}
                {tool.error ? (
                  <p className="mt-0.5 break-all text-[9.5px] leading-[1.5] text-alert">{tool.error}</p>
                ) : null}
              </div>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  )
}
