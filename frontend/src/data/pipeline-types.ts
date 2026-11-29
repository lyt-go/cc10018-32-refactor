/** 赤潮复查与两路分析共享轮次的类型，与后端返回结构一致。 */

export type NutrientEvidenceReading = {
  record_id: number | null
  station?: string
  raw?: Record<string, unknown>
  readings?: Record<string, number>
  thresholds: Record<string, number>
  exceeded: Record<string, boolean>
  exceeded_any: boolean
  eutrophication_risk?: string
  health_deduction?: number
  report_issues?: string[]
}

export type RoundMeta = {
  round_id: string
  requested_round_id: string | null
  round_reused: boolean
  round_mismatch: boolean
  captured_at: string
  consumers: string[]
}

export type RedTideReview = {
  review_id: string
  alert_id: number
  area: string
  request_id: string | null
  reviewer: string | null
  round_id: string | null
  requested_round_id: string | null
  round_reused: boolean
  round_mismatch: boolean
  red_tide_event_id: number
  red_tide_status: string
  red_tide_active: boolean
  status: string
  accepted: boolean
  resample_claimed: boolean
  resample_required: boolean
  resample_eligible: boolean
  requires_reverification: boolean
  assigned_team: string | null
  claimed_team: string | null
  current_team: string | null
  message: string
  can_resume: boolean
  thresholds?: Record<string, number>
  readings?: NutrientEvidenceReading[]
  evidence?: Record<string, unknown>
  divergence?: {
    record_id: number
    reason: string
    captured: Record<string, unknown>
    current: Record<string, unknown> | null
  }[]
  created_at: string
  updated_at: string
}

export type ReviewActionResult = {
  ok: boolean
  message: string
  review: RedTideReview | null
  already_handled?: boolean
  handled?: boolean
}

export type RedTideAnalysisResult = {
  station: string
  chain: Record<string, unknown>[]
  alerts: string[]
  alert_count: number
  summary_severity: string
  total_modules_analyzed: number
  round_id: string
  round_reused: boolean
  round_mismatch: boolean
  nutrient_round?: Record<string, unknown>
  red_tide_analysis?: Record<string, unknown>
}

export type StationHealthResult = RoundMeta & {
  station: string
  scores: Record<string, number>
  overall_health: number
  status: string
  red_tide_active: boolean
  red_tide_event_id?: number | null
  red_tide_event_ids?: number[]
}
