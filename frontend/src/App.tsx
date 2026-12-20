import { useEffect, useState } from 'react'
import CaseStatus from './CaseStatus'
import ReportForm from './ReportForm'
import ControlApp from './ControlApp'
import ShelterApp from './ShelterApp'
import { Logo } from './ui'

const idFromHash = () => (location.hash.startsWith('#/case/') ? decodeURIComponent(location.hash.slice(7)) : null)
const isShelter = () => location.hash.startsWith('#/shelter')
const isControl = () => location.hash.startsWith('#/control')

export default function App() {
  const [caseId, setCaseId] = useState<string | null>(idFromHash)
  const [shelter, setShelter] = useState(isShelter)
  const [control, setControl] = useState(isControl)

  useEffect(() => {
    const f = () => { setCaseId(idFromHash()); setShelter(isShelter()); setControl(isControl()) }
    window.addEventListener('hashchange', f)
    return () => window.removeEventListener('hashchange', f)
  }, [])

  const open = (id: string) => { location.hash = `#/case/${encodeURIComponent(id)}` }
  const fresh = () => { location.hash = ''; setCaseId(null) }

  const tab = (on: boolean) =>
    `flex min-h-11 flex-1 items-center justify-center rounded-full px-4 text-sm font-semibold transition-colors sm:flex-none ${on ? 'bg-amber text-[#1b1200]' : 'text-mute hover:text-white'}`

  return (
    <div className="flex min-h-screen flex-col">
      <div role="status" className="sticky top-0 z-40 flex h-9 items-center justify-center gap-2 border-b border-amber-dim bg-[#2a1d06] px-4 text-center text-xs font-bold tracking-wide text-amber sm:text-[13px]">
        Demo data: occupancy is SIMULATED
      </div>

      <div className={`mx-auto w-full flex-1 px-4 sm:px-6 ${control ? 'max-w-[1760px]' : 'max-w-[1360px]'}`}>
        <header className="flex flex-wrap items-center justify-between gap-x-4 gap-y-3 pb-2 pt-4">
          <a href="#" className="flex min-h-11 items-center gap-3 rounded-lg no-underline" aria-label="ALAAV home">
            <Logo />
            <span>
              <span className="block text-lg font-extrabold leading-none tracking-[.22em] text-amber">ALAAV</span>
              <span className="mt-1 block text-xs leading-tight text-mute">The LLM proposes. Deterministic code decides.</span>
            </span>
          </a>
          <nav className="flex w-full gap-1 rounded-full border border-line bg-panel p-1 sm:w-auto" aria-label="Role">
            <a href="#" aria-current={!shelter && !control ? "page" : undefined} className={tab(!shelter && !control)}>Volunteer</a>
            <a href="#/shelter" aria-current={shelter ? "page" : undefined} className={tab(shelter)}>Shelter</a>
            <a href="#/control" aria-current={control ? "page" : undefined} className={tab(control)}>Control</a>
          </nav>
        </header>

        <main className="pt-4 pb-10 sm:pt-6">
          {control ? <ControlApp /> : shelter ? <ShelterApp /> : caseId ? <CaseStatus key={caseId} caseId={caseId} onNew={fresh} /> : <ReportForm onCreated={open} />}
        </main>
      </div>

      <footer className="border-t border-line-soft px-4 py-5 text-center text-xs leading-relaxed text-mute">
        Shelters are synthetic. Demo PINs are not production authentication. Not an emergency service: in danger, call 112.
      </footer>
    </div>
  )
}
