import { useState } from 'react'
import { ClipboardCopy, KeyRound, ShieldCheck, TriangleAlert } from 'lucide-react'
import { cn } from '@/lib/cn'
import { Button, Modal } from '@/components/ui'
import { useStore } from '@/lib/store'
import { aiChat } from '@/lib/ai/chat'
import { ApiError } from '@/lib/api/http'
import type { AiActionBlock, AiProposalApplyResult } from '@/lib/api/ai'
import { BlockTable } from './AiTableBlock'

/**
 * 账号变更单卡片。
 *
 * 这是整个 AI 链路里唯一能改数据的地方，而且必须是人点的：
 * 模型只会生成这张单子，`apply_proposal` 根本不在它的工具表里。
 *
 * 状态以服务端为准（`ai_proposals`），本地只做即时反馈，不自己算状态机。
 */

const STATUS_STYLE: Record<AiActionBlock['status'], { label: string; className: string }> = {
  pending: { label: '待确认', className: 'bg-amber/12 text-amber' },
  applied: { label: '已执行', className: 'bg-success/12 text-success' },
  cancelled: { label: '已取消', className: 'bg-ink/8 text-ink-2' },
  expired: { label: '已过期', className: 'bg-ink/8 text-ink-2' },
}

const OK_VALUES = ['可创建', '可执行']

function messageOf(error: unknown): string {
  if (error instanceof ApiError) return error.message
  if (error instanceof Error && error.message) return error.message
  return '操作失败，请稍后重试'
}

function timeText(iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return ''
  return date.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
}

export function AiActionCard({ block }: { block: AiActionBlock }) {
  const { toast } = useStore()
  const [applying, setApplying] = useState(false)
  const [cancelling, setCancelling] = useState(false)
  const [confirmOpen, setConfirmOpen] = useState(false)
  const [passwords, setPasswords] = useState<AiProposalApplyResult['passwords']>([])

  // 过期是时间到了就成立，不必等下一次请求；渲染时算一次就够
  const expiredByTime =
    block.status === 'pending' && block.expiresAt
      ? new Date(block.expiresAt).getTime() <= Date.now()
      : false
  const status: AiActionBlock['status'] = expiredByTime ? 'expired' : block.status

  const executable =
    block.kind === 'user_create' ? (block.counts.create ?? 0) : (block.counts.update ?? 0)
  const destructive = block.kind === 'user_change' && block.action === 'disabled'
  const verb = block.kind === 'user_create' ? '新建' : destructive ? '停用' : '启用'
  const blocked = (block.result?.counts?.skipped ?? 0) + (block.result?.counts?.failed ?? 0)

  async function apply() {
    setConfirmOpen(false)
    setApplying(true)
    try {
      const result = await aiChat.applyProposal(block.proposalId)
      setPasswords(result.passwords ?? [])
      // 用户管理页正开着的话，列表里还是旧数据，通知它重查一次
      window.dispatchEvent(new Event('pipe:users-changed'))
      const done = result.counts.ok ?? 0
      const rest = (result.counts.skipped ?? 0) + (result.counts.failed ?? 0)
      toast(rest ? `已${verb} ${done} 个账号，${rest} 个跳过` : `已${verb} ${done} 个账号`, 'success')
    } catch (error) {
      toast(messageOf(error), 'danger')
    } finally {
      setApplying(false)
    }
  }

  async function cancel() {
    setCancelling(true)
    try {
      await aiChat.cancelProposal(block.proposalId)
      toast('已取消，没有改动任何数据')
    } catch (error) {
      toast(messageOf(error), 'danger')
    } finally {
      setCancelling(false)
    }
  }

  function copyPasswords() {
    const text = passwords.map((p) => `${p.name}\t${p.phone}\t${p.password}`).join('\n')
    void navigator.clipboard
      .writeText(text)
      .then(() => toast('初始密码已复制', 'success'))
      .catch(() => toast('浏览器拒绝了剪贴板权限，请手动选择复制', 'danger'))
  }

  return (
    <div className="overflow-hidden rounded-[12px] border border-card-line bg-white">
      <div className="flex items-start gap-2 border-b border-card-line bg-canvas/50 px-2.5 py-2">
        <span className="mt-[1px] flex size-5 shrink-0 items-center justify-center rounded-full bg-amber/12">
          <ShieldCheck size={11} strokeWidth={2.2} className="text-amber" />
        </span>
        <div className="min-w-0 flex-1">
          <p className="truncate text-[11.5px] font-medium text-ink">{block.title}</p>
          <p className="mt-0.5 truncate text-[10px] text-ink-2">{block.summary}</p>
        </div>
        <span
          className={cn(
            'shrink-0 rounded-full px-1.5 py-0.5 text-[9.5px] font-medium',
            STATUS_STYLE[status].className,
          )}
        >
          {status === 'pending' && applying ? '执行中…' : STATUS_STYLE[status].label}
        </span>
      </div>

      <div className="px-2.5 py-2">
        <BlockTable
          columns={block.columns}
          rows={block.rows}
          verdictKey="verdict"
          okValues={OK_VALUES}
        />
      </div>

      {status === 'pending' ? (
        <div className="flex items-center gap-2 border-t border-card-line px-2.5 py-2">
          <p className="min-w-0 flex-1 text-[9.5px] leading-[1.5] text-ink-2">
            {executable > 0
              ? `确认后才写入数据库 · 有效期至 ${timeText(block.expiresAt)}`
              : '没有可执行的变更项'}
          </p>
          <Button
            variant="secondary"
            size="sm"
            className="h-7 px-2 text-[11px]"
            loading={cancelling}
            disabled={applying}
            onClick={cancel}
          >
            取消
          </Button>
          <Button
            variant={destructive ? 'danger' : 'primary'}
            size="sm"
            className="h-7 px-2.5 text-[11px]"
            loading={applying}
            disabled={executable === 0 || cancelling}
            onClick={() => (block.rows.length > 20 ? setConfirmOpen(true) : void apply())}
          >
            确认执行
          </Button>
        </div>
      ) : null}

      {status === 'applied' && block.result?.counts ? (
        <div className="space-y-1.5 border-t border-card-line px-2.5 py-2">
          <p className="flex items-center gap-1.5 text-[10.5px] text-ink">
            <ShieldCheck size={11} strokeWidth={2.2} className="shrink-0 text-success" />
            成功 {block.result.counts.ok ?? 0} 个
            {blocked > 0 ? <span className="text-ink-2">· 跳过 {blocked} 个</span> : null}
            <span className="ml-auto text-[9.5px] text-ink-2">已写入审计日志</span>
          </p>

          {passwords.length > 0 ? (
            <div className="rounded-[10px] border border-hairline bg-canvas/60 p-2">
              <div className="flex items-center gap-1.5">
                <KeyRound size={10} strokeWidth={2.2} className="shrink-0 text-ink-2" />
                <span className="text-[9.5px] text-ink-2">
                  初始密码仅此一次，离开本页后无法再查看
                </span>
                <button
                  type="button"
                  onClick={copyPasswords}
                  className="ml-auto flex shrink-0 items-center gap-1 text-[9.5px] text-info transition-opacity duration-240 hover:opacity-70"
                >
                  <ClipboardCopy size={10} strokeWidth={2.2} />
                  复制全部
                </button>
              </div>
              <ul className="mt-1.5 space-y-0.5">
                {passwords.map((item) => (
                  <li key={item.phone} className="flex items-center gap-2 text-[10px] text-ink">
                    <span className="w-[52px] shrink-0 truncate">{item.name}</span>
                    <span className="shrink-0 tabular-nums text-ink-2">{item.phone}</span>
                    <span className="ml-auto shrink-0 font-mono tabular-nums">{item.password}</span>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}

          {blocked > 0 ? (
            <p className="flex items-start gap-1.5 text-[9.5px] leading-[1.5] text-ink-2">
              <TriangleAlert size={10} strokeWidth={2.2} className="mt-[2px] shrink-0 text-amber" />
              <span className="min-w-0">
                跳过的条目未改动：
                {(block.result.rows ?? [])
                  .filter((row) => row.result !== 'ok')
                  .slice(0, 3)
                  .map((row) => `${row.name ?? ''}（${row.reason ?? ''}）`)
                  .join('、')}
              </span>
            </p>
          ) : null}
        </div>
      ) : null}

      {status === 'cancelled' || status === 'expired' ? (
        <p className="border-t border-card-line px-2.5 py-2 text-[9.5px] leading-[1.5] text-ink-2">
          {status === 'cancelled'
            ? '已取消，没有改动任何数据。'
            : '变更单已过期，没有改动任何数据。需要的话重新告诉我一次即可。'}
        </p>
      ) : null}

      <Modal open={confirmOpen} onClose={() => setConfirmOpen(false)} width={360}>
        <div className="p-5">
          <h2 className="text-[16px] font-semibold text-ink">
            确认{verb} {executable} 个账号？
          </h2>
          <p className="mt-1.5 text-[13px] leading-relaxed text-ink-2">
            {destructive
              ? '停用后这些账号无法登录，历史标记与记录保留，可随时启用。'
              : '确认后会立即写入数据库，并逐条记录审计日志。'}
          </p>
          <div className="mt-4 flex justify-end gap-2">
            <Button variant="secondary" size="sm" onClick={() => setConfirmOpen(false)}>
              取消
            </Button>
            <Button variant={destructive ? 'danger' : 'primary'} size="sm" onClick={() => void apply()}>
              确认执行
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  )
}
