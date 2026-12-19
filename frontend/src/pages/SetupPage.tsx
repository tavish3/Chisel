import { useMutation, useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";

import { PageShell } from "../components/layout/PageShell";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "../components/ui/card";
import { Input } from "../components/ui/input";
import { Label } from "../components/ui/label";
import { cn } from "../components/ui/utils";
import { ApiError, presetsApi, resumesApi, sessionsApi } from "../lib/api";
import { unlockSharedAudioGesture } from "../lib/audio/audioPlayer";
import type {
  CandidateLevel,
  CompanyStyleType,
  EvalMode,
  LengthPreset,
  Modality,
  PersonaType,
  ResumeItem,
  RoundType,
  TargetLevel,
  User,
} from "../lib/types";

interface PageProps {
  user: User;
}

const CANDIDATE_RANK: Record<CandidateLevel, number> = {
  fresher: 1,
  career_switcher: 1,
  junior: 2,
  mid: 3,
  senior: 4,
  lead: 5,
};

const TARGET_RANK: Record<TargetLevel, number> = {
  intern: 1,
  junior: 2,
  mid: 3,
  senior: 4,
  lead: 5,
};

const LEVEL_LABELS: Record<string, string> = {
  fresher: "Fresher",
  career_switcher: "Career Switcher",
  intern: "Intern",
  junior: "Junior",
  mid: "Mid-Level",
  senior: "Senior",
  lead: "Lead / Staff",
};

export function SetupPage({ user }: PageProps) {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const presetParam = searchParams.get("preset");
  const topicParam = searchParams.get("topic");
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const draftResumeIdRef = useRef<string | null>(null);

  const { data: presetsData } = useQuery({
    queryKey: ["presets"],
    queryFn: presetsApi.list,
    staleTime: 5 * 60_000,
  });

  const [presetId, setPresetId] = useState<string | null>(presetParam);
  const [topic, setTopic] = useState(topicParam ?? "");
  const [jdText, setJdText] = useState("");
  const [customDescription, setCustomDescription] = useState("");
  const [uploadedResume, setUploadedResume] = useState<ResumeItem | null>(null);
  const [selectedResumeId, setSelectedResumeId] = useState<string | null>(null);

  const [modality, setModality] = useState<Modality>("text");
  const [evalMode, setEvalMode] = useState<EvalMode>("coach");
  const [roundType, setRoundType] = useState<RoundType>("technical");
  const [persona, setPersona] = useState<PersonaType>("friendly_peer");
  const [companyStyle, setCompanyStyle] = useState<CompanyStyleType>("none");
  const [candidateLevel, setCandidateLevel] = useState<CandidateLevel>("mid");
  const [targetLevel, setTargetLevel] = useState<TargetLevel>("mid");
  const [adaptiveDifficulty, setAdaptiveDifficulty] = useState(true);
  const [lengthPreset, setLengthPreset] = useState<LengthPreset>("standard_30m");
  const [warmupEnabled, setWarmupEnabled] = useState(true);
  const [warmupTouched, setWarmupTouched] = useState(false);
  const [timeLimitSec, setTimeLimitSec] = useState<60 | 90 | 120 | 180 | null>(120);
  const [thinkTimeSec, setThinkTimeSec] = useState(6);

  const [formError, setFormError] = useState<string | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const appliedPresetRef = useRef<string | null>(null);

  useEffect(() => {
    if (!presetsData || !presetParam || appliedPresetRef.current === presetParam) {
      return;
    }
    const found = presetsData.presets.find((p) => p.id === presetParam);
    if (found) {
      appliedPresetRef.current = presetParam;
      setPresetId(found.id);
      setRoundType(found.round_type);
      setTargetLevel(found.target_level);
      setPersona(found.persona);
      setCompanyStyle(found.company_style);
      if (!topicParam) {
        setTopic(found.topic);
      }
    }
  }, [presetsData, presetParam, topicParam]);

  useEffect(() => {
    draftResumeIdRef.current = null;
    setUploadedResume(null);
    setSelectedResumeId(null);
  }, [user.id]);

  const handleLengthChange = (nextLength: LengthPreset) => {
    setLengthPreset(nextLength);
    if (!warmupTouched) {
      setWarmupEnabled(nextLength !== "sprint_10m");
    }
  };

  const uploadMutation = useMutation({
    mutationFn: (file: File) => resumesApi.upload(file),
    onSuccess: (uploaded) => {
      setFormError(null);
      const prevId = draftResumeIdRef.current;
      draftResumeIdRef.current = uploaded.id;
      setUploadedResume(uploaded);
      setSelectedResumeId(uploaded.id);
      setCandidateLevel(uploaded.detected_level);
      if (prevId && prevId !== uploaded.id) {
        void resumesApi.remove(prevId).catch(() => {});
      }
    },
    onError: (err) => {
      setFormError(err instanceof ApiError ? err.message : "Failed to parse resume.");
    },
  });

  const deleteResumeMutation = useMutation({
    mutationFn: (resumeId: string) => resumesApi.remove(resumeId),
    onSettled: (_data, _err, deletedId) => {
      if (draftResumeIdRef.current === deletedId) {
        draftResumeIdRef.current = null;
      }
      if (uploadedResume?.id === deletedId) {
        setUploadedResume(null);
      }
      if (selectedResumeId === deletedId) {
        setSelectedResumeId(null);
      }
    },
  });

  const createSessionMutation = useMutation({
    mutationFn: sessionsApi.create,
    onSuccess: (created) => {
      draftResumeIdRef.current = null;
      navigate(`/session/${created.session_id}`);
    },
    onError: (err) => {
      setFormError(err instanceof ApiError ? err.message : "Could not create session.");
    },
  });

  const selectedResume =
    uploadedResume && uploadedResume.id === selectedResumeId ? uploadedResume : null;

  const selectedRoundConfig = useMemo(
    () => presetsData?.round_types.find((r) => r.id === roundType) ?? null,
    [presetsData, roundType],
  );

  const activePreset = useMemo(
    () => presetsData?.presets.find((p) => p.id === presetId) ?? null,
    [presetsData, presetId],
  );

  const hasAnyContext = Boolean(
    presetId ||
      topic.trim() ||
      jdText.trim() ||
      customDescription.trim() ||
      selectedResumeId,
  );

  const isStretchRole = CANDIDATE_RANK[candidateLevel] < TARGET_RANK[targetLevel];

  const handleFileSelected = (file: File | undefined) => {
    if (!file) return;
    setFormError(null);
    uploadMutation.mutate(file);
  };

  const handleStartInterview = () => {
    setFormError(null);
    if (!hasAnyContext) {
      setFormError(
        "Provide at least one context source: select a preset, upload a resume, or enter a topic/JD.",
      );
      return;
    }

    if (modality === "voice") {
      unlockSharedAudioGesture();
    }

    createSessionMutation.mutate({
      modality,
      eval_mode: evalMode,
      round_type: roundType,
      persona,
      company_style: companyStyle,
      candidate_level: candidateLevel,
      target_level: targetLevel,
      adaptive_difficulty: adaptiveDifficulty,
      length_preset: lengthPreset,
      time_limit_sec: modality === "voice" ? timeLimitSec : null,
      think_time_sec: thinkTimeSec,
      warmup_enabled: warmupEnabled,
      preset_id: presetId,
      topic: topic.trim() || null,
      jd_text: jdText.trim() || null,
      custom_description: customDescription.trim() || null,
      resume_id: selectedResumeId,
    });
  };

  return (
    <PageShell user={user}>
      <div className="mx-auto max-w-[1040px] space-y-6">
        <div className="flex flex-wrap items-end justify-between gap-4 border-b border-[var(--border-hairline)] pb-5">
          <div>
            <p className="text-xs font-medium uppercase tracking-[0.14em] text-[var(--ink-secondary)]">
              Session Calibration
            </p>
            <h1 className="font-editorial text-4xl text-[var(--ink-primary)]">
              Design your interview round
            </h1>
          </div>
          {activePreset ? (
            <div className="flex items-center gap-2 rounded-full border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 py-1.5 text-xs">
              <span className="text-[var(--ink-secondary)]">Preset:</span>
              <span className="font-medium text-[var(--ink-primary)]">{activePreset.name}</span>
              <button
                type="button"
                onClick={() => setPresetId(null)}
                className="ml-1 text-[var(--accent-primary)] hover:underline cursor-pointer"
              >
                Clear
              </button>
            </div>
          ) : null}
        </div>

        <div className="grid gap-6 lg:grid-cols-12">
          {/* Left Column: Context */}
          <div className="space-y-5 lg:col-span-6">
            <Card>
              <CardHeader>
                <CardTitle>Context &amp; Background</CardTitle>
                <CardDescription>
                  Supply any combination of resume, job description, or topic.
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-5">
                <div className="space-y-2">
                  <Label>Resume (.pdf or .docx)</Label>
                  <div
                    onDragOver={(e) => {
                      e.preventDefault();
                      setIsDragging(true);
                    }}
                    onDragLeave={() => setIsDragging(false)}
                    onDrop={(e) => {
                      e.preventDefault();
                      setIsDragging(false);
                      handleFileSelected(e.dataTransfer.files[0]);
                    }}
                    className={cn(
                      "rounded-lg border border-dashed p-4 text-center transition-colors",
                      isDragging
                        ? "border-[var(--accent-primary)] bg-[#FCECE9]/35"
                        : "border-[var(--border-hairline)] bg-[var(--bg-subtle)]/50",
                    )}
                  >
                    <input
                      ref={fileInputRef}
                      type="file"
                      accept=".pdf,.docx"
                      className="hidden"
                      onChange={(e) => {
                        const file = e.target.files?.[0];
                        e.target.value = "";
                        handleFileSelected(file);
                      }}
                    />
                    <p className="text-xs text-[var(--ink-secondary)]">
                      {uploadMutation.isPending
                        ? "Parsing resume with Gemini 3.5 Flash-Lite..."
                        : "Drop a PDF or DOCX resume here, or browse from disk."}
                    </p>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="mt-3"
                      disabled={uploadMutation.isPending}
                      onClick={() => fileInputRef.current?.click()}
                    >
                      {uploadMutation.isPending ? "Analyzing..." : "Upload Resume"}
                    </Button>
                  </div>

                  {uploadedResume ? (
                    <div className="space-y-2 pt-1">
                      <div
                        className={cn(
                          "flex items-center justify-between gap-2 rounded-md border px-3 py-2 text-xs transition-colors",
                          uploadedResume.id === selectedResumeId
                            ? "border-[var(--ink-primary)] bg-[var(--bg-subtle)]"
                            : "border-[var(--border-hairline)] bg-[var(--bg-surface)]",
                        )}
                      >
                        <button
                          type="button"
                          onClick={() => {
                            if (uploadedResume.id === selectedResumeId) {
                              setSelectedResumeId(null);
                            } else {
                              setSelectedResumeId(uploadedResume.id);
                              setCandidateLevel(uploadedResume.detected_level);
                            }
                          }}
                          className="flex flex-1 items-center gap-2 text-left cursor-pointer"
                        >
                          <span className="font-medium text-[var(--ink-primary)] truncate">
                            {uploadedResume.filename}
                          </span>
                          <Badge
                            variant={uploadedResume.id === selectedResumeId ? "accent" : "default"}
                          >
                            Auto-detected:{" "}
                            {LEVEL_LABELS[uploadedResume.detected_level] ??
                              uploadedResume.detected_level}
                          </Badge>
                        </button>
                        <button
                          type="button"
                          disabled={deleteResumeMutation.isPending}
                          aria-label={`Delete ${uploadedResume.filename}`}
                          onClick={() => deleteResumeMutation.mutate(uploadedResume.id)}
                          className="text-[var(--ink-secondary)] hover:text-[var(--signal-red)] cursor-pointer px-1 disabled:opacity-50"
                        >
                          Remove
                        </button>
                      </div>
                    </div>
                  ) : null}

                  {selectedResume ? (
                    <div className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-3 text-xs space-y-1.5">
                      <p className="font-medium text-[var(--ink-primary)]">
                        Parsed Profile ({selectedResume.parsed_json.years_exp} yrs exp)
                      </p>
                      <p className="text-[var(--ink-secondary)]">
                        {selectedResume.parsed_json.summary}
                      </p>
                      <div className="flex flex-wrap gap-1 pt-1">
                        {selectedResume.parsed_json.skills.slice(0, 8).map((skill) => (
                          <Badge key={skill}>{skill}</Badge>
                        ))}
                      </div>
                    </div>
                  ) : null}
                </div>

                <div className="space-y-1.5">
                  <Label htmlFor="setup-topic">Focus Topic / Target Role</Label>
                  <Input
                    id="setup-topic"
                    value={topic}
                    onChange={(e) => setTopic(e.target.value)}
                    placeholder="e.g., Backend Engineer — distributed caching, SQL indexing, reliability"
                  />
                </div>

                <div className="space-y-1.5">
                  <Label htmlFor="setup-jd">Job Description (Optional)</Label>
                  <textarea
                    id="setup-jd"
                    rows={4}
                    value={jdText}
                    onChange={(e) => setJdText(e.target.value)}
                    placeholder="Paste the job description to enable skill gap analysis and targeted probing..."
                    className="w-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 py-2 text-sm text-[var(--ink-primary)] placeholder:text-[var(--ink-secondary)]/65 focus-visible:outline-none focus-visible:border-[var(--ink-primary)]"
                  />
                </div>

                <div className="space-y-1.5">
                  <Label htmlFor="setup-custom">Custom Interview Brief (Optional)</Label>
                  <textarea
                    id="setup-custom"
                    rows={3}
                    value={customDescription}
                    onChange={(e) => setCustomDescription(e.target.value)}
                    placeholder="Describe specific scenarios, constraints, or weak areas you want tested..."
                    className="w-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 py-2 text-sm text-[var(--ink-primary)] placeholder:text-[var(--ink-secondary)]/65 focus-visible:outline-none focus-visible:border-[var(--ink-primary)]"
                  />
                </div>
              </CardContent>
            </Card>
          </div>

          {/* Right Column: Calibration */}
          <div className="space-y-5 lg:col-span-6">
            <Card>
              <CardHeader>
                <CardTitle>Calibration</CardTitle>
                <CardDescription>
                  Configure round rubric, interviewer persona, length, and pacing.
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-5">
                {/* Modality + Eval Mode */}
                <div className="grid gap-4 sm:grid-cols-2">
                  <div className="space-y-1.5">
                    <Label>Modality</Label>
                    <div className="grid grid-cols-2 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-subtle)] p-1">
                      {(["text", "voice"] as const).map((mode) => (
                        <button
                          key={mode}
                          type="button"
                          onClick={() => setModality(mode)}
                          className={cn(
                            "rounded py-1.5 text-xs font-medium transition-colors cursor-pointer",
                            modality === mode
                              ? "bg-[var(--bg-surface)] text-[var(--ink-primary)] border border-[var(--border-hairline)]"
                              : "text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]",
                          )}
                        >
                          {mode === "text" ? "Text Mode" : "Voice Mode"}
                        </button>
                      ))}
                    </div>
                  </div>

                  <div className="space-y-1.5">
                    <Label>Evaluation Mode</Label>
                    <div className="grid grid-cols-2 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-subtle)] p-1">
                      {(["coach", "exam"] as const).map((mode) => (
                        <button
                          key={mode}
                          type="button"
                          onClick={() => setEvalMode(mode)}
                          className={cn(
                            "rounded py-1.5 text-xs font-medium transition-colors cursor-pointer",
                            evalMode === mode
                              ? "bg-[var(--bg-surface)] text-[var(--ink-primary)] border border-[var(--border-hairline)]"
                              : "text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]",
                          )}
                        >
                          {mode === "coach" ? "Coach Mode" : "Exam Mode"}
                        </button>
                      ))}
                    </div>
                  </div>
                </div>

                {/* Voice-only controls animate in only when modality === "voice" */}
                {modality === "voice" ? (
                  <div className="space-y-3 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-4">
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-semibold text-[var(--ink-primary)]">
                        Voice Timing Controls
                      </span>
                      <Badge variant="accent">Silero VAD + Voice TTS</Badge>
                    </div>
                    <div className="space-y-1.5">
                      <Label>Answer Time Limit</Label>
                      <div className="flex flex-wrap gap-1.5">
                        {([null, 60, 90, 120, 180] as const).map((sec) => (
                          <button
                            key={String(sec)}
                            type="button"
                            onClick={() => setTimeLimitSec(sec)}
                            className={cn(
                              "rounded-md border px-2.5 py-1 text-xs font-mono-tabular cursor-pointer",
                              timeLimitSec === sec
                                ? "border-[var(--ink-primary)] bg-[var(--ink-primary)] text-white"
                                : "border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-secondary)]",
                            )}
                          >
                            {sec === null ? "Untimed" : `${sec}s`}
                          </button>
                        ))}
                      </div>
                    </div>
                    <div className="space-y-1">
                      <div className="flex items-center justify-between text-xs">
                        <Label htmlFor="think-time-slider">Think-Time Buffer</Label>
                        <span className="font-mono-tabular text-[var(--ink-primary)]">
                          {thinkTimeSec}s
                        </span>
                      </div>
                      <input
                        id="think-time-slider"
                        type="range"
                        min={5}
                        max={10}
                        step={1}
                        value={thinkTimeSec}
                        onChange={(e) => setThinkTimeSec(Number(e.target.value))}
                        className="w-full accent-[var(--accent-primary)]"
                      />
                    </div>
                  </div>
                ) : null}

                {/* Round Type */}
                <div className="space-y-2">
                  <Label>Round Type</Label>
                  <div className="grid grid-cols-2 gap-2">
                    {(
                      [
                        ["technical", "Technical"],
                        ["behavioral", "Behavioral"],
                        ["case_study", "Case Study"],
                        ["hr_culture", "HR & Culture"],
                      ] as const
                    ).map(([id, label]) => (
                      <button
                        key={id}
                        type="button"
                        onClick={() => setRoundType(id)}
                        className={cn(
                          "rounded-md border px-3 py-2 text-left text-xs font-medium transition-colors cursor-pointer",
                          roundType === id
                            ? "border-[var(--ink-primary)] bg-[var(--bg-subtle)] text-[var(--ink-primary)]"
                            : "border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]",
                        )}
                      >
                        {label}
                      </button>
                    ))}
                  </div>
                  {selectedRoundConfig ? (
                    <p className="text-[11px] text-[var(--ink-secondary)]">
                      Rubric: {selectedRoundConfig.rubric_pillars.join(" · ")}
                    </p>
                  ) : null}
                </div>

                {/* Persona + Company Style */}
                <div className="grid gap-4 sm:grid-cols-2">
                  <div className="space-y-1.5">
                    <Label htmlFor="setup-persona">Interviewer Persona</Label>
                    <select
                      id="setup-persona"
                      value={persona}
                      onChange={(e) => setPersona(e.target.value as PersonaType)}
                      className="h-10 w-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 text-sm text-[var(--ink-primary)] focus-visible:outline-none focus-visible:border-[var(--ink-primary)]"
                    >
                      {(presetsData?.personas ?? []).map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.label}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div className="space-y-1.5">
                    <Label htmlFor="setup-company-style">Company Style</Label>
                    <select
                      id="setup-company-style"
                      value={companyStyle}
                      onChange={(e) => setCompanyStyle(e.target.value as CompanyStyleType)}
                      className="h-10 w-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 text-sm text-[var(--ink-primary)] focus-visible:outline-none focus-visible:border-[var(--ink-primary)]"
                    >
                      {(presetsData?.company_styles ?? []).map((c) => (
                        <option key={c.id} value={c.id}>
                          {c.label}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>

                {/* Candidate Level & Target Level */}
                <div className="space-y-2">
                  <div className="grid gap-4 sm:grid-cols-2">
                    <div className="space-y-1.5">
                      <Label htmlFor="setup-candidate-level">Your Level</Label>
                      <select
                        id="setup-candidate-level"
                        value={candidateLevel}
                        onChange={(e) => setCandidateLevel(e.target.value as CandidateLevel)}
                        className="h-10 w-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 text-sm text-[var(--ink-primary)] focus-visible:outline-none focus-visible:border-[var(--ink-primary)]"
                      >
                        {(
                          presetsData?.candidate_levels ?? [
                            "fresher",
                            "junior",
                            "mid",
                            "senior",
                            "lead",
                            "career_switcher",
                          ]
                        ).map((lvl) => (
                          <option key={lvl} value={lvl}>
                            {LEVEL_LABELS[lvl] ?? lvl}
                          </option>
                        ))}
                      </select>
                    </div>

                    <div className="space-y-1.5">
                      <Label htmlFor="setup-target-level">Target Role Level</Label>
                      <select
                        id="setup-target-level"
                        value={targetLevel}
                        onChange={(e) => setTargetLevel(e.target.value as TargetLevel)}
                        className="h-10 w-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 text-sm text-[var(--ink-primary)] focus-visible:outline-none focus-visible:border-[var(--ink-primary)]"
                      >
                        {(
                          presetsData?.target_levels ?? [
                            "intern",
                            "junior",
                            "mid",
                            "senior",
                            "lead",
                          ]
                        ).map((lvl) => (
                          <option key={lvl} value={lvl}>
                            {LEVEL_LABELS[lvl] ?? lvl}
                          </option>
                        ))}
                      </select>
                    </div>
                  </div>
                  {isStretchRole ? (
                    <Badge variant="accent">
                      Stretch-Role Coaching Active ({LEVEL_LABELS[candidateLevel]} →{" "}
                      {LEVEL_LABELS[targetLevel]})
                    </Badge>
                  ) : null}
                </div>

                {/* Length Preset */}
                <div className="space-y-2">
                  <Label>Session Length</Label>
                  <div className="grid grid-cols-3 gap-2">
                    {(
                      [
                        ["sprint_10m", "10m Sprint", "3 Qs"],
                        ["standard_30m", "30m Standard", "6 Qs"],
                        ["full_45m", "45m Full", "9 Qs"],
                      ] as const
                    ).map(([id, title, sub]) => (
                      <button
                        key={id}
                        type="button"
                        onClick={() => handleLengthChange(id)}
                        className={cn(
                          "rounded-md border px-3 py-2 text-left transition-colors cursor-pointer",
                          lengthPreset === id
                            ? "border-[var(--ink-primary)] bg-[var(--bg-subtle)]"
                            : "border-[var(--border-hairline)] bg-[var(--bg-surface)]",
                        )}
                      >
                        <div className="text-xs font-semibold text-[var(--ink-primary)]">
                          {title}
                        </div>
                        <div className="text-[11px] font-mono-tabular text-[var(--ink-secondary)]">
                          {sub}
                        </div>
                      </button>
                    ))}
                  </div>
                </div>

                {/* Warmup & Adaptive toggles */}
                <div className="space-y-2.5 border-t border-[var(--border-hairline)] pt-4">
                  <label className="flex items-center justify-between gap-3 text-sm cursor-pointer">
                    <div>
                      <span className="font-medium text-[var(--ink-primary)]">
                        1-Question Warm-Up
                      </span>
                      <p className="text-xs text-[var(--ink-secondary)]">
                        Unscored &ldquo;Tell me about yourself&rdquo; opener before core questions.
                      </p>
                    </div>
                    <input
                      type="checkbox"
                      checked={warmupEnabled}
                      onChange={(e) => {
                        setWarmupTouched(true);
                        setWarmupEnabled(e.target.checked);
                      }}
                      className="h-4 w-4 accent-[var(--accent-primary)]"
                    />
                  </label>

                  <label className="flex items-center justify-between gap-3 text-sm cursor-pointer">
                    <div>
                      <span className="font-medium text-[var(--ink-primary)]">
                        Adaptive Difficulty
                      </span>
                      <p className="text-xs text-[var(--ink-secondary)]">
                        Dynamically escalates or scaffolds depth based on your live answers.
                      </p>
                    </div>
                    <input
                      type="checkbox"
                      checked={adaptiveDifficulty}
                      onChange={(e) => setAdaptiveDifficulty(e.target.checked)}
                      className="h-4 w-4 accent-[var(--accent-primary)]"
                    />
                  </label>
                </div>

                {formError ? (
                  <p
                    role="alert"
                    className="rounded-md border border-[#F0C6C5] bg-[var(--signal-red-bg)] px-3 py-2 text-xs text-[var(--signal-red)]"
                  >
                    {formError}
                  </p>
                ) : null}

                <Button
                  type="button"
                  size="lg"
                  className="w-full"
                  disabled={createSessionMutation.isPending}
                  onClick={handleStartInterview}
                >
                  {createSessionMutation.isPending
                    ? "Calibrating Session..."
                    : "Start Interview"}
                </Button>
              </CardContent>
            </Card>
          </div>
        </div>
      </div>
    </PageShell>
  );
}
