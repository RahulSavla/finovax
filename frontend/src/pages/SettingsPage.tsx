import { useAuthStore } from '@/store/authStore'
import { useQuery } from '@tanstack/react-query'
import apiClient from '@/api/client'

export function SettingsPage() {
  const user = useAuthStore(s => s.user)
  const health = useQuery({
    queryKey: ['health'],
    queryFn: async () => (await apiClient.get('/api/health')).data,
  })
  const details = [
    ['Analyst', user?.full_name || user?.username],
    ['Username', user?.username],
    ['Email', user?.email],
    ['API', health.isError ? 'Unavailable' : health.data?.status ?? 'Checking…'],
    ['AI interpretation', health.data?.model_configured ? 'Key configured' : 'No key configured'],
  ]
  return <section className="p-6 lg:p-8 max-w-3xl mx-auto space-y-6">
    <h2 className="page-title">Account and connection</h2>
    <dl className="card px-6 divide-y divide-white/10">
      {details.map(([label, value]) => <div key={label} className="py-5 flex justify-between flex-wrap gap-2 text-sm">
        <dt className="text-fv-muted">{label}</dt><dd className="break-all">{value}</dd>
      </div>)}
    </dl>
    <p className="text-sm text-fv-muted">Model and email settings are managed on the server.</p>
  </section>
}
