import { request, type MemoryItem } from '../api'

interface RemoteStatus {
  status: 'pending' | 'accepted' | 'unconfirmed' | 'untracked'
  reason?: string | null
  updated_at?: string
}

export interface Cleanup extends RemoteStatus {
  id: string
  mission_id: string
}

export type MissionMemory = MemoryItem & { remote_sync?: RemoteStatus }

export async function readMemories(mission: string) {
  const current = await request<{ memories: MissionMemory[]; remote_cleanup?: Cleanup[] }>(
    `/api/studio/memory/${encodeURIComponent(mission)}`,
  )
  // 旧服务没有清理回执。其他投递只展示本账号的待办，不读取其正文。
  const cleanup = current.remote_cleanup ?? []
  if (current.remote_cleanup) {
    try {
      const account = await request<{ remote_cleanup: Cleanup[] }>('/api/studio/memory-cleanup')
      cleanup.push(...account.remote_cleanup.filter(row => row.mission_id !== mission && row.status !== 'accepted'))
    } catch {
      return { memories: current.memories, cleanup, partial: true }
    }
  }
  return { memories: current.memories, cleanup, partial: false }
}

export async function retryCleanup(id: string) {
  return request<{ remote_sync: RemoteStatus }>(
    `/api/studio/memory-cleanup/${encodeURIComponent(id)}/retry`,
    { method: 'POST' },
  )
}

export function syncLabel(sync?: RemoteStatus, cleanup = false) {
  if (!sync || sync.status === 'untracked') return ''
  const action = cleanup ? '清理' : '写入'
  if (sync.status === 'accepted') return `远端已受理${action}请求`
  if (sync.status === 'pending') return `正在核对远端${action}状态`
  const reasons: Record<string, string> = {
    mission_removed: '投递已删除，尚未发送清理请求',
    late_write: '写入回执晚于遗忘操作，请重新发起清理',
    disabled: '原记忆服务未启用',
    destination_changed: '记忆服务地址已变更，未向新地址发送',
    timeout: '请求超时',
    invalid_url: '服务地址无效',
    network: '暂时无法连接',
  }
  const reason = sync.reason ?? ''
  const detail = reasons[reason] ?? (/^http_\d{3}$/.test(reason) ? `HTTP ${reason.slice(5)}` : '')
  return `远端${action}待核对${detail ? ' · ' + detail : ''}`
}
