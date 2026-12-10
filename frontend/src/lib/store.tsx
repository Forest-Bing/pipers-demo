import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react'
import {
  ApiError,
  keypointsApi,
  marksApi,
  pipelinesApi,
  usersApi,
  type MarkInput,
  type UserInput,
} from './api'
import { useAuth } from './auth'
import type { Keypoint, Mark, Pipeline, User, UserStatus } from './mock/types'

/**
 * 前端数据仓库：所有数据来自后端（`./api` → `/api/*`），首帧不再读 localStorage。
 *
 * - `ready=false` 时页面要显示 loading 态：RDS Serverless 冷启动会有 3–8 秒唤醒
 *   （plan §S1），这段时间不能白屏。
 * - 写操作一律先落库再把返回值合并回内存；失败统一 toast `ApiError.message`。
 * - `users` 只有管理员能取（`/api/admin/users` 是 admin-only），普通用户拿到空数组。
 */

export interface ToastItem {
  id: number
  message: string
  tone: 'default' | 'success' | 'danger'
}

interface StoreValue {
  marks: Mark[]
  users: User[]
  keypoints: Keypoint[]
  pipelines: Pipeline[]
  /** false 表示首屏数据还在路上 */
  ready: boolean
  refresh: () => Promise<void>
  createMark: (input: MarkInput) => Promise<Mark | null>
  updateMark: (id: string, patch: Partial<MarkInput>) => Promise<Mark | null>
  deleteMark: (id: string) => Promise<boolean>
  addUser: (input: UserInput) => Promise<User | null>
  updateUser: (
    id: string,
    patch: Partial<Omit<UserInput, 'password'>> & { status?: UserStatus },
  ) => Promise<User | null>
  resetUserPassword: (id: string) => Promise<string | null>
  toasts: ToastItem[]
  toast: (message: string, tone?: ToastItem['tone']) => void
  dismissToast: (id: number) => void
}

const StoreContext = createContext<StoreValue | null>(null)

export function StoreProvider({ children }: { children: ReactNode }) {
  const { user } = useAuth()
  const isAdmin = user?.role === 'admin'

  const [marks, setMarks] = useState<Mark[]>([])
  const [users, setUsers] = useState<User[]>([])
  const [keypoints, setKeypoints] = useState<Keypoint[]>([])
  const [pipelines, setPipelines] = useState<Pipeline[]>([])
  const [ready, setReady] = useState(false)
  const [toasts, setToasts] = useState<ToastItem[]>([])
  const seq = useRef(0)

  const dismissToast = useCallback((id: number) => {
    setToasts((list) => list.filter((t) => t.id !== id))
  }, [])

  const toast = useCallback((message: string, tone: ToastItem['tone'] = 'default') => {
    seq.current += 1
    const id = seq.current
    setToasts((list) => [...list, { id, message, tone }])
    window.setTimeout(() => {
      setToasts((list) => list.filter((t) => t.id !== id))
    }, 2600)
  }, [])

  /** 统一的错误出口：ApiError 直接展示 message，其它错误给兜底文案 */
  const report = useCallback(
    (err: unknown, fallback = '操作失败，请稍后重试') => {
      const message = err instanceof ApiError ? err.message : fallback
      toast(message, 'danger')
    },
    [toast],
  )

  /** 全量拉一次（数据量小：标记个位、用户 53、关键点 20） */
  const fetchAll = useCallback(async () => {
    const [nextMarks, nextKeypoints, nextPipelines, nextUsers] = await Promise.all([
      marksApi.list(),
      keypointsApi.list(),
      pipelinesApi.list(),
      // /api/admin/users 是 admin-only，普通用户直接跳过，省一次 403
      isAdmin ? usersApi.list() : Promise.resolve([] as User[]),
    ])
    setMarks(nextMarks)
    setKeypoints(nextKeypoints)
    setPipelines(nextPipelines)
    setUsers(nextUsers)
  }, [isAdmin])

  // 登录身份变了就重新拉；未登录时清空，别把上个账号的数据留在内存里
  useEffect(() => {
    if (!user) {
      setMarks([])
      setUsers([])
      setKeypoints([])
      setPipelines([])
      setReady(false)
      return
    }

    let alive = true
    setReady(false)
    void (async () => {
      try {
        await fetchAll()
      } catch (err) {
        if (alive) report(err, '数据读取失败，请检查后端是否已启动')
      } finally {
        if (alive) setReady(true)
      }
    })()
    return () => {
      alive = false
    }
  }, [user, fetchAll, report])

  const refresh = useCallback(async () => {
    try {
      await fetchAll()
    } catch (err) {
      report(err, '刷新失败，请稍后重试')
    }
  }, [fetchAll, report])

  const createMark = useCallback(
    async (input: MarkInput) => {
      try {
        const mark = await marksApi.create(input)
        setMarks((list) => [mark, ...list])
        return mark
      } catch (err) {
        report(err, '标记提交失败')
        return null
      }
    },
    [report],
  )

  const updateMark = useCallback(
    async (id: string, patch: Partial<MarkInput>) => {
      try {
        const mark = await marksApi.update(id, patch)
        setMarks((list) => list.map((m) => (m.id === id ? mark : m)))
        return mark
      } catch (err) {
        report(err, '标记保存失败')
        return null
      }
    },
    [report],
  )

  const deleteMark = useCallback(
    async (id: string) => {
      try {
        await marksApi.remove(id)
        setMarks((list) => list.filter((m) => m.id !== id))
        return true
      } catch (err) {
        report(err, '删除失败')
        return false
      }
    },
    [report],
  )

  const addUser = useCallback(
    async (input: UserInput) => {
      try {
        const created = await usersApi.create(input)
        setUsers((list) => [created, ...list])
        return created
      } catch (err) {
        report(err, '账号创建失败')
        return null
      }
    },
    [report],
  )

  const updateUser = useCallback(
    async (
      id: string,
      patch: Partial<Omit<UserInput, 'password'>> & { status?: UserStatus },
    ) => {
      try {
        const updated = await usersApi.update(id, patch)
        setUsers((list) => list.map((u) => (u.id === id ? updated : u)))
        return updated
      } catch (err) {
        report(err, '账号更新失败')
        return null
      }
    },
    [report],
  )

  const resetUserPassword = useCallback(
    async (id: string) => {
      try {
        return await usersApi.resetPassword(id)
      } catch (err) {
        report(err, '重置密码失败')
        return null
      }
    },
    [report],
  )

  const value = useMemo<StoreValue>(
    () => ({
      marks,
      users,
      keypoints,
      pipelines,
      ready,
      refresh,
      createMark,
      updateMark,
      deleteMark,
      addUser,
      updateUser,
      resetUserPassword,
      toasts,
      toast,
      dismissToast,
    }),
    [
      marks,
      users,
      keypoints,
      pipelines,
      ready,
      refresh,
      createMark,
      updateMark,
      deleteMark,
      addUser,
      updateUser,
      resetUserPassword,
      toasts,
      toast,
      dismissToast,
    ],
  )

  return <StoreContext.Provider value={value}>{children}</StoreContext.Provider>
}

export function useStore(): StoreValue {
  const ctx = useContext(StoreContext)
  if (!ctx) throw new Error('useStore 必须在 StoreProvider 内使用')
  return ctx
}
