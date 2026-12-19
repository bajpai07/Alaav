// Evidence panel: renders the REAL result files in eval/results/ (bundled at build time). Nothing here is typed in by
// hand except the labels; every number is read from the JSON. If a file or test is missing, the card says so.
interface TestRow { test: string; outcome: string; duration_s?: number; evidence?: Record<string, unknown> }
interface RunFile {
  started_utc: string; finished_utc: string; table: string; region: string
  exit_status: number; counts: { passed: number; failed: number }
  table_state: { items_left_after_run: number }
  results: TestRow[]
}
interface SmokeFile { checks?: unknown; log?: unknown }

const files = import.meta.glob('../../eval/results/*.json', { eager: true, import: 'default' }) as Record<string, unknown>
const run = files['../../eval/results/test-run-latest.json'] as RunFile | undefined
interface RerunFile { note: string; rerun_total: { passed: number; not_passed: number }; tests: { test: string; first_run_outcome: string; first_run_cause: string; rerun_alone: string }[] }
const rerun = files['../../eval/results/test-rerun-ssl-flake.json'] as RerunFile | undefined
const smoke = files['../../eval/results/smoke-latest.json'] as (SmokeFile & Record<string, unknown>) | undefined

const find = (frag: string) => run?.results.find((r) => r.test.includes(frag))

function Card({ title, claim, row, children }: { title: string; claim: string; row?: TestRow; children?: React.ReactNode }) {
  const ok = row?.outcome === 'passed'
  return (
    <article className="rounded-2xl border border-line bg-panel p-4">
      <div className="flex items-start justify-between gap-2">
        <h3 className="font-semibold">{title}</h3>
        <span className={`shrink-0 rounded-full px-2 py-0.5 text-xs font-semibold ${!row ? 'bg-line text-mute' : ok ? 'bg-ok/15 text-ok' : 'bg-bad/15 text-bad'}`}>
          {!row ? 'no data' : row.outcome}
        </span>
      </div>
      <p className="mt-1 text-xs text-mute">{claim}</p>
      <div className="mt-3 text-sm">{row ? children : 'This test is not in the results file.'}</div>
      {row && <p className="mt-3 break-all text-[10px] text-mute">{row.test}</p>}
    </article>
  )
}
const Kv = ({ k, v }: { k: string; v: React.ReactNode }) => (
  <div className="flex justify-between gap-3 border-b border-line/60 py-1"><span className="text-mute">{k}</span><span className="font-mono">{v}</span></div>
)
const ev = (r?: TestRow) => (r?.evidence ?? {}) as Record<string, any> // eslint-disable-line @typescript-eslint/no-explicit-any

export default function Evidence() {
  if (!run) return <p className="text-mute">No eval/results/test-run-latest.json found. Run the full pytest suite to create it.</p>
  const conc = find('test_20_concurrent_holds_vs_5_beds')
  const idemSeq = find('test_same_idempotency_key_x10_sequential')
  const idemCon = find('test_same_idempotency_key_x10_concurrent')
  const stale = find('test_stale_expiry_cannot_release_confirmed_hold')
  const race = find('test_confirm_vs_expiry_race_exactly_one_wins')
  const cap = find('test_fourth_decline_escalates_case_inside_the_same_transaction')
  const failed = run.results.filter((r) => r.outcome === 'failed')
  const smokeChecks = smoke ? ((smoke.log ?? smoke.checks ?? smoke) as unknown) : null
  const checks = Array.isArray(smokeChecks) ? (smokeChecks as { check?: string; ok?: boolean }[]).filter((x) => x.check) : []
  return (
    <div className="space-y-5">
      <section className="rounded-2xl border border-line bg-panel p-4">
        <h2 className="text-lg font-bold">Last full backend test run</h2>
        <div className="mt-2 flex flex-wrap items-baseline gap-x-6 gap-y-1">
          <span className="text-3xl font-extrabold text-ok">{run.counts.passed} <span className="text-base font-semibold">passed</span></span>
          <span className={`text-3xl font-extrabold ${run.counts.failed ? 'text-bad' : 'text-mute'}`}>{run.counts.failed} <span className="text-base font-semibold">failed</span></span>
        </div>
        <p className="mt-2 text-xs text-mute">
          Real DynamoDB table <code>{run.table}</code> in {run.region}. Started {run.started_utc.replace('T', ' ').slice(0, 19)} UTC.
          Items left in the test table after the run: {run.table_state.items_left_after_run}. Integration, unit and concurrency tests included.
        </p>
        {failed.length > 0 && (
          <div className="mt-3 rounded-lg border border-bad/40 bg-bad/10 p-3 text-xs text-bad">
            <p className="font-semibold">This run was NOT clean: {failed.length} test{failed.length === 1 ? '' : 's'} failed or errored.</p>
            <ul className="mt-1 list-disc space-y-1 pl-5">
              {failed.map((f) => {
                const rr = rerun?.tests.find((t) => t.test === f.test)
                return (
                  <li key={f.test}><code>{f.test.split('::').slice(1).join('::')}</code>: {rr ? `${rr.first_run_outcome} in the first run (${rr.first_run_cause}); rerun alone: ${rr.rerun_alone}.` : 'no rerun recorded.'}</li>
                )
              })}
            </ul>
            {rerun && <p className="mt-2 text-slate-200">Rerun file: {rerun.rerun_total.passed} tests passed, {rerun.rerun_total.not_passed} did not. Both results are real; there is no single fully clean run.</p>}
          </div>
        )}
      </section>

      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        <Card title="Concurrency: 20 requests, 5 beds" claim="Exactly 5 may win; available never goes below 0." row={conc}>
          <Kv k="attempted" v={ev(conc).attempted} /><Kv k="beds" v={ev(conc).beds} />
          <Kv k="succeeded" v={<b className="text-ok">{ev(conc).succeeded}</b>} /><Kv k="rejected" v={ev(conc).rejected} />
          <Kv k="reject codes" v={(ev(conc).reject_codes ?? []).join(', ')} />
          <Kv k="had to retry on contention" v={ev(conc).requests_that_had_to_retry_on_contention} />
        </Card>
        <Card title="Idempotency: same request x10" claim="Repeats of one key create one hold, not ten." row={idemSeq}>
          <Kv k="sequential: requests → holds" v={`${ev(idemSeq).requests} → ${ev(idemSeq).holds}`} />
          <Kv k="concurrent: requests" v={ev(idemCon).requests} />
          <Kv k="concurrent: beds held" v={`${ev(idemCon).held} (one hold of 2)`} />
          <Kv k="concurrent test" v={idemCon?.outcome ?? 'no data'} />
        </Card>
        <Card title="Stale expiry cannot release a confirmed hold" claim="A late expiry event for an old version must do nothing." row={stale}>
          <Kv k="late expiry result" v={ev(stale).late_expiry_result} />
          <Kv k="reason" v={ev(stale).reason} />
          <Kv k="hold state after" v={<b className="text-ok">{ev(stale).hold_state}</b>} />
          <Kv k="beds occupied" v={ev(stale).occupied} />
        </Card>
        <Card title="Confirm vs expiry race" claim="When accept and expiry collide, exactly one wins." row={race}>
          <Kv k="rounds" v={ev(race).rounds} /><Kv k="confirmed" v={ev(race).CONFIRMED} /><Kv k="expired" v={ev(race).EXPIRED} />
        </Card>
        <Card title="Re-route cap enforced in the transaction" claim="The 4th decline escalates to a human inside the same write." row={cap}>
          <Kv k="(reroutes, case status) after each decline" v={JSON.stringify(ev(cap).reroutes_and_status_after_each_decline)} />
        </Card>
        <article className="rounded-2xl border border-line bg-panel p-4">
          <div className="flex items-start justify-between gap-2">
            <h3 className="font-semibold">Deployed smoke test</h3>
            <span className="rounded-full bg-line px-2 py-0.5 text-xs text-mute">{smoke ? 'file found' : 'no data'}</span>
          </div>
          <p className="mt-1 text-xs text-mute">Real API Gateway + Lambda + EventBridge Scheduler, run by scripts/smoke_test.py.</p>
          {smoke ? (
            <div className="mt-3 text-sm">
              <Kv k="checks recorded" v={checks.length} />
              <Kv k="passed" v={<b className="text-ok">{checks.filter((c) => c.ok).length}</b>} />
              <Kv k="failed" v={checks.filter((c) => !c.ok).length} />
            </div>
          ) : <p className="mt-3 text-sm">smoke-latest.json missing.</p>}
        </article>
        <article className="rounded-2xl border border-amber-dim bg-amber/5 p-4">
          <h3 className="font-semibold text-amber">Not measured yet</h3>
          <p className="mt-2 text-sm text-slate-200">
            Hindi/Hinglish extraction accuracy: no results file exists. Amazon Bedrock is not authorized for this AWS account yet,
            so no model numbers are shown rather than invented ones.
          </p>
        </article>
      </div>
    </div>
  )
}
