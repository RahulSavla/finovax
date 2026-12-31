import { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, XCircle, AlertCircle, Shield, Calendar, ShieldCheck } from 'lucide-react'
import { getPendingApprovals, approveFinding } from '@/api/workflows'
import { actionApproval } from '@/api/approvals'
import { Link, useSearchParams } from 'react-router-dom'

type Decision = 'APPROVED' | 'REJECTED' | 'NEEDS_REVISION'
type Finding = Awaited<ReturnType<typeof getPendingApprovals>>[number]
import { formatDate, extractApiError } from '@/utils/format'
import { severityClass, severityLabel } from '@/utils/severity'
import { cn } from '@/utils/cn'

export function ApprovalsPage() {
  const queryClient = useQueryClient()
  const [toast, setToast] = useState<{ type: 'success' | 'error'; msg: string } | null>(null)
  
  const showToast = (type: 'success' | 'error', msg: string) => {
    setToast({ type, msg })
    setTimeout(() => setToast(null), 4000)
  }

  const [params] = useSearchParams()
  const workflow = params.get("workflow")
  const { data: allFindings, isLoading, error } = useQuery({
    queryKey: ['approvals'],
    queryFn: getPendingApprovals,
    refetchOnMount: 'always',
  })

  const findings = workflow ? allFindings?.filter(f => f.workflow_id === workflow) : allFindings
  const [notes, setNotes] = useState<Record<string, string>>({})
  const mutation = useMutation({
    mutationFn: async ({ finding, action }: { finding: Finding; action: Decision }) => {
      const feedback = notes[finding.id]?.trim()
      if (finding.approval_id) {
        await actionApproval(finding.approval_id, { action, reviewer_notes: feedback })
      } else {
        if (action === 'NEEDS_REVISION') throw new Error('No approval record is linked to this finding.')
        await approveFinding(finding.id, action === 'APPROVED', feedback)
      }
    },
    onSuccess: () => showToast('success', 'Review decision saved.'),
    onSettled: () => queryClient.invalidateQueries(),
    onError: (err) => showToast('error', extractApiError(err)),
  })

  return (
    <div className="p-6 lg:p-8 max-w-5xl mx-auto space-y-6">
      {toast && (
        <div
          className={cn(
            'fixed top-6 right-6 z-50 flex items-center gap-3 px-4 py-3 rounded-lg shadow-elevated text-sm font-medium animate-slide-right',
            toast.type === 'success'
              ? 'bg-emerald-500/10 border border-emerald-500/20 text-emerald-400'
              : 'bg-negative/10 border border-negative/20 text-negative'
          )}
        >
          {toast.type === 'success' ? <CheckCircle2 className="w-[18px] h-[18px]" /> : <AlertCircle className="w-[18px] h-[18px]" />}
          {toast.msg}
        </div>
      )}

      <div className="page-header animate-fade-in mb-8">
        <div>
          <h2 className="page-title">Approval Center</h2>
          <p className="page-subtitle">Approve every finding to generate a report. Rejecting or requesting revision withholds the report for that run.</p>
        </div>
        <div className="hidden sm:flex items-center gap-2 px-3 py-1.5 rounded-lg bg-surface border border-white/[0.05]">
          <Shield className="w-4 h-4 text-accent-emerald" />
          <span className="text-[11px] font-semibold uppercase tracking-wider text-fv-primary">Human-in-the-Loop</span>
        </div>
      </div>

      {workflow && <div className="text-sm text-fv-muted">
        Reviewing workflow {workflow.slice(0,8)} · <Link className="text-accent-cyan" to="/approvals">Show all workflows</Link> · <Link className="text-accent-cyan" to={`/workflows/${workflow}`}>View workflow status</Link>
      </div>}
      {isLoading ? (
        <div className="space-y-4">
          {Array.from({ length: 3 }).map((_, i) => (
            <div key={i} className="skeleton h-48 w-full" />
          ))}
        </div>
      ) : error ? (
        <div className="flex items-center gap-2 p-4 rounded-lg bg-negative/10 border border-negative/20 text-negative text-sm">
          <AlertCircle className="w-5 h-5" />
          System error: Unable to retrieve approval queue.
        </div>
      ) : findings?.length === 0 ? (
        <div className="flex flex-col items-center justify-center py-24 text-center rounded-xl border border-dashed border-white/10 bg-surface/30">
          <div className="w-16 h-16 rounded-2xl bg-surface border border-white/5 flex items-center justify-center mb-5 shadow-sm">
            <ShieldCheck className="w-8 h-8 text-emerald-400" />
          </div>
          <p className="text-[15px] font-medium text-fv-primary">Queue is Empty</p>
          <p className="text-[13px] text-fv-muted mt-1 max-w-sm leading-relaxed">
            No pending findings in this view.
          </p>
        </div>
      ) : (
        <div className="grid gap-6 animate-fade-up delay-100">
          {findings?.map((finding) => (
            <div key={finding.id} className="card overflow-hidden">
              <div className="px-6 py-4 border-b border-white/[0.05] bg-surface/80 flex items-start justify-between gap-4">
                <div>
                  <div className="flex items-center gap-3 mb-1">
                    <span className={cn('badge uppercase px-2 py-0.5 text-[10px]', severityClass[finding.severity.toLowerCase()])}>
                      {severityLabel[finding.severity.toLowerCase()]} Risk
                    </span>
                    <span className="text-[11px] font-mono text-fv-muted flex items-center gap-1">
                      <Calendar className="w-3 h-3" /> {formatDate(finding.created_at)}
                    </span>
                  </div>
                  <div className="mt-2 text-xs text-accent-cyan capitalize">
                    {finding.finding_type} · {finding.groundedness?.replace(/_/g, ' ').toLowerCase() || 'Awaiting verification'}
                  </div>
                  <h3 className="text-[15px] font-bold text-fv-primary tracking-tight mt-2">{finding.title}</h3>
                </div>
                <div className="text-xs text-fv-muted">
                  Confidence
                  <div className="text-right font-mono text-accent-cyan">
                    {finding.confidence == null ? '—' : Math.round(finding.confidence * 100) + '%'}
                  </div>
                </div>
              </div>
              
              <div className="p-6">
                <p className="text-[13px] text-fv-secondary leading-relaxed whitespace-pre-wrap mb-6">
                  {finding.description}
                </p>
                
                {finding.ratios && <div className="space-y-3 text-sm">
                  {Object.entries(finding.ratios).map(([name, metric]) => (
                    <div key={name} className="border-b border-white/10 pb-2">
                      <div className="flex justify-between gap-4">
                        <span className="capitalize">{name.replace(/_/g, ' ')}</span>
                        <strong>{metric.value_rounded == null ? 'N/A' : metric.value_rounded.toFixed(4) + (metric.unit === '%' ? '%' : 'x')}</strong>
                      </div>
                      <p className="text-xs text-fv-secondary">{metric.formula}</p>
                      <p className="text-xs text-fv-muted">{metric.error || metric.missing?.join(', ') ||
                        Object.entries(metric.inputs ?? {}).map(([key, value]) => key.replace(/_/g, ' ') + ' ' + value.toLocaleString()).join(' · ')}</p>
                    </div>
                  ))}
                </div>}
                {finding.citations && finding.citations.length > 0 && (
                  <div className="mb-6">
                    <span className="text-[10px] font-semibold uppercase tracking-wider text-fv-faint block mb-2">Sourced From</span>
                    <div className="flex flex-wrap gap-2">
                      {Array.from(new Set(finding.citations)).map((cite: string) => (
                        <span key={cite} className="inline-flex items-center gap-1 text-[11px] font-medium px-2.5 py-1 rounded-md bg-white/[0.03] text-fv-secondary border border-white/[0.05]">
                          {cite}
                        </span>
                      ))}
                    </div>
                  </div>
                )}

                <label className="block text-xs text-fv-muted mb-4">
                  Reviewer notes
                  <textarea className="block w-full mt-2 rounded-lg bg-surface border border-white/10 p-3 text-sm text-fv-primary"
                    value={notes[finding.id] ?? ''} rows={2}
                    onChange={e => setNotes({ ...notes, [finding.id]: e.target.value })} />
                </label>
                <div className="flex flex-wrap gap-3 items-center">
                  <Link className="text-xs text-accent-cyan mr-auto" to={'/workflows/' + finding.workflow_id}>
                    Workflow {finding.workflow_id.slice(0,8)}
                  </Link>
                  <button className="btn-danger py-2" disabled={mutation.isPending}
                    onClick={() => mutation.mutate({ finding, action: 'REJECTED' })}>
                    <XCircle className="w-4 h-4" /> Reject
                  </button>
                  <button className="btn-secondary py-2" disabled={mutation.isPending || !finding.approval_id}
                    title={finding.approval_id ? undefined : 'Requires a linked approval record'}
                    onClick={() => mutation.mutate({ finding, action: 'NEEDS_REVISION' })}>
                    Request revision
                  </button>
                  <button className="btn-primary py-2" disabled={mutation.isPending}
                    onClick={() => mutation.mutate({ finding, action: 'APPROVED' })}>
                    <CheckCircle2 className="w-4 h-4" /> Approve
                  </button>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
