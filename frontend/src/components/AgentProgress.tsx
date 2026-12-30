export type Snapshot = Record<string, {
  status: string
  warning?: string
  provider?: string
  rules?: number
}>

export function AgentProgress({ stages }: { stages?: Snapshot }) {
  if (!stages || !Object.keys(stages).length) return null
  return <section aria-label="Agent progress" className="card p-4 space-y-3">
    <h3 className="text-sm font-semibold">Agent progress</h3>
    <div className="space-y-3" aria-live="polite">
      {Object.entries(stages).map(([name, stage]) => (
        <div key={name} className="text-xs border-t border-white/10 pt-2">
          <div className="flex flex-wrap justify-between gap-2">
            <span className="font-medium">{name}</span>
            <span className={stage.status === 'Running' || stage.status.startsWith('Checked')
              ? 'animate-pulse text-cyan-300' : stage.status === 'Finished'
              ? 'text-emerald-400' : stage.status === 'Failed' ? 'text-red-400' : 'text-fv-muted'}>
              {stage.status}
            </span>
          </div>
          {stage.provider && <div className="text-fv-muted mt-1">{stage.provider}</div>}
          {stage.rules != null && <div className="text-fv-muted mt-1">{stage.rules} ratio flags for review</div>}
          {stage.warning && <div className="text-amber-300 mt-1">{stage.warning}</div>}
        </div>
      ))}
    </div>
  </section>
}
