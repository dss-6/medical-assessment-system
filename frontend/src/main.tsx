import '@fontsource-variable/atkinson-hyperlegible-next'
import './style.css'
import { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter, Navigate, NavLink, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { api } from './api'
import { Field, useAct, Wait } from './ui'
import Exam from './Exam'
import { Done, Home, Instructions, Result } from './Candidate'
import * as A from './Admin'

const Shell = ({ title, children }: any) => <main className="door"><div className="omr" aria-hidden>{Array.from({ length: 40 }, (_, i) => <i key={i} className={[2, 5, 11, 12, 19, 22, 28, 33, 37].includes(i) ? 'on' : ''} />)}</div><h1>{title}</h1>{children}</main>
function SignIn({ done, setup }: any) {
  const { run, busy, note } = useAct(), [f, setF] = useState<any>({ email: '', password: '', name: '', code: '' })
  const I = (k: string, label: string, p: any, hint?: string) => <Field label={label} hint={hint}><input required value={f[k]} onChange={e => setF({ ...f, [k]: e.target.value })} {...p} /></Field>
  return <Shell title={setup ? 'Set up your exam site' : 'Sign in to your mock exams'}><form onSubmit={async e => { e.preventDefault(); const r = await run('s', () => api(setup ? '/auth/setup' : '/auth/login', f)); if (r) done(r) }}>{setup && <>{I('code', 'Setup code', { type: 'password', autoComplete: 'off' }, 'The SETUP_CODE value from your server settings')}{I('name', 'Your name', { autoComplete: 'name' })}</>}{I('email', 'Email', { type: 'email', autoComplete: 'username' })}{I('password', 'Password', { type: 'password', autoComplete: setup ? 'new-password' : 'current-password' }, setup ? 'At least 10 characters' : undefined)}{note}<button className="main" disabled={!!busy}>{busy ? 'Please wait…' : setup ? 'Create administrator account' : 'Sign in'}</button></form>{!setup && <p className="quiet">Forgot your password? Ask your administrator for a new link.</p>}</Shell>
}
function Invite({ done }: any) {
  const [token] = useState(() => location.hash.slice(1)), [who, setWho] = useState<any>(null), [pw, setPw] = useState(''), { run, busy, note } = useAct(), nav = useNavigate()
  useEffect(() => { run('c', () => api('/auth/invite/check', { token })).then(r => r && setWho(r)) }, [])
  return <Shell title={who ? `Welcome, ${who.name}` : 'Your invitation'}>{who && <form onSubmit={async e => { e.preventDefault(); const r = await run('a', () => api('/auth/invite/accept', { token, password: pw })); if (r) { done(r); nav('/', { replace: true }) } }}><p>Choose a password for {who.email}.</p><input type="hidden" autoComplete="username" value={who.email} readOnly /><Field label="Password" hint="At least 10 characters"><input type="password" autoComplete="new-password" required minLength={10} value={pw} onChange={e => setPw(e.target.value)} /></Field><button className="main" disabled={!!busy}>Save password and continue</button></form>}{note}</Shell>
}
function Password({ done, forced }: any) {
  const [a, setA] = useState(''), [b, setB] = useState(''), { run, busy, note } = useAct()
  return <Shell title={forced ? 'Choose your own password' : 'Change password'}><form onSubmit={async e => { e.preventDefault(); const r = await run('p', () => api('/auth/password', { current: a, new: b }), 'Password changed.'); if (r) { setA(''); setB(''); done(r) } }}><Field label={forced ? 'Temporary password' : 'Current password'}><input type="password" autoComplete="current-password" required value={a} onChange={e => setA(e.target.value)} /></Field><Field label="New password" hint="At least 10 characters"><input type="password" autoComplete="new-password" required minLength={10} value={b} onChange={e => setB(e.target.value)} /></Field>{note}<button className="main" disabled={!!busy}>Save password</button></form></Shell>
}
function App() {
  const [me, setMe] = useState<any>(undefined), [setup, setSetup] = useState(false), [err, setErr] = useState(''), loc = useLocation(), nav = useNavigate()
  const boot = async () => { setErr(''); try { setMe(await api('/auth/me')) } catch (e: any) { if (e.status === 401) { try { setSetup((await api('/auth/status')).needs_setup); setMe(null) } catch (x: any) { setErr(x.message) } } else setErr(e.message) } }
  useEffect(() => { boot(); const o = () => setMe(null); window.addEventListener('signed-out', o); return () => window.removeEventListener('signed-out', o) }, [])
  useEffect(() => { if (!loc.pathname.startsWith('/exam')) window.scrollTo(0, 0) }, [loc.pathname])
  if (loc.pathname === '/invite') return <Invite done={setMe} />
  if (me === undefined) return <main className="page narrow"><Wait error={err} retry={boot} /></main>
  if (!me) return <SignIn setup={setup} done={setMe} />
  if (me.must_change_password) return <Password forced done={setMe} />
  const admin = me.role === 'admin', exam = loc.pathname.startsWith('/exam/')
  const links = admin ? [['/', 'Overview'], ['/files', 'Files'], ['/questions', 'Questions'], ['/build', 'Build'], ['/papers', 'Papers'], ['/tests', 'Tests'], ['/people', 'People'], ['/take', 'Take a test'], ['/log', 'Log']] : [['/', 'Your tests']]
  return <>{!exam && <header className="top"><nav aria-label="Main">{links.map(([t, l]) => <NavLink key={t} to={t} end={t === '/'}>{l}</NavLink>)}</nav><div className="acct"><NavLink to="/password">{me.name}</NavLink><button onClick={async () => { await api('/auth/logout', {}).catch(() => { }); nav('/'); setMe(null) }}>Sign out</button></div></header>}
    <Routes>{admin ? <><Route path="/" element={<A.Dashboard />} /><Route path="/files" element={<A.Files />} /><Route path="/questions" element={<A.Questions />} /><Route path="/questions/:id" element={<A.QuestionPage />} /><Route path="/build" element={<A.Build />} /><Route path="/patterns/new" element={<A.NewPattern />} /><Route path="/papers" element={<A.Papers />} /><Route path="/papers/:id" element={<A.PaperPage />} /><Route path="/tests" element={<A.Tests me={me} />} /><Route path="/tests/:id" element={<A.TestPage />} /><Route path="/attempts/:id" element={<A.AttemptPage />} /><Route path="/people" element={<A.People />} /><Route path="/log" element={<A.Audit />} /><Route path="/take" element={<Home me={me} />} /></> : <Route path="/" element={<Home me={me} />} />}
      <Route path="/test/:id" element={<Instructions />} /><Route path="/exam/:id" element={<Exam />} /><Route path="/done/:id" element={<Done />} /><Route path="/result/:id" element={<Result />} /><Route path="/password" element={<Password done={setMe} />} /><Route path="*" element={<Navigate to="/" replace />} /></Routes></>
}
createRoot(document.getElementById('root')!).render(<BrowserRouter><App /></BrowserRouter>)
