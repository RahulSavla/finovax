import apiClient from './client'
import type { WorkflowStartRequest, WorkflowResponse, WorkflowPreviewResponse } from '@/types/api'

export async function previewWorkflowData(
  documentIds: string[],
  periodLabels?: string[]
): Promise<WorkflowPreviewResponse> {
  const params = new URLSearchParams()
  documentIds.forEach((id) => params.append('document_ids', id))
  if (periodLabels && periodLabels.length > 0) {
    periodLabels.forEach((p) => params.append('period_labels', p))
  }
  const res = await apiClient.get<WorkflowPreviewResponse>(`/api/workflows/preview?${params.toString()}`)
  return res.data
}

export async function startWorkflow(data: WorkflowStartRequest & { progress_id?: string }): Promise<WorkflowResponse> {
  const res = await apiClient.post<WorkflowResponse>('/api/workflows/start', data)
  return res.data
}

export async function getWorkflow(id: string): Promise<WorkflowResponse> {
  const res = await apiClient.get<WorkflowResponse>(`/api/workflows/${id}`)
  return res.data
}

interface PendingFinding {
  ratios?: Record<string, { formula: string; unit: string; value_rounded: number | null; error?: string; missing?: string[]; inputs?: Record<string, number> }>

  finding_type: string
  groundedness: string | null
  id: string
  approval_id: string | null
  workflow_id: string
  severity: string
  title: string
  description: string
  citations: string[]
  created_at: string
  confidence: number | null
}

export async function getPendingApprovals(): Promise<PendingFinding[]> {
  const res = await apiClient.get<PendingFinding[]>('/api/workflows/approvals')
  return res.data
}

export async function approveFinding(id: string, approved: boolean, feedback?: string): Promise<void> {
  await apiClient.post(`/api/workflows/approvals/${id}`, { approved, feedback })
}
