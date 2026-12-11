import { Table2 } from 'lucide-react'
import { cn } from '@/lib/cn'
import type { AiBlockColumn } from '@/lib/api/ai'

/**
 * 结构化表格块的渲染。
 *
 * 列名是后端给的中文 label，不猜、不改、不重排。
 * 单独抽出来是因为变更单卡片也要用同一张表，避免两处样式越写越不像。
 */

const numberFormat = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2 })

export function formatCell(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'number') return numberFormat.format(value)
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

interface TableBlockProps {
  columns: AiBlockColumn[]
  rows: Record<string, unknown>[]
  title?: string
  /** 判定列：不在 okValues 里的单元格用警示色显示 */
  verdictKey?: string
  okValues?: string[]
}

export function BlockTable({ columns, rows, title, verdictKey, okValues }: TableBlockProps) {
  return (
    <div className="overflow-hidden rounded-[12px] border border-card-line bg-white">
      {title ? (
        <div className="flex items-center gap-1.5 border-b border-card-line bg-canvas/60 px-2.5 py-1.5">
          <Table2 size={11} strokeWidth={2} className="shrink-0 text-ink-2" />
          <span className="truncate text-[11px] font-medium text-ink-2">{title}</span>
        </div>
      ) : null}

      <div className="max-h-[248px] overflow-auto">
        <table className="w-full border-collapse">
          <thead>
            <tr>
              {columns.map((column) => (
                <th
                  key={column.key}
                  className="whitespace-nowrap bg-white px-2 py-1.5 text-left text-[10.5px] font-medium text-ink-2"
                >
                  {column.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, index) => {
              const blocked =
                Boolean(verdictKey) &&
                !(okValues ?? []).includes(String(row[verdictKey as string] ?? ''))
              return (
                <tr key={index} className="border-t border-card-line">
                  {columns.map((column) => (
                    <td
                      key={column.key}
                      className={cn(
                        'whitespace-nowrap px-2 py-1.5 text-[11px] text-ink',
                        typeof row[column.key] === 'number' && 'text-right tabular-nums',
                        blocked && column.key === verdictKey && 'text-alert',
                      )}
                    >
                      {formatCell(row[column.key])}
                    </td>
                  ))}
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </div>
  )
}
