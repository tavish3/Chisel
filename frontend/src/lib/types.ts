export interface User {
  id: string;
  email: string;
  display_name: string;
  is_demo: boolean;
}

export interface RegisterRequest {
  email: string;
  password: string;
  display_name: string;
}

export interface LoginRequest {
  email: string;
  password: string;
}

export interface HealthResponse {
  status: string;
  db: string;
}

export type Modality = "voice" | "text";
export type EvalMode = "exam" | "coach";
export type RoundType = "behavioral" | "technical" | "case_study" | "hr_culture";
export type PersonaType =
  | "friendly_peer"
  | "skeptical_hiring_manager"
  | "startup_founder"
  | "bar_raiser";
export type CompanyStyleType =
  | "none"
  | "faang_lp"
  | "scrappy_startup"
  | "consulting_case"
  | "enterprise";
export type CandidateLevel =
  | "fresher"
  | "junior"
  | "mid"
  | "senior"
  | "lead"
  | "career_switcher";
export type TargetLevel = "intern" | "junior" | "mid" | "senior" | "lead";
export type LengthPreset = "sprint_10m" | "standard_30m" | "full_45m";
export type SessionStatus =
  | "setup"
  | "in_progress"
  | "paused"
  | "evaluating"
  | "completed"
  | "partial"
  | "failed";
export type InterviewPhase = "warmup" | "core" | "closing" | "finished";
export type TurnActionType = "answer" | "hint" | "rephrase" | "end_early";

export interface PresetItem {
  id: string;
  name: string;
  description: string;
  round_type: RoundType;
  target_level: TargetLevel;
  persona: PersonaType;
  company_style: CompanyStyleType;
  default_role: string;
  topic: string;
}

export interface PersonaOption {
  id: PersonaType;
  label: string;
  description: string;
  voice_name: string;
  style: string;
}

export interface CompanyStyleOption {
  id: CompanyStyleType;
  label: string;
  description: string;
}

export interface RoundConfig {
  id: RoundType;
  label: string;
  conciseness_window_sec: number;
  rubric_pillars: string[];
}

export interface LengthPresetConfig {
  id: LengthPreset;
  label: string;
  question_count: number;
  default_warmup: boolean;
}

export interface PresetsResponse {
  presets: PresetItem[];
  personas: PersonaOption[];
  company_styles: CompanyStyleOption[];
  round_types: RoundConfig[];
  length_presets: LengthPresetConfig[];
  candidate_levels: CandidateLevel[];
  target_levels: TargetLevel[];
}

export interface ParsedResumeJson {
  skills: string[];
  projects: string[];
  years_exp: number;
  summary: string;
}

export interface ResumeItem {
  id: string;
  filename: string;
  detected_level: CandidateLevel;
  parsed_json: ParsedResumeJson;
  created_at: string;
}

export interface SessionCreatePayload {
  modality: Modality;
  eval_mode: EvalMode;
  round_type: RoundType;
  persona: PersonaType;
  company_style: CompanyStyleType;
  candidate_level: CandidateLevel;
  target_level: TargetLevel;
  adaptive_difficulty: boolean;
  length_preset: LengthPreset;
  time_limit_sec: 60 | 90 | 120 | 180 | null;
  think_time_sec: number;
  warmup_enabled: boolean;
  preset_id?: string | null;
  topic?: string | null;
  jd_text?: string | null;
  custom_description?: string | null;
  resume_id?: string | null;
}

export interface SessionCreatedResponse {
  session_id: string;
  title: string;
  target_role: string;
  status: SessionStatus;
}

export interface SessionSummary {
  id: string;
  parent_session_id: string | null;
  retake_type: string | null;
  preset_id: string | null;
  target_role: string;
  title: string;
  status: SessionStatus;
  modality: Modality;
  eval_mode: EvalMode;
  round_type: RoundType;
  persona: PersonaType;
  company_style: CompanyStyleType;
  candidate_level: CandidateLevel;
  target_level: TargetLevel;
  length_preset: LengthPreset | null;
  attempted_core_questions: number;
  overall_score: number | null;
  letter_grade: string | null;
  created_at: string;
  completed_at: string | null;
}

export interface SessionListResponse {
  items: SessionSummary[];
  total: number;
}

export interface QuestionPlanItem {
  index: number;
  question: string;
  competency: string;
  target_depth: number;
}

export interface SessionTurnItem {
  id: string;
  turn_index: number;
  phase: InterviewPhase;
  question_index: number;
  speaker: "interviewer" | "candidate";
  action_type: string;
  transcript: string;
  word_timestamps: Array<{ word: string; start_ms: number; end_ms: number }> | null;
  audio_path: string | null;
  duration_sec: number | null;
  scratchpad_snapshot: string | null;
  timed_out: boolean;
  clarification_quality: "smart" | "neutral" | null;
  coach_feedback: string | null;
  created_at: string;
}

export interface SessionDetailResponse {
  id: string;
  parent_session_id: string | null;
  retake_type: string | null;
  preset_id: string | null;
  target_role: string;
  title: string;
  status: SessionStatus;
  modality: Modality;
  eval_mode: EvalMode;
  round_type: RoundType;
  persona: PersonaType;
  company_style: CompanyStyleType;
  candidate_level: CandidateLevel;
  target_level: TargetLevel;
  stretch_role_coaching: boolean;
  adaptive_difficulty: boolean;
  current_difficulty_level: number;
  current_phase: InterviewPhase;
  current_question_index: number;
  length_preset: LengthPreset | null;
  time_limit_sec: number | null;
  think_time_sec: number;
  warmup_enabled: boolean;
  topic: string | null;
  jd_text: string | null;
  custom_description: string | null;
  resume_id: string | null;
  context_brief: Record<string, unknown> | null;
  question_plan: QuestionPlanItem[] | null;
  attempted_core_questions: number;
  hints_used_count: number;
  overall_score: number | null;
  letter_grade: string | null;
  created_at: string;
  evaluating_started_at: string | null;
  completed_at: string | null;
  turns: SessionTurnItem[];
  report: SessionReportData | null;
}

export interface PillarScore {
  pillar: string;
  score: number;
  rationale: string;
}

export interface QuestionEvaluation {
  question_index: number;
  question_text: string;
  score: number;
  evidence_quote: string;
  whats_good: string;
  whats_missing: string;
  how_to_improve: string;
  confidence: "high" | "medium" | "low";
  confidence_reason: string;
  timed_out: boolean;
  timeout_diagnosis: string | null;
  own_voice_rewrite: string;
}

export interface AreaOfImprovement {
  area: string;
  priority: "high" | "medium" | "low";
  actionable_tip: string;
}

export interface AnnotatedSegment {
  turn_index: number;
  text: string;
  start_ms: number | null;
  end_ms: number | null;
  label: "strong" | "vague" | "missed" | "neutral";
  tooltip_note: string | null;
}

export interface RedFlagItem {
  category:
    | "badmouthing_employer"
    | "no_ownership"
    | "dodged_question"
    | "missing_metrics"
    | "overclaiming";
  severity: "warning" | "critical";
  evidence_quote: string;
  explanation: string;
}

export interface ClosingQuestionsGrade {
  score: number;
  feedback: string;
}

export interface VoiceDeliveryMetrics {
  average_wpm: number;
  pace_assessment: "dragging" | "optimal" | "rushing";
  total_filler_count: number;
  fillers_per_minute: number;
  filler_breakdown: Record<string, number>;
  long_silences: Array<Record<string, unknown>>;
  rambling_turn_indices: number[];
  summary: string;
}

export interface RetakeComparison {
  parent_session_id: string;
  retake_type: "polish" | "transfer" | "micro_drill";
  score_delta: number;
  pillar_deltas: Record<string, number>;
  improvements_verified: string[];
  remaining_gaps: string[];
  verdict: string;
}

export interface SessionReportData {
  id: string;
  session_id: string;
  rubric_scores: PillarScore[];
  question_evaluations: QuestionEvaluation[];
  annotated_transcript: AnnotatedSegment[];
  red_flags: RedFlagItem[];
  areas_of_improvement: AreaOfImprovement[];
  voice_delivery_metrics: VoiceDeliveryMetrics | null;
  closing_questions_grade: ClosingQuestionsGrade | null;
  retake_comparison: RetakeComparison | null;
  created_at: string;
}

export interface EvaluationProgressEvent {
  step:
    | "audio_delivery"
    | "rubric_grading"
    | "rewrites"
    | "annotations"
    | "red_flags"
    | "retake_diff"
    | "synthesizing";
  percent: number;
  message: string;
}

export interface EvaluationCompleteEvent {
  session_id: string;
  overall_score: number;
  letter_grade: string;
}

export interface EvaluationErrorEvent {
  message: string;
}

export interface ResumeSessionResponse {
  status: SessionStatus;
  last_interviewer_turn: {
    turn_index: number;
    phase: InterviewPhase;
    question_index: number;
    action_type: string;
    transcript: string;
  } | null;
}

export interface SseTranscriptEvent {
  turn_index: number;
  text: string;
}

export interface SseCoachFeedbackEvent {
  feedback: string;
}

export interface SseInterviewerTextEvent {
  turn_index: number;
  text: string;
  phase: InterviewPhase;
  question_index: number;
  is_probe: boolean;
}

export interface SseSessionEndedEvent {
  status: "evaluating" | "partial";
  has_report: boolean;
}

export interface SseTtsAudioEvent {
  audio_base64: string;
  mime_type: string;
}

export interface SseTtsFallbackEvent {
  reason: string;
  enable_captions: boolean;
}

export interface SseDoneEvent {
  current_phase: InterviewPhase;
  current_question_index: number;
  difficulty_level: number;
}

export type RetakeType = "polish" | "transfer" | "micro_drill";
export type TrendDirection = "insufficient_data" | "improving" | "stable" | "declining";

export interface RetakeCreatePayload {
  retake_type: RetakeType;
  question_indices?: number[];
}

export interface SessionListParams {
  role?: string;
  round_type?: RoundType | "";
  modality?: Modality | "";
  eval_mode?: EvalMode | "";
  status?: SessionStatus | "";
  date_from?: string;
  date_to?: string;
  page?: number;
  limit?: number;
}

export interface TrendPoint {
  date: string;
  session_id: string;
  round_type: RoundType;
  overall_score: number;
  pillar_scores: Record<string, number> | null;
  wpm: number | null;
  fillers_per_min: number | null;
}

export interface TrendsResponse {
  points: TrendPoint[];
}

export interface ReadinessResponse {
  readiness_score: number | null;
  exam_session_count: number;
  trend_direction: TrendDirection;
}

export interface ChecklistItem {
  id: string;
  source_session_id: string | null;
  target_role: string;
  topic: string;
  action_item: string;
  is_completed: boolean;
  created_at: string;
}

export interface StoryBankEntry {
  id: string;
  source_turn_id: string | null;
  title: string;
  situation: string;
  task: string;
  action: string;
  result: string;
  tags: string[];
  created_at: string;
  updated_at: string;
}

export interface StoryCreatePayload {
  source_turn_id?: string;
  title?: string;
  situation?: string;
  task?: string;
  action?: string;
  result?: string;
  tags?: string[];
}

export interface StoryUpdatePayload {
  title?: string;
  situation?: string;
  task?: string;
  action?: string;
  result?: string;
  tags?: string[];
}
