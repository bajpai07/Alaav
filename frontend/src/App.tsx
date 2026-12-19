import { useEffect, useState } from 'react'
import CaseStatus from './CaseStatus'
import ReportForm from './ReportForm'
import ControlApp from './ControlApp'
import ShelterApp from './ShelterApp'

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

  return (
    <div className={`mx-auto min-h-screen pb-16 ${control ? 'max-w-[1500px]' : 'max-w-md'}`}>
      <div role="status" className="sticky top-0 z-20 border-b border-amber-dim bg-[#2a1d06] px-4 py-2 text-center text-xs font-semibold tracking-wide text-amber">
        Demo data: occupancy is SIMULATED
      </div>
      <div className="flex items-center justify-between px-4 pt-4">
        <span className="text-lg font-extrabold tracking-[.25em] text-amber">ALAAV</span>
        <nav className="flex gap-1 rounded-full border border-line bg-panel p-1 text-xs" aria-label="Role">
          <a href="#" className={`rounded-full px-3 py-1 ${!shelter && !control ? 'bg-amber font-semibold text-ink' : 'text-mute'}`}>Volunteer</a>
          <a href="#/shelter" className={`rounded-full px-3 py-1 ${shelter ? 'bg-amber font-semibold text-ink' : 'text-mute'}`}>Shelter</a>
          <a href="#/control" className={`rounded-full px-3 py-1 ${control ? 'bg-amber font-semibold text-ink' : 'text-mute'}`}>Control</a>
        </nav>
      </div>
      <main className="px-4 pt-4">
        {control ? <ControlApp /> : shelter ? <ShelterApp /> : caseId ? <CaseStatus key={caseId} caseId={caseId} onNew={fresh} /> : <ReportForm onCreated={open} />}
      </main>
      <footer className="px-4 pt-10 text-center text-[11px] leading-relaxed text-mute">
        Shelters are synthetic. Demo PINs are not production authentication. Not an emergency service: in danger, call 112.
      </footer>
    </div>
  )
}
