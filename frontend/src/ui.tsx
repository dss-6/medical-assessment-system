import { useCallback, useEffect, useRef, useState } from 'react'
import { api, flow } from './api'
export function useLoad<T = any>(path: string | null) {
  const [data, set] = useState<T | null>(null), [error, setErr] = useState(''), n = useRef(0)
  const reload = useCallback(async () => { if (!path) return; const k = ++n.current
    try { const d = await api<T>(path); if (k === n.current) { set(d); setErr('') } } catch (e: any) { if (k === n.current) setErr(e.message) } }, [path])
  useEffect(() => { reload() }, [reload])
  return { data, error, reload, set }
}
export function useAct() {
  const [busy, setBusy] = useState(''), [msg, setMsg] = useState<{ ok: boolean, text: string } | null>(null)
  const run = async (name: string, f: () => Promise<any>, ok = '') => { setBusy(name); setMsg(null)
    try { const r = await f(); const t = typeof r === 'string' ? r : ok; if (t) setMsg({ ok: true, text: t }); return r ?? true } catch (e: any) { setMsg({ ok: false, text: e.message }); return null } finally { setBusy('') } }
  return { busy, run, note: msg && <Note ok={msg.ok}>{msg.text}</Note>, clear: () => setMsg(null) }
}
export const Note = ({ ok, children }: any) => <p role={ok ? 'status' : 'alert'} className={'note ' + (ok ? 'ok' : 'bad')}>{children}</p>
export const Wait = ({ error, retry }: { error?: string, retry?: () => void }) => error ? <div><Note>{error}</Note>{retry && <button onClick={retry}>Try again</button>}</div> : <p className="quiet" role="status">Loading…</p>
export const Field = ({ label, hint, children }: any) => <label className="field"><span>{label}</span>{children}{hint && <small>{hint}</small>}</label>
export const Bar = ({ v, label }: { v: number, label: string }) => <div className="bar" role="img" aria-label={label}><i style={{ width: Math.min(100, v) + '%' }} /></div>
export const Bubble = ({ on, children, tone = '' }: any) => <span className={`bubble ${on ? 'on' : ''} ${tone}`} aria-hidden>{children}</span>
export function Pics({ shas, base }: { shas: string[], base: string }) {
  const [big, setBig] = useState(''), ref = useRef<HTMLDialogElement>(null)
  useEffect(() => { if (big) ref.current?.showModal() }, [big])
  if (!shas?.length) return null
  return <div className="pics">{shas.map((s, i) => <button key={s} className="pic" onClick={() => setBig(s)} aria-label={`Enlarge image ${i + 1}`}><img src={`/api${base}/${s}`} alt={`Question image ${i + 1}`} /></button>)}
    {big && <dialog ref={ref} className="zoom" onClose={() => setBig('')} onClick={() => ref.current?.close()}><img src={`/api${base}/${big}`} alt="Enlarged question image" /><button>Close image</button></dialog>}</div>
}
export function ReviewList({ items, base }: { items: any[], base: string }) {
  const [f, setF] = useState('all')
  const kind = (q: any) => !q.selected ? 'blank' : q.selected === q.answer ? 'correct' : 'wrong'
  const shown = items.filter(q => f === 'all' || (f === 'marked' ? q.review || q.guess : kind(q) === f))
  return <section><div className="tabs" role="group" aria-label="Show">{[['all', 'All'], ['wrong', 'Wrong'], ['blank', 'Not answered'], ['correct', 'Correct'], ['marked', 'Review or guess']].map(([k, l]) =>
    <button key={k} aria-pressed={f === k} onClick={() => setF(k)}>{l} ({items.filter(q => k === 'all' || (k === 'marked' ? q.review || q.guess : kind(q) === k)).length})</button>)}</div>
    {!shown.length && <p className="quiet">No questions here.</p>}
    {shown.map(q => <article key={q.position} className="rev"><h3>Question {q.position} <span className={'tag ' + kind(q)}>{{ blank: 'Not answered', correct: 'Correct', wrong: 'Wrong' }[kind(q)]}</span></h3>
      <p className="stem">{flow(q.stem)}</p><Pics shas={q.images} base={base} />
      <ul className="opts">{q.options.map((o: any) => <li key={o.label} className={o.label === q.answer ? 'right' : o.label === q.selected ? 'mine' : ''}><Bubble on={o.label === q.selected}>{o.label}</Bubble><span>{o.text}{o.label === q.answer && <b> Correct answer</b>}{o.label === q.selected && o.label !== q.answer && <b> Your answer</b>}</span></li>)}</ul>
      {q.explanation ? <details><summary>Explanation from the source</summary><p className="stem">{flow(q.explanation)}</p><Pics shas={q.expl_images} base={base} /></details> : <p className="quiet">The source file gives no explanation for this question.</p>}
      <p className="quiet">{q.subject}. {dur2(q.seconds)} spent. Source: {q.source.file}, page {q.source.page}{q.source.number ? `, question ${q.source.number}` : ''}.{q.answer_origin === 'admin' ? ' Answer set by your administrator.' : ''}</p></article>)}</section>
}
const dur2 = (s: number) => s < 60 ? s + ' s' : Math.floor(s / 60) + ' min ' + s % 60 + ' s'
export function Report({ r }: { r: any }) {
  const T = ({ rows, name }: any) => rows?.length ? <div className="scroll"><table><thead><tr><th>{name}</th><th>Correct</th><th aria-label="Chart" /><th>Wrong</th><th>Blank</th><th>Time</th></tr></thead><tbody>{rows.map((x: any) => <tr key={x.name}><td>{x.name}</td><td>{x.correct} of {x.total}</td><td><Bar v={x.percent} label={x.percent + '%'} /></td><td>{x.wrong}</td><td>{x.blank}</td><td>{dur2(x.seconds)}</td></tr>)}</tbody></table></div> : null
  const c = r.changes || {}
  return <><div className="score"><strong>{+r.score.toFixed(2)}</strong><span>out of {r.max_score} ({r.percent}%){r.pass_marks != null && <><br />{r.score >= r.pass_marks ? 'Above' : 'Below'} the pass mark of {r.pass_marks}</>}</span></div>
    <dl className="facts"><div><dt>Correct</dt><dd>{r.correct}</dd></div><div><dt>Wrong</dt><dd>{r.wrong}</dd></div><div><dt>Not answered</dt><dd>{r.blank}</dd></div><div><dt>Accuracy on answered questions</dt><dd>{r.accuracy == null ? '–' : r.accuracy + '%'}</dd></div>
      <div><dt>Marked as guess</dt><dd>{r.marks.guess || 0}{r.marks.guess ? `, ${r.marks.guess_correct || 0} correct` : ''}</dd></div><div><dt>Marked for review</dt><dd>{r.marks.review || 0}</dd></div></dl>
    <h2>By subject, weakest first</h2>{r.subject.some((x: any) => x.total < 10) && <p className="quiet">Subjects with fewer than 10 questions are only a rough guide.</p>}<T rows={r.subject} name="Subject" />
    <h2>By section</h2><T rows={r.section} name="Section" /><h2>By question type</h2><T rows={r.type} name="Type" />{r.topic.length > 0 && <><h2>By topic</h2><T rows={r.topic} name="Topic" /></>}
    <h2>Changed answers</h2><p>{c.questions_changed ? `You changed ${c.questions_changed} ${c.questions_changed === 1 ? 'question' : 'questions'}: ` + [['incorrect_to_correct', 'wrong to correct'], ['correct_to_incorrect', 'correct to wrong'], ['incorrect_to_incorrect', 'wrong to another wrong option']].filter(([k]) => c[k]).map(([k, l]) => `${c[k]} ${l}`).join(', ') + '.' : 'No answers were changed.'}</p></>
}
