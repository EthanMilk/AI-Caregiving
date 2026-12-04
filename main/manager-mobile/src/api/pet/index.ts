import { http } from '@/http/request/alova'

const options = { meta: { ignoreAuth: false, toast: false }, cacheFor: { expire: 0 } }
export const petGet = <T = any>(path: string) => http.Get<T>(`/pet${path}`, options)
export const petPost = <T = any>(path: string, data: unknown) => http.Post<T>(`/pet${path}`, data, { ...options, timeout: 45000 })
export const petSave = (child: string, data: unknown) => http.Put(`/pet/children/${encodeURIComponent(child)}/profile`, data, options)
