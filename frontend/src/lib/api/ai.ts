/**
 * AI 问答接口（仅管理员）。
 *
 * 后端两条入口共用同一个 agent 生成器：
 * - `POST /api/ai/chat`         非流式，脚本/评估集用
 * - `POST /api/ai/chat/stream`  SSE，浮动窗用
 *
 * 结构化渲染由后端 `blocks` 决定，前端只负责画，不解析自然语言、不猜表格列。
 */

import { request, streamSse } from './http'

export interface AiStatus {
  provider: string
  model: string
  keyConfigured: boolean
  tools: string[]
  maxRounds: number
  maxTokens: number
  sqlRowCap: number
  sqlTimeoutMs: number
}

export interface AiBlockColumn {
  key: string
  label: string
}

export interface AiTableBlock {
  type: 'table'
  title?: string
  columns: AiBlockColumn[]
  rows: Record<string, unknown>[]
  meta?: Record<string, unknown>
}

export interface AiChartBlock {
  type: 'chart'
  kind: 'bar' | 'line'
  title?: string
  x: AiBlockColumn
  series: AiBlockColumn[]
  rows: Record<string, unknown>[]
}

export interface AiNoteBlock {
  type: 'note'
  text: string
}

/**
 * 账号变更单。
 *
 * `status` / `result` 以服务端为准：消息里存的是生成当刻的快照，
 * 读接口会按 ai_proposals 的最新状态覆盖。前端只认这里的四个状态。
 */
export interface AiActionBlock {
  type: 'action'
  proposalId: string
  kind: 'user_create' | 'user_change'
  title: string
  summary: string
  status: 'pending' | 'applied' | 'cancelled' | 'expired'
  expiresAt: string
  /** 变更后的状态：disabled 表示这是停用（破坏性，按钮用警示色） */
  action?: 'active' | 'disabled' | null
  columns: AiBlockColumn[]
  rows: Record<string, unknown>[]
  counts: Record<string, number>
  result: {
    counts?: Record<string, number>
    rows?: Record<string, unknown>[]
  } | null
}

export type AiBlock = AiTableBlock | AiChartBlock | AiNoteBlock | AiActionBlock

export interface AiProposalApplyResult {
  proposalId: string
  status: 'applied' | 'cancelled'
  summary: string
  counts: Record<string, number>
  rows: Record<string, unknown>[]
  /** 新建账号的初始密码，仅此一次返回，不落库 */
  passwords: { name: string; phone: string; password: string }[]
}

export interface AiToolCall {
  name: string
  args: Record<string, unknown>
  ok: boolean
  ms: number
  rowCount: number
  truncated: boolean
  error: string | null
}

export interface AiRunMeta {
  provider?: string
  model?: string
  latencyMs?: number
  maxRounds?: number
  tools?: string[]
  toolsUsed?: string[]
  noTools?: boolean
}

export interface AiChatReply {
  conversationId: string
  answer: string
  blocks: AiBlock[]
  toolCalls: AiToolCall[]
  usage: Record<string, number>
  rounds: number
  error: string | null
  latencyMs: number
  provider: string
  model: string
}

export interface AiConversation {
  id: string
  title: string
  createdAt: string
  updatedAt: string | null
}

export interface AiMessage {
  id: number
  role: 'user' | 'assistant'
  content: string
  blocks: AiBlock[] | null
  toolCalls: AiToolCall[] | null
  createdAt: string
}

/** 流式事件（与 `app/modules/ai/agent.py` 头部协议一一对应） */
export type AiStreamEvent =
  | { type: 'conversation'; conversationId: string }
  | { type: 'meta'; meta: AiRunMeta }
  | { type: 'round'; index: number }
  | { type: 'delta'; text: string }
  | { type: 'reset_text' }
  | { type: 'tool'; id: string; name: string; args: Record<string, unknown> }
  | {
      type: 'tool_result'
      id: string
      name: string
      ok: boolean
      ms: number
      rowCount: number
      truncated: boolean
      error: string | null
    }
  | { type: 'block'; block: AiBlock }
  | {
      type: 'done'
      answer: string
      blocks: AiBlock[]
      toolCalls: AiToolCall[]
      usage: Record<string, number>
      rounds: number
      error: string | null
      meta: AiRunMeta
    }
  | { type: 'error'; message: string }

export const aiApi = {
  /** GET /api/ai/status */
  async status(): Promise<AiStatus> {
    return request<AiStatus>('/api/ai/status')
  },

  /** POST /api/ai/chat */
  async chat(message: string, conversationId?: string | null): Promise<AiChatReply> {
    return request<AiChatReply>('/api/ai/chat', {
      method: 'POST',
      json: { message, conversationId: conversationId || undefined },
    })
  },

  /** GET /api/ai/conversations */
  async conversations(): Promise<AiConversation[]> {
    return request<AiConversation[]>('/api/ai/conversations')
  },

  /** GET /api/ai/conversations/{id}/messages */
  async messages(conversationId: string): Promise<AiMessage[]> {
    return request<AiMessage[]>(`/api/ai/conversations/${conversationId}/messages`)
  },

  /** POST /api/ai/chat/stream —— 逐事件回调；取消传 AbortSignal */
  async stream(
    message: string,
    conversationId: string | null,
    onEvent: (event: AiStreamEvent) => void,
    signal?: AbortSignal,
  ): Promise<void> {
    await streamSse(
      '/api/ai/chat/stream',
      { message, conversationId: conversationId || undefined },
      (raw) => onEvent(raw as AiStreamEvent),
      signal,
    )
  },

  /** POST /api/ai/proposals/{id}/apply —— 唯一写入口，必须管理员亲手点 */
  async applyProposal(proposalId: string): Promise<AiProposalApplyResult> {
    return request<AiProposalApplyResult>(`/api/ai/proposals/${proposalId}/apply`, {
      method: 'POST',
    })
  },

  /** POST /api/ai/proposals/{id}/cancel */
  async cancelProposal(
    proposalId: string,
  ): Promise<{ proposalId: string; status: 'cancelled' }> {
    return request<{ proposalId: string; status: 'cancelled' }>(
      `/api/ai/proposals/${proposalId}/cancel`,
      { method: 'POST' },
    )
  },
}
