/**
 * 唯一数据出口：所有页面都经这里访问后端，不保留 mock 回退（决策 15 / D19）。
 *
 * - `VITE_API_BASE` 必须留空：留空时请求走相对路径 `/api/...`，由 Vite 代理转发，
 *   浏览器视角同源（所以后端不配 CORS）。填成 `http://127.0.0.1:8210` 会让手机端图片全裂。
 * - 错误统一抛 `ApiError(status, detail)`，`detail` 来自后端 `{"detail": "..."}`。
 */

export class ApiError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

const BASE = (import.meta.env.VITE_API_BASE ?? '').replace(/\/+$/, '')

let authToken: string | null = null

/** 由 AuthProvider 在登录 / 恢复会话 / 退出时调用 */
export function setAuthToken(token: string | null): void {
  authToken = token
}

/** 后端返回的是相对路径（`/api/uploads/x.jpg`），这里补上可选的 BASE；空 BASE 原样返回 */
export function assetUrl(url: string): string {
  if (!url || /^(https?:|blob:|data:)/.test(url)) return url
  return `${BASE}${url}`
}

function headers(json: boolean): Record<string, string> {
  const next: Record<string, string> = {}
  if (json) next['Content-Type'] = 'application/json'
  if (authToken) next.Authorization = `Bearer ${authToken}`
  return next
}

async function toApiError(res: Response): Promise<ApiError> {
  let detail = `请求失败（HTTP ${res.status}）`
  try {
    const body = (await res.json()) as { detail?: unknown }
    if (typeof body?.detail === 'string' && body.detail) detail = body.detail
  } catch {
    // 非 JSON 错误体（例如代理层 502）就用兜底文案
  }
  return new ApiError(res.status, detail)
}

export interface RequestOptions {
  method?: 'GET' | 'POST' | 'PATCH' | 'DELETE'
  json?: unknown
  /** 值为 undefined / null / '' 的键会被丢掉，避免 `?keyword=` 这种空参 */
  query?: Record<string, string | number | boolean | undefined | null>
  signal?: AbortSignal
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = 'GET', json, query, signal } = options

  let url = `${BASE}${path}`
  if (query) {
    const qs = new URLSearchParams()
    for (const [key, value] of Object.entries(query)) {
      if (value === undefined || value === null || value === '') continue
      qs.set(key, String(value))
    }
    const tail = qs.toString()
    if (tail) url += `?${tail}`
  }

  const init: RequestInit = { method, signal, headers: headers(json !== undefined) }
  if (json !== undefined) init.body = JSON.stringify(json)

  const res = await fetch(url, init)
  if (!res.ok) throw await toApiError(res)
  // 204（删除成功）没有响应体
  if (res.status === 204) return undefined as T
  return (await res.json()) as T
}

/**
 * SSE 流式请求（AI 问答用）。
 *
 * 用 `fetch` + `ReadableStream` 而不是 `EventSource`：EventSource 只能 GET、
 * 不能带 Authorization 头，也不支持请求体。这里按 `\n\n` 切帧、只认 `data:` 行，
 * 坏帧静默跳过——一帧解析失败不该让整个回答中断。
 */
export async function streamSse(
  path: string,
  json: unknown,
  onEvent: (event: Record<string, unknown>) => void,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch(`${BASE}${path}`, {
    method: 'POST',
    headers: { ...headers(true), Accept: 'text/event-stream' },
    body: JSON.stringify(json),
    signal,
  })
  if (!res.ok) throw await toApiError(res)
  if (!res.body) throw new ApiError(0, '当前浏览器不支持流式响应')

  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })

      let cut = buffer.search(/\r?\n\r?\n/)
      while (cut !== -1) {
        const frame = buffer.slice(0, cut)
        buffer = buffer.slice(cut).replace(/^\r?\n\r?\n/, '')

        const data = frame
          .split(/\r?\n/)
          .filter((line) => line.startsWith('data:'))
          .map((line) => line.slice(5).trimStart())
          .join('\n')

        if (data && data !== '[DONE]') {
          try {
            onEvent(JSON.parse(data) as Record<string, unknown>)
          } catch {
            // 非 JSON 帧（心跳 / 代理插入的内容）直接忽略
          }
        }
        cut = buffer.search(/\r?\n\r?\n/)
      }
    }
  } finally {
    reader.releaseLock()
  }
}

/**
 * 单文件上传：multipart 直传后端，返回**相对路径**（决策 10 / D16）。
 * 不要改回预签名 / STS——后端只有 `POST /api/uploads` 这一条路。
 */
export async function uploadFile(file: Blob, type: 'image' | 'audio'): Promise<string> {
  const form = new FormData()
  form.append('type', type)
  form.append('file', file, type === 'image' ? 'photo.jpg' : 'audio.webm')

  const res = await fetch(`${BASE}/api/uploads`, {
    method: 'POST',
    body: form,
    headers: headers(false),
  })
  if (!res.ok) throw await toApiError(res)
  const data = (await res.json()) as { url: string }
  return data.url
}
