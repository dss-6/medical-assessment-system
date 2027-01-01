export class ApiError extends Error { constructor(public status: number, m: string) { super(m) } }
export async function api<T = any>(path: string, body?: any, method?: string): Promise<T> {
  let r: Response
  try {
    r = await fetch('/api' + path, { method: method || (body === undefined ? 'GET' : 'POST'), credentials: 'same-origin',
      headers: { 'x-app': 'medexam', ...(body === undefined ? {} : { 'content-type': 'application/json' }) }, body: body === undefined ? undefined : JSON.stringify(body) })
  } catch { throw new ApiError(0, "Can't reach the server. Check your connection and try again.") }
  const isJson = (r.headers.get('content-type') || '').includes('json')
  const d: any = isJson ? await r.json().catch(() => null) : null
  if (r.ok && !isJson) throw new ApiError(0, 'The server sent something unexpected. Try again in a minute.')
  if (!r.ok) {
    if (r.status === 401 && !path.startsWith('/auth/')) window.dispatchEvent(new Event('signed-out'))
    const m = typeof d?.detail === 'string' ? d.detail : Array.isArray(d?.detail) ? 'Check the form: ' + d.detail.map((x: any) => x.loc?.at(-1)).join(', ') + '.'
      : r.status >= 502 ? 'The server is waking up. This can take about a minute on free hosting; try again shortly.' : 'Something went wrong on the server. Try again.'
    throw new ApiError(r.status, m)
  }
  return d
}
export const when = (s?: string | null) => s ? new Date(s).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short', year: 'numeric', hour: 'numeric', minute: '2-digit' }) + ' IST' : ''
export const dur = (s: number) => s < 60 ? `${s} s` : s < 3600 ? `${Math.floor(s / 60)} min ${s % 60} s` : `${Math.floor(s / 3600)} h ${Math.floor(s % 3600 / 60)} min`
export const mins = (m: number) => m < 60 ? `${m} min` : `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ''}`
export const words = (s: string) => { const t = (s || '').replace(/_/g, ' '); return t.charAt(0).toUpperCase() + t.slice(1) }
// Joins lines that the PDF wrapped mid-sentence. Display only: lists, tables and the stored text are left alone.
export const flow = (t: string) => (t || '').split('\n').reduce((a, l) => {
  const prev = a.slice(a.lastIndexOf('\n') + 1)
  const keep = !a || prev.length < 28 || /[:;?]$/.test(prev) || prev.includes(' | ') || l.includes(' | ') || /^\s*(?:\(?(?:[a-zA-Z]|\d{1,2}|[ivxIVX]{1,4})[.)]|[•\-–*])\s/.test(l)
  return a + (a ? keep ? '\n' : ' ' : '') + l }, '')
