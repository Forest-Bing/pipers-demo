import { ZoomIn } from 'lucide-react'

interface ZoomHintProps {
  onLocate?: () => void
  /** 提示正文，默认按 PRD §3.1 的 12 级门槛写 */
  detail?: string
  /** 按钮文案；不给 onLocate 时不渲染按钮 */
  actionLabel?: string
}

/**
 * 画板 3「地图 · 缩放过度提示」。
 *
 * 两个入口：`/?zoom=province`（设计稿静态态）与地图真实 zoom<12 时后端返回 413
 * （由 `MapOverlay` 接住后挂到地图容器里）。文案口径统一走 PRD §3.1：12 级门槛、单次上限 500。
 */
export default function ZoomHint({
  onLocate,
  detail = '当前缩放级别过低，放大到 12 级以上即可查看视野内的标记',
  actionLabel = '放大查看',
}: ZoomHintProps) {
  return (
    <div className="pointer-events-none absolute inset-0 z-20 flex items-center justify-center px-8">
      <div className="glass pointer-events-auto w-full max-w-[300px] px-5 py-5 text-center">
        <span className="mx-auto flex size-11 items-center justify-center rounded-full bg-info/10 text-info">
          <ZoomIn size={20} strokeWidth={1.9} />
        </span>
        <p className="mt-3 text-[15px] font-semibold text-ink">请放大地图查看标记</p>
        <p className="mt-1.5 text-[12px] leading-relaxed text-ink-2">{detail}</p>
        {onLocate ? (
          <button
            type="button"
            onClick={onLocate}
            className="mt-3 text-[13px] font-medium text-info transition-opacity duration-240 hover:opacity-75"
          >
            {actionLabel}
          </button>
        ) : null}
      </div>
    </div>
  )
}
