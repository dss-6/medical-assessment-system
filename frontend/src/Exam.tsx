import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { api, when, flow } from './api'
import { Bubble, Note, Pics, Wait } from './ui'
type Ev = { client_id: string, pq_id: number, kind: string, value?: string }
const uid = () => crypto.randomUUID ? crypto.randomUUID() : Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, '0')).join('')
const clock = (s: number) => { s = Math.max(0, Math.ceil(s)); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60); return (h ? h + ':' : '') + String(m).padStart(2, '0') + ':' + String(s % 60).padStart(2, '0') }

export default function Exam() {
  const { id } = useParams(), nav = useNavigate(), key = 'mx-queue-' + id
  const [st, setSt] = useState<any>(null), [i, setI] = useState(0), [err, setErr] = useState(''), [left, setLeft] = useState(0), [offline, setOffline] = useState(false), [pal, setPal] = useState(false), [ask, setAsk] = useState(false), [busy, setBusy] = useState(false)
  const q = useRef<Ev[]>([]), sending = useRef<Promise<void> | null>(null), skew = useRef(0), since = useRef(Date.now()), cur = useRef<any>(null), loaded = useRef(false), dlg = useRef<HTMLDialogElement>(null), sec = useRef<number | null>(null)
  const store = () => { try { localStorage.setItem(key, JSON.stringify(q.current)) } catch { } }

  const flush = useCallback(async (): Promise<void> => {
    if (sending.current) { await sending.current; if (!q.current.length) return }
    if (!q.current.length) return
    const batch = q.current.slice(0, 200)
    sending.current = (async () => { try { const r = await api(`/me/attempts/${id}/events`, { events: batch }); const gone = new Set([...r.saved, ...r.refused]); q.current = q.current.filter(e => !gone.has(e.client_id)); store(); setOffline(false)
      const lost = batch.filter(e => r.refused.includes(e.client_id) && e.kind === 'select').length
      if (lost) setErr(`${lost} ${lost === 1 ? 'answer' : 'answers'} reached the server after the section closed and couldn't be saved.`) } catch (e: any) { if (e.status === 0 || e.status >= 500) setOffline(true); else setErr(e.message) } })()
    await sending.current; sending.current = null
  }, [id])
  const push = (pq_id: number, kind: string, value?: string) => { q.current.push({ client_id: uid(), pq_id, kind, value }); store() }
  const tick = useCallback(() => { const now = Date.now(), s = Math.round((now - since.current) / 1000); since.current = now; if (cur.current && s > 0 && !document.hidden) push(cur.current.id, 'time', String(Math.min(s, 300))) }, [])

  const load = useCallback(async () => {
    try { const r = await api(`/me/attempts/${id}`); skew.current = new Date(r.now).getTime() - Date.now()
      if (r.status === 'submitted') { try { localStorage.removeItem(key) } catch { } nav(`/done/${id}`, { replace: true }); return }
      // Answers still waiting to be sent win over the server copy on screen.
      for (const e of q.current) { const x = r.questions.find((y: any) => y.id === e.pq_id); if (!x) continue; if (e.kind === 'select') x.selected = e.value; if (e.kind === 'clear') x.selected = null; if (e.kind === 'review') x.review = e.value === '1'; if (e.kind === 'guess') x.guess = e.value === '1' }
      if (r.section !== sec.current) { sec.current = r.section; const first = r.questions.findIndex((x: any) => !x.visited); setI(Math.max(0, first)); since.current = Date.now() }
      setSt(r); setOffline(false)
    } catch (e: any) { if (e.status === 0 || e.status >= 500) setOffline(true); else setErr(e.message) }
  }, [id])

  useEffect(() => { if (!loaded.current) { loaded.current = true; try { q.current = JSON.parse(localStorage.getItem(key) || '[]') } catch { } } flush().then(load)
    const a = setInterval(() => { tick(); flush() }, 10000), hide = () => { if (document.hidden) { const s = Math.round((Date.now() - since.current) / 1000); if (cur.current && s > 0) push(cur.current.id, 'time', String(Math.min(s, 300))); flush() } else { since.current = Date.now(); flush().then(load) } }, on = () => flush().then(load)
    const warn = (e: BeforeUnloadEvent) => { if (q.current.length) e.preventDefault() }
    document.addEventListener('visibilitychange', hide); window.addEventListener('online', on); window.addEventListener('beforeunload', warn)
    return () => { clearInterval(a); document.removeEventListener('visibilitychange', hide); window.removeEventListener('online', on); window.removeEventListener('beforeunload', warn) } }, [])
  useEffect(() => { if (!st?.until) return; let fired = false
    const t = setInterval(async () => { const s = (new Date(st.until).getTime() - Date.now() - skew.current) / 1000; setLeft(s); if (s <= 0.3 && !fired) { fired = true; tick(); await flush(); setTimeout(load, 600) } else if (s < -6) { fired = true; await load() } }, 250)
    return () => clearInterval(t) }, [st])
  useEffect(() => { if (st?.phase === 'over' && st.status === 'in_progress') { const t = setTimeout(load, 2500); return () => clearTimeout(t) } }, [st])
  const Q = st?.questions[i]
  useEffect(() => { if (Q && cur.current?.id !== Q.id) { tick(); cur.current = Q; if (!Q.visited) { push(Q.id, 'view'); upd({ visited: true }) } window.scrollTo(0, 0) } if (!Q) cur.current = null }, [Q?.id])
  useEffect(() => { ask ? dlg.current?.showModal() : dlg.current?.close() }, [ask])
  const upd = (p: any) => setSt((s: any) => ({ ...s, questions: s.questions.map((x: any, k: number) => k === i ? { ...x, ...p } : x) }))
  const act = (kind: string, value: string | undefined, p: any) => { push(Q.id, kind, value); upd(p); flush() }

  if (!st) return <main className="page narrow"><Wait error={err || (offline ? "Can't reach the server. Your exam is safe; reconnecting…" : '')} retry={() => { setErr(''); load() }} /></main>
  if (st.phase === 'break') return <main className="page narrow"><h1>Break</h1><p>The next part starts in <b className="num">{clock(left)}</b>.</p><p>It will open by itself. If you're ready, you can start it now.</p><button className="main" onClick={async () => { try { await api(`/me/attempts/${id}/advance`, {}); load() } catch (e: any) { setErr(e.message) } }}>Start the next part</button>{err && <Note>{err}</Note>}</main>
  if (!Q) return <main className="page narrow"><p role="status">Time is up. Submitting your exam…</p></main>
  const n = { ans: st.questions.filter((x: any) => x.selected).length, rev: st.questions.filter((x: any) => x.review).length }, last = i === st.questions.length - 1
  const S = st.sections.find((s: any) => s.section === st.section), lastSection = st.section === st.sections.length - 1
  const submit = async () => { setBusy(true); tick(); await flush(); if (q.current.length) { setBusy(false); setAsk(false); setErr("Some answers haven't reached the server yet. Check your connection, then submit again."); return }
    try { await api(`/me/attempts/${id}/submit`, {}); try { localStorage.removeItem(key) } catch { } nav(`/done/${id}`, { replace: true }) } catch (e: any) { setErr(e.message); setBusy(false); setAsk(false) } }
  const palette = <><div className="grid" role="group" aria-label="Questions in this section">{st.questions.map((x: any, k: number) => <button key={x.id} aria-current={k === i || undefined} aria-label={`Question ${x.position}${x.selected ? ', answered' : x.visited ? ', not answered' : ', not seen'}${x.review ? ', marked for review' : ''}${x.guess ? ', guess' : ''}`} className={`cell ${x.selected ? 'on' : x.visited ? 'seen' : ''} ${x.review ? 'review' : ''} ${x.guess ? 'guess' : ''}`} onClick={() => { setI(k); setPal(false) }}>{x.position}</button>)}</div>
    <ul className="legend"><li><i className="cell on" />Answered</li><li><i className="cell seen" />Seen, not answered</li><li><i className="cell" />Not seen</li><li><i className="cell review" />For review</li><li><i className="cell guess" />Guess</li></ul></>
  return <div className="exam"><header className="ehead"><div><b>{S.name}</b><span>{n.ans} of {st.questions.length} answered</span></div><div className={'timer num' + (left < 300 ? ' low' : '')} role="timer" aria-label={`Time left ${clock(left)}`}>{clock(left)}</div><button className="palbtn" aria-expanded={pal} onClick={() => setPal(!pal)}>Questions</button></header>
    {offline && <p className="offline" role="status">You're offline. Answers are kept on this device and sent when you reconnect. The timer keeps running.</p>}{err && <Note>{err}</Note>}
    <div className="ebody"><main className="sheet"><h1>Question {Q.position}</h1><p className="stem">{flow(Q.stem)}</p><Pics shas={Q.images} base={`/me/attempts/${id}/media`} />
      <fieldset className="answers"><legend className="sr">Choose one answer</legend>{Q.options.map((o: any) => <label key={o.label} className={Q.selected === o.label ? 'picked' : ''}><input type="radio" name={'q' + Q.id} checked={Q.selected === o.label} onChange={() => act('select', o.label, { selected: o.label })} /><Bubble on={Q.selected === o.label}>{o.label}</Bubble><span>{o.text}</span></label>)}</fieldset>
      <div className="row"><button aria-pressed={Q.review} onClick={() => act('review', Q.review ? '0' : '1', { review: !Q.review })}>{Q.review ? 'Marked for review' : 'Mark for review'}</button><button aria-pressed={Q.guess} onClick={() => act('guess', Q.guess ? '0' : '1', { guess: !Q.guess })}>{Q.guess ? 'Marked as guess' : 'Mark as guess'}</button><button disabled={!Q.selected} onClick={() => act('clear', undefined, { selected: null })}>Clear response</button></div>
    </main><aside className={'palette' + (pal ? ' open' : '')}>{palette}{!st.strict_timing && !lastSection && <button onClick={async () => { if (!confirm("Close this section? You can't come back to it.")) return; tick(); await flush(); await api(`/me/attempts/${id}/advance`, {}).catch(e => setErr(e.message)); load() }}>Finish this section</button>}<button className="end" onClick={() => setAsk(true)}>Submit exam</button></aside></div>
    <footer className="efoot"><button disabled={!i} onClick={() => setI(i - 1)}>Previous</button><button className="main" disabled={last} onClick={() => { flush(); setI(i + 1) }}>Save and next</button></footer>
    <dialog ref={dlg} onClose={() => setAsk(false)}><h2>Submit the whole exam?</h2><p>In this section you've answered {n.ans} of {st.questions.length}{n.rev ? `, with ${n.rev} marked for review` : ''}. {!lastSection && <b>{st.sections.length - 1 - st.section} later sections haven't started, and you won't be able to take them. </b>}You can't change anything after submitting.</p><div className="row"><button onClick={() => setAsk(false)}>Keep working</button><button className="end" disabled={busy} onClick={submit}>{busy ? 'Submitting…' : 'Submit exam'}</button></div></dialog></div>
}
export { when }
