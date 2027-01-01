import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api, mins, when } from './api'
import { Bar, Note, Report, ReviewList, useAct, useLoad, Wait } from './ui'
export function Home({ me }: any) {
  const { data, error, reload } = useLoad<any[]>('/me/tests')
  if (!data) return <main className="page"><Wait error={error} retry={reload} /></main>
  const G = [['in_progress', 'In progress'], ['available', 'Ready to take'], ['upcoming', 'Coming up'], ['completed', 'Completed'], ['closed', 'Closed']]
  return <main className="page"><h1>Your tests</h1>{!data.length && <p>{me.role === 'admin' ? 'No tests are assigned to you. Schedule one under Tests and tick your own name to take it.' : 'No tests are assigned to you yet. They appear here when your administrator schedules one.'}</p>}
    {G.map(([k, l]) => { const ts = data.filter(t => t.state === k); return ts.length > 0 && <section key={k}><h2>{l}</h2>{ts.map(t => <article className="line" key={t.id}><div><h3>{t.title}</h3><p className="quiet">{t.exam}, {t.questions} questions, {mins(t.minutes)}{k === 'upcoming' ? `. Opens ${when(t.opens_at)}` : k === 'available' ? `. Open until ${when(t.closes_at)}` : ''}</p>
      {t.attempts.map((a: any) => <p key={a.id}><Link to={`/result/${a.id}`}>Attempt {a.number}</Link>: {a.released ? `${a.score} out of ${a.max_score}` : 'result not released yet'}</p>)}</div>
      {k === 'in_progress' ? <Link className="btn main" to={`/exam/${t.live_attempt}`}>Continue exam</Link> : k === 'available' ? <Link className="btn main" to={`/test/${t.id}`}>{t.attempts.length ? 'Take it again' : 'Read instructions'}</Link> : null}</article>)}</section> })}</main>
}
export function Instructions() {
  const { id } = useParams(), { data, error } = useLoad<any[]>('/me/tests'), [ok, setOk] = useState(false), nav = useNavigate(), { run, busy, note } = useAct()
  const t = data?.find(x => x.id === +id!)
  if (!t) return <main className="page narrow"><Wait error={error || (data ? 'This test isn\'t available.' : '')} /></main>
  const brk = t.parts.find((p: any) => p.break_after)?.break_after
  return <main className="page narrow"><h1>{t.title}</h1><p>{t.questions} questions in {mins(t.minutes)}{brk ? `, plus a break of up to ${mins(brk)}` : ''}.</p>
    <table><thead><tr><th>Section</th><th>Questions</th><th>Time</th></tr></thead><tbody>{t.parts.flatMap((p: any) => p.sections.map((s: any) => <tr key={p.name + s.name}><td>{p.name}: {s.name}</td><td>{s.questions}</td><td>{s.minutes} min</td></tr>))}</tbody></table>
    <h2>Marking</h2><p>{t.mark_correct} {t.mark_correct === 1 ? 'mark' : 'marks'} for a correct answer. {t.mark_wrong ? `${Math.abs(+t.mark_wrong.toFixed(2))} taken off for a wrong one.` : 'Nothing is taken off for a wrong answer.'}{t.pass_marks ? ` The pass mark is ${t.pass_marks}.` : ''}</p>
    <h2>Sections and timer</h2><ul><li>{t.strict_timing ? 'Each section stays open until its time runs out, as in the real exam. The next one then opens by itself.' : 'You can finish a section early and move on.'}</li><li>Once a section closes, you can't go back to it.</li><li>Within a section, move between questions freely.</li></ul>
    <h2>If you lose your connection</h2><ul><li>The timer is kept on the server. It keeps running if you refresh, sign out, lose internet or close the browser.</li><li>Sign in again on any device to carry on from where you were.</li><li>Answers made offline are kept on this device and sent when you reconnect. If the section has closed by then, they can't be counted.</li><li>When the time ends, the exam submits itself.</li></ul>
    <label className="check"><input type="checkbox" checked={ok} onChange={e => setOk(e.target.checked)} />I've read the instructions and I'm ready to start.</label>{note}
    <button className="main" disabled={!ok || !!busy} onClick={async () => { const r = await run('s', () => api(`/me/tests/${id}/start`, {})); if (r) nav(`/exam/${r.attempt_id}`) }}>{busy ? 'Starting…' : 'Start exam'}</button></main>
}
export const Done = () => { const { id } = useParams(); return <main className="page narrow"><h1>Exam submitted</h1><p>Your answers are saved and can't be changed now.</p><div className="row"><Link className="btn main" to={`/result/${id}`}>See result</Link><Link className="btn" to="/">Back to your tests</Link></div></main> }
export function Result() {
  const { id } = useParams(), { data: d, error, reload } = useLoad(`/me/attempts/${id}/result`), [tab, setTab] = useState('r')
  if (!d) return <main className="page"><Wait error={error} retry={reload} /></main>
  return <main className="page"><h1>{d.title}</h1><p className="quiet">Attempt {d.number}, submitted {when(d.submitted_at)}</p>{!d.released ? <Note ok>Your result hasn't been released yet. It will appear here when your administrator releases it.</Note> : <>
    {d.review && <div className="tabs" role="group"><button aria-pressed={tab === 'r'} onClick={() => setTab('r')}>Result</button><button aria-pressed={tab === 'q'} onClick={() => setTab('q')}>Answers and explanations</button></div>}
    {tab === 'q' ? <ReviewList items={d.review} base={`/me/attempts/${id}/media`} /> : <><Report r={d.report} />{d.trend.length > 1 && <><h2>Your tests over time</h2><table><tbody>{d.trend.map((t: any, i: number) => <tr key={i}><td>{t.title}, attempt {t.number}</td><td>{t.percent}%</td><td><Bar v={t.percent} label={t.percent + '%'} /></td></tr>)}</tbody></table></>}</>}</>}</main>
}
