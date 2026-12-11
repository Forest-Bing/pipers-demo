import { useEffect, useState } from 'react'
import { Sparkles } from 'lucide-react'
import { cn } from '@/lib/cn'
import { aiChat, useAiChat } from '@/lib/ai/chat'
import { useAuth } from '@/lib/auth'
import { AiPanel } from './AiPanel'

/**
 * 管理后台右下角的 AI 入口：收起时是一枚玻璃圆钮，展开后是问答面板。
 *
 * 挂在 `AdminLayout` 上，所以每个后台页面都在；对话状态存放在 `lib/ai/chat`
 * 的模块级单例里，切页面不会丢。
 */

export function AiDock() {
  const { open, streaming } = useAiChat()
  const { user } = useAuth()
  const [entered, setEntered] = useState(false)

  // 同一浏览器换账号登录时，不能把上一个人的提问留在窗里
  useEffect(() => {
    aiChat.bindUser(user?.id ?? null)
  }, [user?.id])

  // 打开时先以「缩一点 + 透明」挂载，下一帧再过渡到终态，才有展开感
  useEffect(() => {
    if (!open) {
      setEntered(false)
      return
    }
    const frame = requestAnimationFrame(() => setEntered(true))
    return () => cancelAnimationFrame(frame)
  }, [open])

  useEffect(() => {
    void aiChat.ensureStatus()
  }, [])

  return (
    <div className="pointer-events-none fixed bottom-6 right-6 z-40 flex flex-col items-end">
      {open ? (
        <div
          className={cn(
            'pointer-events-auto origin-bottom-right transition-all duration-240 ease-glass',
            entered ? 'scale-100 opacity-100' : 'translate-y-2 scale-[0.97] opacity-0',
          )}
        >
          <AiPanel />
        </div>
      ) : (
        <button
          type="button"
          onClick={() => aiChat.open()}
          title="问数据（AI 助手）"
          aria-label="打开数据助手"
          className="pointer-events-auto relative flex size-[52px] items-center justify-center rounded-full border border-hairline bg-white/90 text-info shadow-glass backdrop-blur-glass transition-all duration-240 ease-glass hover:scale-[1.04] hover:bg-white active:scale-95"
        >
          <Sparkles size={21} strokeWidth={1.9} />
          {streaming ? (
            <i className="absolute -right-0.5 -top-0.5 size-2.5 animate-pulse rounded-full border-2 border-white bg-success" />
          ) : null}
        </button>
      )}
    </div>
  )
}
