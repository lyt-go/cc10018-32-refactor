/** 两路分析与赤潮复查的前端请求封装。 */
import { fetchJson, request } from './client'
import type {
  RedTideAnalysisResult,
  RedTideReview,
  ReviewActionResult,
  StationHealthResult,
} from '@/data/pipeline-types'

/** 分析链与健康度共享的轮次；第二路中断重试时用同一个 roundId 续上。 */
export type AnalysisRound = {
  roundId: string
  createdAt: number
}

export async function fetchAnalysisChain(
  station: string,
  roundId?: string,
): Promise<RedTideAnalysisResult> {
  const query = new URLSearchParams({ station })
  if (roundId) query.set('round_id', roundId)
  return fetchJson<RedTideAnalysisResult>(`/api/pipeline/analysis-chain?${query.toString()}`)
}

export async function fetchStationHealth(
  station: string,
  roundId?: string,
): Promise<StationHealthResult> {
  const query = new URLSearchParams({ station })
  if (roundId) query.set('round_id', roundId)
  return fetchJson<StationHealthResult>(`/api/pipeline/station-health?${query.toString()}`)
}

export async function fetchNutrientEvidence(
  roundId: string,
): Promise<Record<string, unknown>> {
  return fetchJson<Record<string, unknown>>(
    `/api/pipeline/nutrient-evidence/${encodeURIComponent(roundId)}`,
  )
}

export async function initiateRedTideReview(
  alertId: number,
  payload: { roundId?: string | null; requestId: string; reviewer?: string; team?: string },
): Promise<ReviewActionResult> {
  const response = await request(`/api/red_tide_alert/${alertId}/reviews`, {
    method: 'POST',
    body: JSON.stringify({
      round_id: payload.roundId ?? null,
      request_id: payload.requestId,
      reviewer: payload.reviewer,
      team: payload.team,
    }),
  })
  return (await response.json()) as ReviewActionResult
}

export async function listRedTideReviews(alertId: number): Promise<RedTideReview[]> {
  const data = await fetchJson<{ items: RedTideReview[] }>(
    `/api/red_tide_alert/${alertId}/reviews`,
  )
  return data.items
}

export async function fetchRedTideReview(reviewId: string): Promise<RedTideReview> {
  return fetchJson<RedTideReview>(
    `/api/red_tide_alert/reviews/${encodeURIComponent(reviewId)}`,
  )
}

export async function resumeRedTideReview(
  reviewId: string,
  team?: string,
): Promise<ReviewActionResult> {
  const response = await request(
    `/api/red_tide_alert/reviews/${encodeURIComponent(reviewId)}/resume`,
    { method: 'POST', body: JSON.stringify({ team }) },
  )
  return (await response.json()) as ReviewActionResult
}
