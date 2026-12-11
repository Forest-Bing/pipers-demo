/**
 * AI 问答窗的状态仓库。
 *
 * 为什么不放在 AdminLayout 的 useState 里：每个后台页面各自渲染 `<AdminLayout>`，
 * 路由切换会把布局连同局内 state 一起卸载——对话就丢了。这里用模块级单例 +
 * `useSyncExternalStore`，布局怎么重挂载都不影响对话；顺带用 sessionStorage 兜住刷新。
 */

import { useSyncExternalStore } from 'react'
import {
  aiApi,
  type AiActionBlock,
  type AiBlock,
  type AiProposalApplyResult,
  type AiStatus,
  type AiStreamEvent,
  type AiToolCall,
} from '../api/ai'
import { ApiError } from '../api/http'

export interface UiToolCall extends AiToolCall {
  /** 工具正在执行（SSE 的 tool 已到、tool_result 还没到） */
  running?: boolean
}

export interface ChatMessage {
  id: string
  role: 'user' | 'assistant'
  content: string
  blocks: AiBlock[]
  tools: UiToolCall[]
  error: string | null
  pending: boolean
  latencyMs?: number
  model?: string
}

export interface AiChatState {
  open: boolean
  status: AiStatus | null
  messages: ChatMessage[]
  streaming: boolean
  conversationId: string | null
  /** 会话归属：换人登录时要清空，否则后一个管理员会看到前一个的提问 */
  ownerId: string | null
}

const STORAGE_KEY = 'pipe.ai.chat.v1'
const KEEP_MESSAGES = 40

let seq = 0
const nextId = (): string => `${Date.now().toString(36)}-${(seq += 1).toString(36)}`

let state: AiChatState = {
  open: false,
  status: null,
  messages: [],
  streaming: false,
  conversationId: null,
  ownerId: null,
}

const listeners = new Set<() => void>()
let controller: AbortController | null = null
let statusRequested = false

function set(patch: Partial<AiChatState>): void {
  state = { ...state, ...patch }
  persist()
  for (const listener of listeners) listener()
}

function persist(): void {
  try {
    const payload = {
      ownerId: state.ownerId,
      conversationId: state.conversationId,
      messages: state.messages.slice(-KEEP_MESSAGES).map((m) => ({
        ...m,
        pending: false,
        tools: m.tools.map((t) => ({ ...t, running: false })),
      })),
    }
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify(payload))
  } catch {
    // 存不进去（隐私模式 / 配额满）不影响本会话继续用
  }
}

function hydrate(): void {
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY)
    if (!raw) return
    const parsed = JSON.parse(raw) as {
      ownerId?: string | null
      conversationId?: string | null
      messages?: ChatMessage[]
    }
    if (!Array.isArray(parsed.messages) || parsed.messages.length === 0) return
    state = {
      ...state,
      ownerId: parsed.ownerId ?? null,
      conversationId: parsed.conversationId ?? null,
      messages: parsed.messages,
    }
  } catch {
    // 旧版本存的格式对不上就丢掉，不阻塞组件
  }
}

hydrate()

function replaceFirstRunning(
  tools: UiToolCall[],
  name: string,
  patch: Partial<UiToolCall>,
): UiToolCall[] {
  const index = tools.findIndex((t) => t.running && t.name === name)
  if (index === -1) return tools
  return tools.map((t, i) => (i === index ? { ...t, ...patch, running: false } : t))
}

function patchMessage(id: string, fn: (message: ChatMessage) => ChatMessage): void {
  if (!state.messages.some((m) => m.id === id)) return
  set({ messages: state.messages.map((m) => (m.id === id ? fn(m) : m)) })
}

function messageOf(error: unknown): string {
  if (error instanceof ApiError) {
    return error.status === 403 ? '只有管理员可以使用数据问答' : error.message
  }
  if (error instanceof Error && error.message) return error.message
  return '请求失败，请稍后重试'
}

function handleEvent(messageId: string, event: AiStreamEvent): void {
  switch (event.type) {
    case 'conversation':
      set({ conversationId: event.conversationId })
      break
    case 'delta':
      patchMessage(messageId, (m) => ({ ...m, content: m.content + event.text }))
      break
    case 'reset_text':
      // 这一轮其实是工具轮，前面吐的字作废
      patchMessage(messageId, (m) => ({ ...m, content: '' }))
      break
    case 'tool':
      patchMessage(messageId, (m) => ({
        ...m,
        tools: [
          ...m.tools,
          {
            name: event.name,
            args: event.args,
            ok: true,
            ms: 0,
            rowCount: 0,
            truncated: false,
            error: null,
            running: true,
          },
        ],
      }))
      break
    case 'tool_result':
      patchMessage(messageId, (m) => ({
        ...m,
        tools: replaceFirstRunning(m.tools, event.name, {
          ok: event.ok,
          ms: event.ms,
          rowCount: event.rowCount,
          truncated: event.truncated,
          error: event.error,
        }),
      }))
      break
    case 'block':
      patchMessage(messageId, (m) => ({ ...m, blocks: [...m.blocks, event.block] }))
      break
    case 'done':
      patchMessage(messageId, (m) => ({
        ...m,
        content: event.answer,
        blocks: event.blocks,
        tools: event.toolCalls.map((t) => ({ ...t })),
        error: event.error,
        pending: false,
        latencyMs: event.meta?.latencyMs,
        model: event.meta?.model,
      }))
      break
    case 'error':
      patchMessage(messageId, (m) => ({ ...m, error: event.message }))
      break
    default:
      // meta / round 只用于调试，界面不需要
      break
  }
}

async function send(text: string): Promise<void> {
  const question = text.trim()
  if (!question || state.streaming) return

  const userMessage: ChatMessage = {
    id: nextId(),
    role: 'user',
    content: question,
    blocks: [],
    tools: [],
    error: null,
    pending: false,
  }
  const assistant: ChatMessage = {
    id: nextId(),
    role: 'assistant',
    content: '',
    blocks: [],
    tools: [],
    error: null,
    pending: true,
  }

  const conversationId = state.conversationId
  set({
    messages: [...state.messages, userMessage, assistant],
    streaming: true,
    open: true,
  })

  const ctrl = new AbortController()
  controller = ctrl

  try {
    await aiApi.stream(question, conversationId, (event) => handleEvent(assistant.id, event), ctrl.signal)
    // 连接提前断掉的情况：done 没到，pending 得自己收尾，否则界面一直转圈
    patchMessage(assistant.id, (m) =>
      m.pending
        ? { ...m, pending: false, error: m.error ?? '连接中断，没有收到完整回答' }
        : m,
    )
  } catch (error) {
    const aborted = error instanceof Error && error.name === 'AbortError'
    patchMessage(assistant.id, (m) => ({
      ...m,
      pending: false,
      error: aborted ? '已停止' : messageOf(error),
    }))
  } finally {
    controller = null
    set({ streaming: false })
  }
}

export const aiChat = {
  subscribe(listener: () => void): () => void {
    listeners.add(listener)
    return () => listeners.delete(listener)
  },

  getSnapshot(): AiChatState {
    return state
  },

  open(): void {
    set({ open: true })
    void aiChat.ensureStatus()
  },

  close(): void {
    set({ open: false })
  },

  toggle(): void {
    if (state.open) aiChat.close()
    else aiChat.open()
  },

  send,

  /** 由界面在登录用户变化时调用；归属不符就把对话清掉 */
  bindUser(userId: string | null): void {
    if (state.ownerId === userId) return
    if (state.ownerId !== null || userId === null) {
      controller?.abort()
      set({ ownerId: userId, messages: [], conversationId: null, streaming: false })
      return
    }
    // 老数据没记归属（升级前存的），只补上，不误删
    set({ ownerId: userId })
  },

  stop(): void {
    controller?.abort()
  },

  /** 开新对话：只清界面对话，不动历史库 */
  reset(): void {
    controller?.abort()
    set({ messages: [], conversationId: null, streaming: false })
  },

  /**
   * 把变更单的最新状态同步回内存里的卡片。
   *
   * 卡片状态的真值在 `ai_proposals` 表，这里只是照抄，不做本地状态机——
   * 两处各算一套迟早会对不上（刷新后服务端说已执行、界面说待确认）。
   */
  markProposal(proposalId: string, patch: Partial<AiActionBlock>): void {
    let touched = false
    const messages = state.messages.map((message) => {
      if (!message.blocks.some((b) => b.type === 'action' && b.proposalId === proposalId)) {
        return message
      }
      touched = true
      return {
        ...message,
        blocks: message.blocks.map((b) =>
          b.type === 'action' && b.proposalId === proposalId ? { ...b, ...patch } : b,
        ),
      }
    })
    if (touched) set({ messages })
  },

  /** 执行变更单。这是全链路唯一的写入口，只能被卡片上的按钮触发 */
  async applyProposal(proposalId: string): Promise<AiProposalApplyResult> {
    const result = await aiApi.applyProposal(proposalId)
    aiChat.markProposal(proposalId, {
      status: 'applied',
      result: { counts: result.counts, rows: result.rows },
    })
    return result
  },

  async cancelProposal(proposalId: string): Promise<void> {
    await aiApi.cancelProposal(proposalId)
    aiChat.markProposal(proposalId, { status: 'cancelled' })
  },

  async ensureStatus(): Promise<void> {
    if (state.status || statusRequested) return
    statusRequested = true
    try {
      const status = await aiApi.status()
      set({ status })
    } catch {
      // 状态拿不到就按「未知」显示，不挡对话
      statusRequested = false
    }
  },
}

export function useAiChat(): AiChatState {
  return useSyncExternalStore(aiChat.subscribe, aiChat.getSnapshot)
}
