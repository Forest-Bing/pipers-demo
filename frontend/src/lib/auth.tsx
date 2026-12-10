import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react'
import { ApiError, authApi, setAuthToken } from '@/lib/api'
import type { User, UserRole } from './mock/types'

/**
 * 会话：`{token, user}` 存 localStorage（PRD 决策 D6：安全基线刻意从简，接受 XSS 风险）。
 *
 * - 首帧直接从 localStorage 恢复，避免刷新时闪一下登录页；随后 `GET /api/auth/me` 复核，
 *   401/403（token 过期或账号被停用）→ 清会话，交给路由守卫送回登录页。
 * - 退出登录 = 清本地会话（后端没有 /auth/logout，D18）。
 */

const SESSION_KEY = 'pipe.session'

interface StoredSession {
  token: string
  user: User
}

interface AuthValue {
  user: User | null
  role: UserRole | null
  /** 登录成功后返回用户；失败抛 ApiError（401 密码错 / 403 已停用或页签不符） */
  login: (phone: string, password: string, expectRole?: UserRole) => Promise<User>
  logout: () => void
}

const AuthContext = createContext<AuthValue | null>(null)

function readSession(): StoredSession | null {
  try {
    const raw = localStorage.getItem(SESSION_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw) as Partial<StoredSession>
    if (typeof parsed?.token !== 'string' || !parsed.token) return null
    if (!parsed.user || typeof parsed.user.id !== 'string') return null
    return { token: parsed.token, user: parsed.user as User }
  } catch {
    return null
  }
}

function persist(session: StoredSession | null): void {
  try {
    if (session) localStorage.setItem(SESSION_KEY, JSON.stringify(session))
    else localStorage.removeItem(SESSION_KEY)
  } catch {
    // 隐私模式写不进去：不影响本次会话
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<StoredSession | null>(() => {
    const initial = readSession()
    // 同步注入 token，之后 StoreProvider 的首次请求就带得上
    setAuthToken(initial?.token ?? null)
    return initial
  })

  // 复核一次会话：token 过期 / 账号停用 → 清掉
  useEffect(() => {
    if (!session) return
    let alive = true
    void authApi
      .me()
      .then((user) => {
        if (!alive) return
        const next = { token: session.token, user }
        persist(next)
        setSession(next)
      })
      .catch((err: unknown) => {
        if (!alive) return
        if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
          setAuthToken(null)
          persist(null)
          setSession(null)
        }
      })
    return () => {
      alive = false
    }
    // 只在挂载时复核一次，登录后再复核没有意义
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const login = useCallback(async (phone: string, password: string, expectRole?: UserRole) => {
    const { user, token } = await authApi.login({ phone, password, expectRole })
    setAuthToken(token)
    persist({ token, user })
    setSession({ token, user })
    return user
  }, [])

  const logout = useCallback(() => {
    setAuthToken(null)
    persist(null)
    setSession(null)
  }, [])

  const value = useMemo<AuthValue>(
    () => ({ user: session?.user ?? null, role: session?.user.role ?? null, login, logout }),
    [session, login, logout],
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth(): AuthValue {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth 必须在 AuthProvider 内使用')
  return ctx
}
