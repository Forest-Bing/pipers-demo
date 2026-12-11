import { useEffect, useRef, useState } from 'react'
import { ArrowUp, Lock, Plus, Sparkles, Square, X } from 'lucide-react'
import { cn } from '@/lib/cn'
import { aiChat, useAiChat, type ChatMessage } from '@/lib/ai/chat'
import { AiBlockList } from './AiBlock'
import { AiToolTrace } from './AiToolTrace'

/**
 * AI 问答面板（管理员侧，右下角浮动）。
 *
 * 交互按 Apple 的习惯来：圆角 24、留白克制、蓝色只用在「发送」与链接，
 * 文字是主角，表格与图表作为论据跟在答案下面；工具调用折成一行，想追查再展开。
 */

const SUGGESTIONS = [
  '各职位的用户占比是多少？',
  '本月新增了几个标记',
  '停用的用户都有谁',
  '近半年每月新增用户数',
  '把技术员都停用',
]

function providerLabel(provider?: string, model?: string, keyConfigured?: boolean): string {
  if (!provider) return '连接中…'
  if (provider === 'mock' || keyConfigured === false) return '本地规则模式 · 数字仍来自真实查询'
  return model ?? provider
}

function Typing() {
  return (
    <span className="flex items-center gap-1 py-0.5">
      {[0, 1, 2].map((i) => (
        <i
          key={i}
          className="size-1.5 animate-pulse rounded-full bg-ink-2/60"
          style={{ animationDelay: `${i * 160}ms` }}
        />
      ))}
    </span>
  )
}

function UserBubble({ message }: { message: ChatMessage }) {
  return (
    <div className="flex justify-end">
      <p className="max-w-[85%] whitespace-pre-wrap break-words rounded-[16px] rounded-br-[5px] bg-info px-3 py-1.5 text-[12.5px] leading-[1.55] text-white">
        {message.content}
      </p>
    </div>
  )
}

function AssistantBubble({ message }: { message: ChatMessage }) {
  const footer = !message.pending && (message.latencyMs || message.model)
  return (
    <div className="space-y-1.5">
      <AiToolTrace tools={message.tools} />

      {message.content ? (
        <p className="whitespace-pre-wrap break-words text-[12.5px] leading-[1.68] text-ink">
          {message.content}
        </p>
      ) : message.pending ? (
        <Typing />
      ) : null}

      <AiBlockList blocks={message.blocks} />

      {message.error ? (
        <p className="rounded-[8px] bg-alert/10 px-2 py-1 text-[10.5px] leading-[1.5] text-alert">
          {message.error}
        </p>
      ) : null}

      {footer ? (
        <p className="text-[9.5px] tabular-nums text-ink-2/70">
          {message.latencyMs
            ? message.latencyMs < 1000
              ? `${message.latencyMs}ms`
              : `${(message.latencyMs / 1000).toFixed(1)}s`
            : ''}
          {message.latencyMs && message.model ? ' · ' : ''}
          {message.model ?? ''}
        </p>
      ) : null}
    </div>
  )
}

export function AiPanel() {
  const state = useAiChat()
  const [text, setText] = useState('')
  const scrollRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const stickRef = useRef(true)

  // 贴底时才自动滚：用户往上翻历史时不该被新内容拽回去
  useEffect(() => {
    const el = scrollRef.current
    if (!el || !stickRef.current) return
    el.scrollTop = el.scrollHeight
  }, [state.messages])

  useEffect(() => {
    inputRef.current?.focus()
  }, [])

  function handleScroll() {
    const el = scrollRef.current
    if (!el) return
    stickRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 64
  }

  function grow() {
    const el = inputRef.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, 96)}px`
  }

  function submit(value = text) {
    const question = value.trim()
    if (!question || state.streaming) return
    setText('')
    stickRef.current = true
    if (inputRef.current) {
      inputRef.current.style.height = 'auto'
      inputRef.current.focus()
    }
    void aiChat.send(question)
  }

  return (
    <div className="flex h-[min(620px,calc(100dvh-120px))] w-[min(404px,calc(100vw-28px))] flex-col overflow-hidden rounded-glass border border-hairline bg-white/90 shadow-glass backdrop-blur-glass">
      {/* 头部 */}
      <header className="flex h-[52px] shrink-0 items-center gap-2 border-b border-card-line px-3.5">
        <span className="flex size-7 shrink-0 items-center justify-center rounded-full bg-info/10">
          <Sparkles size={14} strokeWidth={2} className="text-info" />
        </span>
        <div className="min-w-0">
          <p className="truncate text-[12.5px] font-semibold leading-tight text-ink">数据助手</p>
          <p className="truncate text-[9.5px] leading-tight text-ink-2">
            {providerLabel(state.status?.provider, state.status?.model, state.status?.keyConfigured)}
          </p>
        </div>

        <div className="ml-auto flex shrink-0 items-center gap-0.5">
          <button
            type="button"
            onClick={() => {
              aiChat.reset()
              inputRef.current?.focus()
            }}
            title="新对话"
            aria-label="新对话"
            className="flex size-7 items-center justify-center rounded-full text-ink-2 transition-colors duration-240 hover:bg-ink/5 hover:text-ink"
          >
            <Plus size={15} strokeWidth={2} />
          </button>
          <button
            type="button"
            onClick={() => aiChat.close()}
            title="收起"
            aria-label="收起"
            className="flex size-7 items-center justify-center rounded-full text-ink-2 transition-colors duration-240 hover:bg-ink/5 hover:text-ink"
          >
            <X size={15} strokeWidth={2} />
          </button>
        </div>
      </header>

      {/* 对话区 */}
      <div
        ref={scrollRef}
        onScroll={handleScroll}
        className="min-h-0 flex-1 space-y-3.5 overflow-y-auto px-3.5 py-3.5"
      >
        {state.messages.length === 0 ? (
          <div className="pt-2">
            <span className="flex size-9 items-center justify-center rounded-full bg-info/10">
              <Sparkles size={17} strokeWidth={1.9} className="text-info" />
            </span>
            <p className="mt-2.5 text-[13px] font-semibold text-ink">库里的数据，直接问</p>
            <p className="mt-1 text-[11.5px] leading-[1.65] text-ink-2">
              用户、标记、关键点、管线与审计日志都能查。回答里的每个数字都经过只读查询，
              查不到时我会直接说查不到。要改动账号，我会先给一张变更单，你点确认才生效。
            </p>
            <div className="mt-3 flex flex-wrap gap-1.5">
              {SUGGESTIONS.map((item) => (
                <button
                  key={item}
                  type="button"
                  onClick={() => submit(item)}
                  className="rounded-full border border-hairline bg-white px-2.5 py-1 text-[11px] text-ink transition-colors duration-240 hover:border-info/40 hover:bg-info/5 hover:text-info"
                >
                  {item}
                </button>
              ))}
            </div>
          </div>
        ) : (
          state.messages.map((message) =>
            message.role === 'user' ? (
              <UserBubble key={message.id} message={message} />
            ) : (
              <AssistantBubble key={message.id} message={message} />
            ),
          )
        )}
      </div>

      {/* 输入区 */}
      <div className="shrink-0 border-t border-card-line px-3 pb-2.5 pt-2">
        <div className="flex items-end gap-1.5 rounded-[18px] border border-hairline bg-canvas px-2.5 py-1.5 transition-colors duration-240 focus-within:border-info/40 focus-within:bg-white">
          <textarea
            ref={inputRef}
            rows={1}
            value={text}
            onChange={(event) => {
              setText(event.target.value)
              grow()
            }}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                event.preventDefault()
                submit()
              }
            }}
            placeholder="问点什么，例如「各职位的用户占比」"
            className="max-h-[96px] min-h-[24px] flex-1 resize-none bg-transparent py-1 text-[12.5px] leading-[1.55] text-ink outline-none placeholder:text-ink-2"
          />

          {state.streaming ? (
            <button
              type="button"
              onClick={() => aiChat.stop()}
              title="停止生成"
              aria-label="停止生成"
              className="mb-0.5 flex size-[30px] shrink-0 items-center justify-center rounded-full bg-ink/75 text-white transition-all duration-240 hover:bg-ink active:scale-95"
            >
              <Square size={10} strokeWidth={3} fill="currentColor" />
            </button>
          ) : (
            <button
              type="button"
              onClick={() => submit()}
              disabled={!text.trim()}
              title="发送"
              aria-label="发送"
              className={cn(
                'mb-0.5 flex size-[30px] shrink-0 items-center justify-center rounded-full transition-all duration-240 active:scale-95',
                text.trim()
                  ? 'bg-info text-white shadow-fab hover:brightness-[1.04]'
                  : 'bg-ink/10 text-ink-2',
              )}
            >
              <ArrowUp size={15} strokeWidth={2.6} />
            </button>
          )}
        </div>

        <p className="mt-1.5 flex items-center gap-1 px-0.5 text-[9.5px] text-ink-2">
          <Lock size={9} strokeWidth={2.2} className="shrink-0" />
          仅管理员可见 · 查询直接回答，账号变更需你点确认
        </p>
      </div>
    </div>
  )
}
