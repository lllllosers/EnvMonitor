import { shallowRef } from 'vue'

interface Account {
  username: string
  role: 'admin' | 'lab'
}

export const account = shallowRef<Account | null>(null)
export const connection = shallowRef('正在连接')
export const accountError = shallowRef('')

export class ApiError extends Error {
  constructor(readonly status: number, message: string) {
    super(message)
  }
}

export async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers)
  if (options.body) headers.set('Content-Type', 'application/json')
  let response: Response
  try {
    response = await fetch(`/api/v1${path}`, {
      ...options, headers, credentials: 'same-origin',
      signal: options.signal ?? AbortSignal.timeout(12000),
    })
  } catch (error) {
    if (options.signal?.aborted) throw error
    connection.value = '服务未连接'
    throw new ApiError(0, '无法连接服务，请检查本机启动状态。')
  }
  connection.value = response.status === 503 ? '数据库未就绪' : '服务已连接'
  if (!response.ok) {
    if (response.status === 401 && path !== '/auth/login') account.value = null
    const body = await response.json().catch(() => null)
    throw new ApiError(response.status, typeof body?.detail === 'string' ? body.detail : '请求失败，请稍后重试。')
  }
  return response.status === 204 ? undefined as T : await response.json() as T
}

export function message(error: unknown): string {
  return error instanceof ApiError ? error.message : '操作失败，请稍后重试。'
}

export async function restoreAccount() {
  try {
    account.value = await request<Account>('/auth/me')
    accountError.value = ''
  } catch (error) {
    accountError.value = error instanceof ApiError && error.status === 401 ? '' : message(error)
  }
}

export async function login(username: string, password: string) {
  account.value = await request<Account>('/auth/login', {
    method: 'POST', body: JSON.stringify({ username, password }),
  })
  accountError.value = ''
}

export async function logout() {
  await request<void>('/auth/logout', { method: 'POST' })
  account.value = null
}

export async function changePassword(current: string, next: string, confirm: string) {
  await request<void>('/auth/password', {
    method: 'POST',
    body: JSON.stringify({ current_password: current, new_password: next, confirm_password: confirm }),
  })
  account.value = null
}
