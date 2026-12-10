import { MAP_CENTER } from '../amap'
import { distanceMeters } from '../geo'
import { formatDistance, formatTime } from '../format'
import { ApiError, request, setAuthToken, uploadFile } from './http'
import type {
  AuditLog,
  Keypoint,
  KeypointType,
  Mark,
  MarkKind,
  Pipeline,
  Position,
  User,
  UserRole,
  UserStatus,
} from '../mock/types'
import { KEYPOINT_TYPE_LABEL } from '../mock/types'

/**
 * 接口层：页面只认这里的函数名，函数签名与改造前保持一致。
 *
 * 数据源已经是真后端（`/api/*`，经 Vite 代理同源访问），没有 mock 回退。
 * `Mark.title` / `Mark.distance` / `Mark.time` 属于**派生字段**，仍在这里算：
 * 后端只给 createdAt / lng / lat / keypointCode，展示格式归前端（plan §3）。
 */

export { ApiError }
/** 上传（NewMarkPage 用）；返回相对路径 */
export { uploadFile as upload }
/** 会话 token 注入（auth.tsx 用）：每次请求自动带 Authorization */
export { setAuthToken }

/** 后端分页出参是 items；页面历史上用 rows，这里做一次收敛，页面不用改 */
interface PagePayload<T> {
  items: T[]
  total: number
  page: number
  pageSize: number
}

function toRows<T>(page: PagePayload<T>): { rows: T[]; total: number; page: number; pageSize: number } {
  return { rows: page.items, total: page.total, page: page.page, pageSize: page.pageSize }
}

/** 拼出「关键点编号 · 名称/类型」，与 mock 时期的口径一致 */
function titleOf(mark: Mark): string {
  if (!mark.keypointCode) return '手动落点'
  if (mark.keypointType === 'valve') {
    return `${mark.keypointCode} · ${mark.keypointName ?? KEYPOINT_TYPE_LABEL.valve}`
  }
  return `${mark.keypointCode} · ${KEYPOINT_TYPE_LABEL[mark.keypointType ?? 'stake']}`
}

/** 展示字段（time / distance / title）在读取时算，避免把过期值写进库里 */
function decorate(mark: Mark): Mark {
  return {
    ...mark,
    title: titleOf(mark),
    time: formatTime(mark.createdAt),
    distance: formatDistance(distanceMeters(MAP_CENTER, [mark.lng, mark.lat])),
  }
}

const byNewest = (a: Mark, b: Mark) => (a.createdAt < b.createdAt ? 1 : -1)

// ---------------------------------------------------------------- 认证

export interface LoginParams {
  phone: string
  password: string
  /** 登录页页签：要求返回的角色必须匹配（后端不认这个字段，在前端判） */
  expectRole?: UserRole
}

export interface LoginResult {
  user: User
  token: string
}

export const authApi = {
  /** POST /api/auth/login */
  async login({ phone, password, expectRole }: LoginParams): Promise<LoginResult> {
    const result = await request<LoginResult>('/api/auth/login', {
      method: 'POST',
      json: { phone, password },
    })
    if (expectRole && expectRole !== result.user.role) {
      throw new ApiError(
        403,
        expectRole === 'admin'
          ? '该手机号不是管理员账号，请切换到「用户登录」'
          : '该手机号是管理员账号，请切换到「管理员登录」',
      )
    }
    return result
  },

  /** GET /api/auth/me：带 token 换回最新用户信息（同时用于过期检测） */
  async me(): Promise<User> {
    return request<User>('/api/auth/me')
  },
}

// ---------------------------------------------------------------- 标记

export interface MarkInput {
  kind: MarkKind
  lng: number
  lat: number
  description: string
  keypointId?: string
  /** 已上传的相对路径列表 */
  photos?: string[]
  /** 已上传的录音 */
  audio?: { url: string; duration: number; size?: number }
  pending?: boolean
}

export interface MarkQuery {
  kind?: MarkKind | 'all'
  /** 视野范围 [minLng, minLat, maxLng, maxLat]，对应 GET /marks?bbox= */
  bbox?: [number, number, number, number]
  /** 缩放级别：<12 时后端返回 413（PRD §3.1） */
  zoom?: number
}

export const marksApi = {
  /** GET /api/marks?bbox=&zoom=&kind= */
  async list(query: MarkQuery = {}): Promise<Mark[]> {
    const rows = await request<Mark[]>('/api/marks', {
      query: {
        zoom: query.zoom,
        bbox: query.bbox ? query.bbox.map((n) => Number(n.toFixed(6))).join(',') : undefined,
        kind: query.kind && query.kind !== 'all' ? query.kind : undefined,
      },
    })
    return rows.map(decorate).sort(byNewest)
  },

  /** GET /api/marks/{id} */
  async get(id: string): Promise<Mark> {
    return decorate(await request<Mark>(`/api/marks/${id}`))
  },

  /** POST /api/marks */
  async create(input: MarkInput): Promise<Mark> {
    const row = await request<Mark>('/api/marks', {
      method: 'POST',
      json: {
        kind: input.kind,
        lng: input.lng,
        lat: input.lat,
        description: input.description,
        keypointId: input.keypointId,
        photos: input.photos ?? [],
        audio: input.audio,
      },
    })
    return decorate(row)
  },

  /** PATCH /api/marks/{id}：只改描述、追加附件 */
  async update(id: string, patch: Partial<MarkInput>): Promise<Mark> {
    const row = await request<Mark>(`/api/marks/${id}`, {
      method: 'PATCH',
      json: {
        description: patch.description,
        photos: patch.photos,
        audio: patch.audio,
      },
    })
    return decorate(row)
  },

  /** DELETE /api/marks/{id}（硬删除，级联附件，后端同时删磁盘文件） */
  async remove(id: string): Promise<void> {
    await request<void>(`/api/marks/${id}`, { method: 'DELETE' })
  },

  /** GET /api/admin/marks：真分页（时间倒序） */
  async listAdmin(
    params: { page?: number; pageSize?: number; kind?: MarkKind | 'all'; keyword?: string } = {},
  ): Promise<{ rows: Mark[]; total: number; page: number; pageSize: number }> {
    const page = await request<PagePayload<Mark>>('/api/admin/marks', {
      query: {
        page: params.page ?? 1,
        pageSize: params.pageSize ?? 10,
        kind: params.kind && params.kind !== 'all' ? params.kind : undefined,
        keyword: params.keyword,
      },
    })
    return { ...toRows(page), rows: page.items.map(decorate) }
  },
}

// ---------------------------------------------------------------- 用户

export interface UserInput {
  name: string
  phone: string
  position: Position
  role: UserRole
  password: string
}

export interface UserQuery {
  page?: number
  pageSize?: number
  keyword?: string
  position?: Position
  status?: UserStatus
  /** 创建日期区间，格式 YYYY-MM-DD（含首含尾） */
  createdFrom?: string
  createdTo?: string
}

export const usersApi = {
  /** GET /api/admin/users：一次取满（pageSize 上限 100），给统计卡与手机号查重 */
  async list(): Promise<User[]> {
    const page = await request<PagePayload<User>>('/api/admin/users', {
      query: { page: 1, pageSize: 100 },
    })
    return page.items
  },

  /** GET /api/admin/users：真分页 + 搜索 + 日期范围 */
  async query(params: UserQuery = {}): Promise<{
    rows: User[]
    total: number
    page: number
    pageSize: number
  }> {
    const page = await request<PagePayload<User>>('/api/admin/users', {
      query: {
        page: params.page ?? 1,
        pageSize: params.pageSize ?? 10,
        keyword: params.keyword,
        position: params.position,
        status: params.status,
        createdFrom: params.createdFrom,
        createdTo: params.createdTo,
      },
    })
    return toRows(page)
  },

  /** POST /api/admin/users */
  async create(input: UserInput): Promise<User> {
    return request<User>('/api/admin/users', { method: 'POST', json: input })
  },

  /** PATCH /api/admin/users/{id} */
  async update(
    id: string,
    patch: Partial<Omit<UserInput, 'password'>> & { status?: UserStatus },
  ): Promise<User> {
    return request<User>(`/api/admin/users/${id}`, { method: 'PATCH', json: patch })
  },

  /** POST /api/admin/users/{id}/reset-password，返回新密码（仅此一次可见） */
  async resetPassword(id: string): Promise<string> {
    const data = await request<{ password: string }>(`/api/admin/users/${id}/reset-password`, {
      method: 'POST',
    })
    return data.password
  },
}

// ---------------------------------------------------------------- 台账 / 管段 / 审计

export const keypointsApi = {
  /** GET /api/keypoints?type= ：全量返回，距离由前端补（plan §3） */
  async list(params: { type?: KeypointType | 'all' } = {}): Promise<Keypoint[]> {
    const rows = await request<Omit<Keypoint, 'distance'>[]>('/api/keypoints', {
      query: { type: params.type && params.type !== 'all' ? params.type : undefined },
    })
    return rows
      .map((row) => ({
        ...row,
        distance: distanceMeters(MAP_CENTER, [row.lng, row.lat]),
      }))
      .sort((a, b) => a.distance - b.distance)
  },
}

export const pipelinesApi = {
  /** GET /api/pipelines */
  async list(): Promise<Pipeline[]> {
    return request<Pipeline[]>('/api/pipelines')
  },
}

export const auditApi = {
  /** GET /api/admin/audit-logs */
  async list(
    params: { page?: number; pageSize?: number } = {},
  ): Promise<{ rows: AuditLog[]; total: number; page: number; pageSize: number }> {
    const page = await request<PagePayload<AuditLog>>('/api/admin/audit-logs', {
      query: { page: params.page ?? 1, pageSize: params.pageSize ?? 20 },
    })
    return toRows(page)
  },
}
