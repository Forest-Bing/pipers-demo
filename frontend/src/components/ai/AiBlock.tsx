import { TrendingUp, Info } from 'lucide-react'
import type {
  AiBlock,
  AiChartBlock,
  AiNoteBlock,
  AiTableBlock,
} from '@/lib/api/ai'
import { BlockTable } from './AiTableBlock'
import { AiActionCard } from './AiActionBlock'

/**
 * 结构化块的渲染。
 *
 * 块由后端根据**工具结果**生成（`app/modules/ai/blocks.py`），这里只负责画：
 * 列名是后端给的中文 label，不猜、不改、不重排。
 */

const numberFormat = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2 })

function formatCell(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'number') return numberFormat.format(value)
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

function toNumber(value: unknown): number {
  const n = typeof value === 'number' ? value : Number(value)
  return Number.isFinite(n) ? n : 0
}

function TableBlock({ block }: { block: AiTableBlock }) {
  return (
    <BlockTable columns={block.columns} rows={block.rows} title={block.title} />
  )
}

function ChartBlock({ block }: { block: AiChartBlock }) {
  const series = block.series[0]
  if (!series) return null

  const points = block.rows.map((row) => ({
    label: formatCell(row[block.x.key]),
    value: toNumber(row[series.key]),
  }))
  const max = Math.max(1, ...points.map((p) => p.value))

  return (
    <div className="rounded-[12px] border border-card-line bg-white px-3 pb-2 pt-2.5">
      <div className="flex items-center gap-1.5">
        <TrendingUp size={11} strokeWidth={2} className="shrink-0 text-ink-2" />
        <span className="truncate text-[10.5px] font-medium text-ink-2">
          {block.title ?? series.label}
        </span>
        <span className="ml-auto shrink-0 text-[10px] tabular-nums text-ink-2">
          峰值 {numberFormat.format(max)}
        </span>
      </div>

      {block.kind === 'line' ? (
        <div className="mt-2">
          <svg viewBox="0 0 100 44" preserveAspectRatio="none" className="h-[88px] w-full">
            <polyline
              points={points
                .map((p, i) => {
                  const x = points.length === 1 ? 50 : (i / (points.length - 1)) * 100
                  const y = 40 - (p.value / max) * 36
                  return `${x.toFixed(2)},${y.toFixed(2)}`
                })
                .join(' ')}
              fill="none"
              stroke="#0A84FF"
              strokeWidth="1.4"
              strokeLinejoin="round"
              strokeLinecap="round"
              vectorEffect="non-scaling-stroke"
            />
            {points.map((p, i) => {
              const x = points.length === 1 ? 50 : (i / (points.length - 1)) * 100
              const y = 40 - (p.value / max) * 36
              return <circle key={i} cx={x} cy={y} r="1.4" fill="#0A84FF" vectorEffect="non-scaling-stroke" />
            })}
          </svg>
          <div className="flex justify-between text-[9.5px] tabular-nums text-ink-2">
            <span className="truncate">{points[0]?.label}</span>
            {points.length > 1 ? <span className="truncate">{points[points.length - 1].label}</span> : null}
          </div>
        </div>
      ) : (
        <div className="mt-2.5">
          <div className="flex h-[80px] items-end gap-[3px]">
            {points.map((p, i) => (
              <div
                key={i}
                className="group relative flex h-full min-w-0 flex-1 items-end"
                title={`${p.label}：${numberFormat.format(p.value)}`}
              >
                <i
                  className="w-full rounded-t-[3px] bg-info/80 transition-colors duration-240 group-hover:bg-info"
                  style={{ height: `${Math.max(2, (p.value / max) * 100)}%` }}
                />
              </div>
            ))}
          </div>
          <div className="mt-1 flex gap-[3px]">
            {points.map((p, i) => (
              <span
                key={i}
                className="min-w-0 flex-1 truncate text-center text-[9px] text-ink-2"
                title={p.label}
              >
                {points.length <= 8 || i % Math.ceil(points.length / 6) === 0 ? p.label : ''}
              </span>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}

function NoteBlock({ block }: { block: AiNoteBlock }) {
  return (
    <p className="flex items-start gap-1.5 text-[10.5px] leading-[1.6] text-ink-2">
      <Info size={11} strokeWidth={2} className="mt-[3px] shrink-0" />
      <span className="min-w-0">{block.text}</span>
    </p>
  )
}

export function AiBlockList({ blocks }: { blocks: AiBlock[] }) {
  if (blocks.length === 0) return null
  return (
    <div className="space-y-1.5">
      {blocks.map((block, index) => {
        if (block.type === 'table') return <TableBlock key={index} block={block} />
        if (block.type === 'chart') return <ChartBlock key={index} block={block} />
        if (block.type === 'action') return <AiActionCard key={index} block={block} />
        if (block.type === 'note') return <NoteBlock key={index} block={block} />
        return null
      })}
    </div>
  )
}
