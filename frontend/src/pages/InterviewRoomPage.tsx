import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { AcousticRing } from "../components/audio/AcousticRing";
import { PageShell } from "../components/layout/PageShell";
import { ShareableScratchpad } from "../components/scratchpad/ShareableScratchpad";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Card, CardContent } from "../components/ui/card";
import { cn } from "../components/ui/utils";
import { ApiError, sessionsApi } from "../lib/api";
import {
  playTtsWavBase64,
  stopTtsPlayback,
  unlockSharedAudioGesture,
} from "../lib/audio/audioPlayer";
import { TurnAudioRecorder } from "../lib/audio/recorder";
import {
  createVadController,
  MicPermissionDeniedError,
  type VadController,
} from "../lib/audio/vadController";
import type { SessionTurnItem, TurnActionType, User } from "../lib/types";
import { useInterviewStore } from "../stores/interviewStore";

interface PageProps {
  user: User;
}

const PERSONA_NAMES: Record<string, string> = {
  friendly_peer: "Peer",
  skeptical_hiring_manager: "Hiring Manager",
  startup_founder: "Startup Founder",
  bar_raiser: "Bar Raiser",
};

const ACTION_BADGE_LABELS: Record<string, string> = {
  question: "Question",
  probe: "Follow-Up Probe",
  clarify: "Clarification",
  hint: "Coach Hint",
  rephrase: "Rephrased",
  timeout_transition: "Time Transition",
  answer: "Answer",
};

export function InterviewRoomPage({ user }: PageProps) {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const {
    session,
    turns,
    phase,
    currentQuestionIndex,
    currentDifficultyLevel,
    latestCoachFeedback,
    scratchpadText,
    scratchpadShared,
    scratchpadOpen,
    isStarting,
    isStreaming,
    error,
    voiceState,
    remainingSec,
    thinkTimeActive,
    captionsVisible,
    ttsFallbackActive,
    lastTtsAudioBase64,
    pendingVoiceSubmit,
    voiceBufferDiscardNonce,
    initFromSession,
    appendTurn,
    setProgress,
    setCoachFeedback,
    setSessionStatus,
    setScratchpadText,
    setScratchpadShared,
    setScratchpadOpen,
    setStarting,
    setStreaming,
    setError,
    beginAiSpeaking,
    manualDoneSpeaking,
    pauseVoiceTurn,
    finishVoiceSession,
    setTtsAudio,
    activateTtsFallback,
    toggleCaptions,
    clearPendingVoiceSubmit,
  } = useInterviewStore();

  const [draft, setDraft] = useState("");
  const [loadingRoom, setLoadingRoom] = useState(true);
  const [confirmEndEarly, setConfirmEndEarly] = useState(false);
  const [endedHasReport, setEndedHasReport] = useState<boolean | null>(null);
  const [ringAmplitude, setRingAmplitude] = useState(0);
  const [micError, setMicError] = useState<string | null>(null);
  const [autoplayBlocked, setAutoplayBlocked] = useState(false);

  const startedSessionRef = useRef<string | null>(null);
  const transcriptEndRef = useRef<HTMLDivElement | null>(null);
  const nextLocalTurnIndexRef = useRef(0);
  const mountedRef = useRef(true);
  const vadRef = useRef<VadController | null>(null);
  const vadInitPromiseRef = useRef<Promise<VadController | null> | null>(null);
  const recorderRef = useRef<TurnAudioRecorder>(new TurnAudioRecorder());
  const voiceSubmitLockRef = useRef(false);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      stopTtsPlayback();
      recorderRef.current.discard();
      const vad = vadRef.current;
      vadRef.current = null;
      vadInitPromiseRef.current = null;
      if (vad) {
        void vad.destroy();
      }
      useInterviewStore.getState().reset();
    };
  }, []);

  useEffect(() => {
    nextLocalTurnIndexRef.current = turns.length;
    transcriptEndRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [turns.length]);

  const ensureVadReady = useCallback(async (): Promise<VadController | null> => {
    if (vadRef.current) {
      return vadRef.current;
    }
    if (vadInitPromiseRef.current) {
      return vadInitPromiseRef.current;
    }

    const promise = (async () => {
      try {
        const controller = await createVadController({
          onSpeechStart: () => {
            useInterviewStore.getState().handleVadSpeechStart();
          },
          onSpeechEnd: () => {
            useInterviewStore.getState().handleVadSpeechEnd();
          },
          onAmplitude: (lvl) => {
            if (mountedRef.current) {
              setRingAmplitude(lvl);
            }
          },
        });
        if (!mountedRef.current) {
          await controller.destroy();
          return null;
        }
        vadRef.current = controller;
        setMicError(null);
        return controller;
      } catch (err) {
        if (mountedRef.current) {
          const msg =
            err instanceof MicPermissionDeniedError
              ? err.message
              : "Could not initialize microphone VAD. Allow mic access or switch to Text Mode.";
          setMicError(msg);
        }
        return null;
      } finally {
        vadInitPromiseRef.current = null;
      }
    })();

    vadInitPromiseRef.current = promise;
    return promise;
  }, []);

  const startListeningTurn = useCallback(async () => {
    if (!mountedRef.current) return;
    const st = useInterviewStore.getState();
    if (st.session?.modality !== "voice" || st.session?.status !== "in_progress") {
      return;
    }
    const vad = await ensureVadReady();
    if (!mountedRef.current) return;
    const current = useInterviewStore.getState();
    if (current.session?.status !== "in_progress") return;

    if (!vad) {
      useInterviewStore.getState().finishVoiceSession();
      return;
    }
    current.finishAiSpeaking();
    recorderRef.current.start(vad.stream);
    await vad.setMuted(false);
  }, [ensureVadReady]);

  const playInterviewerTts = useCallback(
    async (audioBase64: string, mimeType = "audio/wav") => {
      if (!mountedRef.current || !id) return;
      const store = useInterviewStore.getState();
      store.setTtsAudio(audioBase64);
      store.beginAiSpeaking();
      recorderRef.current.discard();
      await vadRef.current?.setMuted(true);
      setAutoplayBlocked(false);

      await playTtsWavBase64(audioBase64, mimeType, {
        onAmplitude: (lvl) => {
          if (mountedRef.current) {
            setRingAmplitude(lvl);
          }
        },
        onAutoplayBlocked: () => {
          if (mountedRef.current) {
            setAutoplayBlocked(true);
            setRingAmplitude(0);
          }
        },
        onEnded: () => {
          if (!mountedRef.current) return;
          setRingAmplitude(0);
          if (useInterviewStore.getState().session?.status === "in_progress") {
            void startListeningTurn();
          } else {
            useInterviewStore.getState().finishVoiceSession();
          }
        },
      });
    },
    [id, startListeningTurn],
  );

  // Discard unsubmitted MediaRecorder buffer immediately whenever Pause occurs
  useEffect(() => {
    if (voiceBufferDiscardNonce === 0) return;
    recorderRef.current.discard();
    void vadRef.current?.setMuted(true);
  }, [voiceBufferDiscardNonce]);

  const runStartStream = useCallback(
    async (targetId: string, modality: "text" | "voice") => {
      setError(null);
      setStarting(true);
      if (modality === "voice") {
        void ensureVadReady();
      }
      let handledVoiceStart = false;
      try {
        await sessionsApi.startStream(targetId, {
          onInterviewerText: (ev) => {
            const newTurn: SessionTurnItem = {
              id: `local-${ev.turn_index}`,
              turn_index: ev.turn_index,
              phase: ev.phase,
              question_index: ev.question_index,
              speaker: "interviewer",
              action_type: ev.is_probe ? "probe" : "question",
              transcript: ev.text,
              word_timestamps: null,
              audio_path: null,
              duration_sec: null,
              scratchpad_snapshot: null,
              timed_out: false,
              clarification_quality: null,
              coach_feedback: null,
              created_at: new Date().toISOString(),
            };
            appendTurn(newTurn);
            setSessionStatus("in_progress");
          },
          onTtsAudio: (ev) => {
            handledVoiceStart = true;
            void playInterviewerTts(ev.audio_base64, ev.mime_type);
          },
          onTtsFallback: () => {
            handledVoiceStart = true;
            activateTtsFallback();
            void startListeningTurn();
          },
          onDone: (ev) => {
            setProgress(ev.current_phase, ev.current_question_index, ev.difficulty_level);
          },
        });
        const refreshed = await sessionsApi.get(targetId);
        if (mountedRef.current) {
          initFromSession(refreshed);
          if (refreshed.modality === "voice" && !handledVoiceStart) {
            void startListeningTurn();
          }
        }
      } catch (err) {
        if (mountedRef.current) {
          setError(err instanceof ApiError ? err.message : "Failed to start interview.");
        }
      } finally {
        if (mountedRef.current) {
          setStarting(false);
        }
      }
    },
    [
      activateTtsFallback,
      appendTurn,
      ensureVadReady,
      initFromSession,
      playInterviewerTts,
      setError,
      setProgress,
      setSessionStatus,
      setStarting,
      startListeningTurn,
    ],
  );

  useEffect(() => {
    if (!id) return;
    let active = true;
    setLoadingRoom(true);
    setError(null);
    setEndedHasReport(null);

    sessionsApi
      .get(id)
      .then(async (detail) => {
        if (!active) return;
        initFromSession(detail);
        setLoadingRoom(false);

        if (
          detail.status === "evaluating" ||
          detail.status === "completed" ||
          detail.status === "partial" ||
          detail.status === "failed"
        ) {
          navigate(`/session/${id}/report`, { replace: true });
          return;
        }

        if (detail.status === "setup" && startedSessionRef.current !== id) {
          startedSessionRef.current = id;
          await runStartStream(id, detail.modality);
        } else if (detail.status === "in_progress" && detail.modality === "voice") {
          // Page reload during an active voice interview: keep Repeat disabled until next tts_audio
          void startListeningTurn();
        }
      })
      .catch((err) => {
        if (!active) return;
        setLoadingRoom(false);
        setError(err instanceof ApiError ? err.message : "Failed to load session.");
      });

    return () => {
      active = false;
    };
  }, [id, initFromSession, runStartStream, setError, startListeningTurn, navigate]);

  const pauseMutation = useMutation({
    mutationFn: () => sessionsApi.pause(id!),
    onSuccess: () => {
      setSessionStatus("paused");
      queryClient.invalidateQueries({ queryKey: ["sessions", "paused"] });
    },
    onError: (err) => {
      setError(err instanceof ApiError ? err.message : "Could not pause session.");
    },
  });

  const resumeMutation = useMutation({
    mutationFn: () => sessionsApi.resume(id!),
    onSuccess: async () => {
      setSessionStatus("in_progress");
      queryClient.invalidateQueries({ queryKey: ["sessions", "paused"] });
      const refreshed = await sessionsApi.get(id!);
      initFromSession(refreshed);
      if (refreshed.modality === "voice") {
        // Keep lastTtsAudioBase64=null so Repeat remains disabled until next tts_audio (Decision #5)
        setTtsAudio(null);
        void startListeningTurn();
      }
    },
    onError: (err) => {
      setError(err instanceof ApiError ? err.message : "Could not resume session.");
    },
  });

  const handlePauseClick = () => {
    if (session?.modality === "voice") {
      stopTtsPlayback();
      setRingAmplitude(0);
      pauseVoiceTurn();
    }
    pauseMutation.mutate();
  };

  const handleResumeClick = () => {
    if (session?.modality === "voice") {
      unlockSharedAudioGesture();
    }
    resumeMutation.mutate();
  };

  const submitVoiceTurnStream = useCallback(
    async (
      actionType: TurnActionType,
      options: { timedOut?: boolean; audioBlob?: Blob | null; filename?: string } = {},
    ) => {
      if (!id || !session || voiceSubmitLockRef.current) return;
      voiceSubmitLockRef.current = true;
      setError(null);
      setStreaming(true);
      setConfirmEndEarly(false);

      const timedOut = Boolean(options.timedOut);
      const { scratchpadShared: liveShared, scratchpadText: liveScratchpad } =
        useInterviewStore.getState();
      const sharedSnapshot =
        liveShared && liveScratchpad.trim() ? liveScratchpad : null;

      const formData = new FormData();
      formData.append("action_type", actionType);
      formData.append("timed_out", String(timedOut));
      if (options.audioBlob && options.audioBlob.size > 0) {
        formData.append("audio", options.audioBlob, options.filename || "answer.webm");
      }
      if (sharedSnapshot && (actionType === "answer" || actionType === "hint")) {
        formData.append("scratchpad_snapshot", sharedSnapshot);
      }

      let sawTtsAudio = false;
      let ended = false;
      let shouldAutoNavigate = false;

      try {
        await sessionsApi.turnStream(id, formData, {
          onTranscript: (ev) => {
            appendTurn({
              id: `local-cand-${ev.turn_index}`,
              turn_index: ev.turn_index,
              phase,
              question_index: currentQuestionIndex,
              speaker: "candidate",
              action_type: "answer",
              transcript: ev.text,
              word_timestamps: null,
              audio_path: null,
              duration_sec: null,
              scratchpad_snapshot: sharedSnapshot,
              timed_out: timedOut,
              clarification_quality: null,
              coach_feedback: null,
              created_at: new Date().toISOString(),
            });
          },
          onCoachFeedback: (ev) => {
            setCoachFeedback(ev.feedback);
          },
          onInterviewerText: (ev) => {
            appendTurn({
              id: `local-int-${ev.turn_index}`,
              turn_index: ev.turn_index,
              phase: ev.phase,
              question_index: ev.question_index,
              speaker: "interviewer",
              action_type: ev.is_probe
                ? "probe"
                : actionType === "hint"
                  ? "hint"
                  : actionType === "rephrase"
                    ? "rephrase"
                    : "question",
              transcript: ev.text,
              word_timestamps: null,
              audio_path: null,
              duration_sec: null,
              scratchpad_snapshot: null,
              timed_out: false,
              clarification_quality: null,
              coach_feedback: null,
              created_at: new Date().toISOString(),
            });
          },
          onTtsAudio: (ev) => {
            sawTtsAudio = true;
            void playInterviewerTts(ev.audio_base64, ev.mime_type);
          },
          onTtsFallback: () => {
            activateTtsFallback();
          },
          onSessionEnded: (ev) => {
            ended = true;
            void queryClient.invalidateQueries({ queryKey: ["sessions", "paused"] });
            setSessionStatus(ev.status);
            setEndedHasReport(ev.has_report);
            void vadRef.current?.setMuted(true);
            recorderRef.current.discard();
            finishVoiceSession({ preserveAiSpeaking: true });
            if (actionType === "end_early") {
              shouldAutoNavigate = true;
              navigate(`/session/${id}/report`);
            }
          },
          onDone: (ev) => {
            setProgress(ev.current_phase, ev.current_question_index, ev.difficulty_level);
          },
        });

        if (!shouldAutoNavigate) {
          const refreshed = await sessionsApi.get(id);
          if (mountedRef.current) {
            initFromSession(refreshed);
            if (!ended && !sawTtsAudio && refreshed.status === "in_progress") {
              void startListeningTurn();
            }
          }
        }
      } catch (err) {
        if (mountedRef.current) {
          const errMsg = err instanceof ApiError ? err.message : "Failed to submit voice turn.";
          try {
            const synced = await sessionsApi.get(id);
            initFromSession(synced);
          } catch {
            // Keep view if sync fetch fails
          }
          setError(errMsg);
          if (!ended && useInterviewStore.getState().session?.status === "in_progress") {
            void startListeningTurn();
          }
        }
      } finally {
        voiceSubmitLockRef.current = false;
        if (mountedRef.current) {
          setStreaming(false);
        }
      }
    },
    [
      id,
      session,
      phase,
      currentQuestionIndex,
      appendTurn,
      setCoachFeedback,
      setProgress,
      setSessionStatus,
      setStreaming,
      setError,
      initFromSession,
      playInterviewerTts,
      activateTtsFallback,
      finishVoiceSession,
      startListeningTurn,
      navigate,
      queryClient,
    ],
  );

  // Trigger Voice Answer upload when Zustand state machine enters SUBMITTING_TURN
  useEffect(() => {
    if (!pendingVoiceSubmit) return;
    const { timedOut } = pendingVoiceSubmit;
    clearPendingVoiceSubmit();

    void (async () => {
      await vadRef.current?.setMuted(true);
      const hadRecorder = recorderRef.current.isActive();
      const clip = await recorderRef.current.stopAndCollect();
      const st = useInterviewStore.getState();
      const hasSharedScratchpad = st.scratchpadShared && Boolean(st.scratchpadText.trim());
      if (!timedOut && hadRecorder && (!clip || clip.blob.size === 0) && !hasSharedScratchpad) {
        setError(
          "No speech was detected in your recording. Please speak your answer (or share your scratchpad) before clicking Done Speaking.",
        );
        void startListeningTurn();
        return;
      }
      await submitVoiceTurnStream("answer", {
        timedOut,
        audioBlob: clip?.blob ?? null,
        filename: clip?.filename,
      });
    })();
  }, [pendingVoiceSubmit, clearPendingVoiceSubmit, submitVoiceTurnStream, setError, startListeningTurn]);

  const handleVoiceAction = async (actionType: "hint" | "rephrase" | "end_early") => {
    if (!session || isStreaming || isStarting) return;
    stopTtsPlayback();
    setRingAmplitude(0);
    recorderRef.current.discard();
    await vadRef.current?.setMuted(true);
    if (actionType !== "end_early") {
      beginAiSpeaking();
    }
    await submitVoiceTurnStream(actionType, { timedOut: false });
  };

  const handleRepeatTts = async () => {
    if (!lastTtsAudioBase64 || isStreaming || isStarting) return;
    unlockSharedAudioGesture();
    await playInterviewerTts(lastTtsAudioBase64, "audio/wav");
  };

  const sendTurn = async (actionType: TurnActionType, textOverride?: string) => {
    if (!id || !session || isStreaming || isStarting) return;
    const textValue = (textOverride ?? draft).trim();

    const { scratchpadShared: liveShared, scratchpadText: liveScratchpad } =
      useInterviewStore.getState();
    if (actionType === "answer" && !textValue && !(liveShared && liveScratchpad.trim())) {
      return;
    }

    setError(null);
    setStreaming(true);
    setConfirmEndEarly(false);

    const sharedSnapshot =
      liveShared && liveScratchpad.trim() ? liveScratchpad : null;

    if (actionType === "answer") {
      const localIdx = nextLocalTurnIndexRef.current;
      nextLocalTurnIndexRef.current += 1;
      appendTurn({
        id: `local-cand-${localIdx}`,
        turn_index: localIdx,
        phase,
        question_index: currentQuestionIndex,
        speaker: "candidate",
        action_type: "answer",
        transcript: textValue,
        word_timestamps: null,
        audio_path: null,
        duration_sec: null,
        scratchpad_snapshot: sharedSnapshot,
        timed_out: false,
        clarification_quality: null,
        coach_feedback: null,
        created_at: new Date().toISOString(),
      });
      setDraft("");
    }

    const formData = new FormData();
    formData.append("action_type", actionType);
    if (textValue) {
      formData.append("text", textValue);
    }
    if (sharedSnapshot && (actionType === "answer" || actionType === "hint")) {
      formData.append("scratchpad_snapshot", sharedSnapshot);
    }
    formData.append("timed_out", "false");

    let shouldAutoNavigate = false;
    try {
      await sessionsApi.turnStream(id, formData, {
        onCoachFeedback: (ev) => {
          setCoachFeedback(ev.feedback);
        },
        onInterviewerText: (ev) => {
          appendTurn({
            id: `local-int-${ev.turn_index}`,
            turn_index: ev.turn_index,
            phase: ev.phase,
            question_index: ev.question_index,
            speaker: "interviewer",
            action_type: ev.is_probe
              ? "probe"
              : actionType === "hint"
                ? "hint"
                : actionType === "rephrase"
                  ? "rephrase"
                  : "question",
            transcript: ev.text,
            word_timestamps: null,
            audio_path: null,
            duration_sec: null,
            scratchpad_snapshot: null,
            timed_out: false,
            clarification_quality: null,
            coach_feedback: null,
            created_at: new Date().toISOString(),
          });
        },
        onSessionEnded: (ev) => {
          void queryClient.invalidateQueries({ queryKey: ["sessions", "paused"] });
          setSessionStatus(ev.status);
          setEndedHasReport(ev.has_report);
          if (actionType === "end_early") {
            shouldAutoNavigate = true;
            navigate(`/session/${id}/report`);
          }
        },
        onDone: (ev) => {
          setProgress(ev.current_phase, ev.current_question_index, ev.difficulty_level);
        },
      });

      if (!shouldAutoNavigate) {
        const refreshed = await sessionsApi.get(id);
        if (mountedRef.current) {
          initFromSession(refreshed);
        }
      }
    } catch (err) {
      const errMsg = err instanceof ApiError ? err.message : "Failed to submit turn.";
      if (actionType === "answer" && textValue) {
        setDraft((prev) => prev || textValue);
      }
      try {
        const synced = await sessionsApi.get(id);
        initFromSession(synced);
      } catch {
        // Keep current view if sync fetch also fails
      }
      setError(errMsg);
    } finally {
      setStreaming(false);
    }
  };

  if (loadingRoom) {
    return (
      <PageShell user={user}>
        <div className="mx-auto max-w-[760px] py-16 text-center text-sm text-[var(--ink-secondary)]">
          Opening interview room...
        </div>
      </PageShell>
    );
  }

  if (!session) {
    return (
      <PageShell user={user}>
        <Card className="mx-auto max-w-[600px]">
          <CardContent className="space-y-4 p-6">
            <p className="text-sm text-[var(--signal-red)]">{error ?? "Session not found."}</p>
            <Link to="/">
              <Button variant="outline">Back to Home</Button>
            </Link>
          </CardContent>
        </Card>
      </PageShell>
    );
  }

  const handleRetryStart = () => {
    if (!id || !session || isStarting || session.status !== "setup") return;
    if (session.modality === "voice") {
      unlockSharedAudioGesture();
    }
    void runStartStream(id, session.modality);
  };

  const totalCore = session.question_plan?.length ?? 0;
  const phaseLabel =
    phase === "warmup"
      ? "Warm-Up"
      : phase === "closing"
        ? "Closing · Questions for Us?"
        : phase === "finished"
          ? "Completed"
          : totalCore === 0
            ? isStarting
              ? "Preparing..."
              : "Not Started"
            : `Question ${Math.max(1, currentQuestionIndex + 1)} of ${totalCore}`;

  const showTextLatestCoachBanner =
    session.eval_mode === "coach" &&
    Boolean(latestCoachFeedback) &&
    !turns.some((t) => t.coach_feedback === latestCoachFeedback);

  const latestInterviewerTurn = [...turns].reverse().find((t) => t.speaker === "interviewer");
  const isVoiceMode = session.modality === "voice";
  const isFinished =
    session.status === "evaluating" ||
    session.status === "completed" ||
    session.status === "partial" ||
    session.status === "failed";
  const canGradeReport =
    endedHasReport ?? (session.status !== "partial" || session.attempted_core_questions > 0);
  const finishCtaLabel = canGradeReport ? "Grade & View Report" : "View Session Summary";
  const handleGoToReport = () => {
    if (!id) return;
    stopTtsPlayback();
    setRingAmplitude(0);
    void queryClient.invalidateQueries({ queryKey: ["sessions", "paused"] });
    navigate(`/session/${id}/report`);
  };
  const isListeningVoice =
    voiceState === "LISTENING_NORMAL" ||
    voiceState === "SOFT_NUDGE_30S" ||
    voiceState === "GRACE_BUFFER";

  return (
    <PageShell user={user}>
      <div className="space-y-4">
        {/* Room Header Bar */}
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-5 py-3.5">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="font-editorial text-2xl text-[var(--ink-primary)]">
                {session.title}
              </h1>
              <Badge variant={session.eval_mode === "coach" ? "accent" : "default"}>
                {session.eval_mode === "coach" ? "Coach Mode" : "Exam Mode"}
              </Badge>
              <Badge>{isVoiceMode ? "Voice Mode" : "Text Mode"}</Badge>
              <Badge>{phaseLabel}</Badge>
            </div>
            <p className="text-xs text-[var(--ink-secondary)]">
              {PERSONA_NAMES[session.persona] ?? session.persona} · Difficulty{" "}
              <span className="font-mono-tabular">{currentDifficultyLevel}/5</span>
              {session.stretch_role_coaching ? " · Stretch Coaching" : ""}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              variant={scratchpadOpen ? "secondary" : "outline"}
              size="sm"
              onClick={() => setScratchpadOpen(!scratchpadOpen)}
            >
              {scratchpadOpen ? "Hide Scratchpad" : "Scratchpad"}
            </Button>

            {session.status === "in_progress" ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={pauseMutation.isPending || isStreaming || isStarting}
                onClick={handlePauseClick}
              >
                {pauseMutation.isPending ? "Pausing..." : "Pause"}
              </Button>
            ) : null}

            {session.status === "in_progress" ? (
              confirmEndEarly ? (
                <div className="flex items-center gap-1.5">
                  <Button
                    type="button"
                    size="sm"
                    disabled={isStreaming || isStarting}
                    onClick={() =>
                      isVoiceMode
                        ? void handleVoiceAction("end_early")
                        : void sendTurn("end_early", "")
                    }
                  >
                    Confirm End Early
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => setConfirmEndEarly(false)}
                  >
                    Cancel
                  </Button>
                </div>
              ) : (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  disabled={isStreaming || isStarting}
                  onClick={() => setConfirmEndEarly(true)}
                >
                  End Early
                </Button>
              )
            ) : null}
          </div>
        </div>

        {error ? (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-[#F0C6C5] bg-[var(--signal-red-bg)] px-4 py-2.5 text-xs text-[var(--signal-red)]"
          >
            <span>{error}</span>
            {session.status === "setup" && !isStarting ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={handleRetryStart}
              >
                Retry Start
              </Button>
            ) : null}
          </div>
        ) : null}

        {/* Main Workspace */}
        <div
          className={cn(
            "grid gap-5",
            scratchpadOpen ? "lg:grid-cols-12" : "mx-auto max-w-[760px]",
          )}
        >
          <div className={cn("space-y-4", scratchpadOpen ? "lg:col-span-7" : "")}>
            {session.status === "paused" ? (
              <Card>
                <CardContent className="flex flex-wrap items-center justify-between gap-4 p-5">
                  <div className="space-y-1">
                    <Badge variant="warning">Session Paused</Badge>
                    <p className="text-sm text-[var(--ink-primary)]">
                      Your state is saved cleanly. Resume whenever you are ready.
                    </p>
                  </div>
                  <div className="flex items-center gap-2">
                    <Link to="/">
                      <Button variant="outline" size="sm">
                        Home
                      </Button>
                    </Link>
                    <Button
                      size="sm"
                      disabled={resumeMutation.isPending}
                      onClick={handleResumeClick}
                    >
                      {resumeMutation.isPending ? "Resuming..." : "Resume Interview"}
                    </Button>
                  </div>
                </CardContent>
              </Card>
            ) : null}

            {isVoiceMode ? (
              <div className="space-y-4 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-6">
                {micError ? (
                  <div
                    role="alert"
                    className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-[#F0C6C5] bg-[var(--signal-red-bg)] px-4 py-3 text-xs text-[var(--signal-red)]"
                  >
                    <div className="space-y-1">
                      <p className="font-semibold">Microphone Required</p>
                      <p>{micError}</p>
                    </div>
                    <div className="flex items-center gap-2">
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        onClick={() => void startListeningTurn()}
                      >
                        Retry Mic
                      </Button>
                      <Link to="/setup">
                        <Button type="button" size="sm">
                          Switch to Text Mode
                        </Button>
                      </Link>
                    </div>
                  </div>
                ) : null}

                {autoplayBlocked && lastTtsAudioBase64 ? (
                  <div className="flex items-center justify-between gap-3 rounded-md border border-[#EED9B3] bg-[var(--signal-amber-bg)] px-4 py-2.5 text-xs text-[var(--signal-amber)]">
                    <span>Browser blocked automatic audio playback after reload.</span>
                    <Button
                      type="button"
                      size="sm"
                      onClick={() => void handleRepeatTts()}
                    >
                      Play Question Audio
                    </Button>
                  </div>
                ) : null}

                {ttsFallbackActive ? (
                  <div className="rounded-md border border-[#EED9B3] bg-[var(--signal-amber-bg)] px-4 py-2.5 text-xs text-[var(--signal-amber)]">
                    Voice synthesis is temporarily rate-limited; captions have been enabled automatically.
                  </div>
                ) : null}

                <AcousticRing
                  voiceState={voiceState}
                  amplitude={ringAmplitude}
                  thinkTimeActive={thinkTimeActive}
                  remainingSec={isStarting ? null : remainingSec}
                  isPreparing={isStarting && turns.length === 0}
                  isFinished={isFinished}
                />

                {isStarting && turns.length === 0 ? (
                  <p className="text-center text-sm text-[var(--ink-secondary)]">
                    Preparing your interview plan and opening prompt...
                  </p>
                ) : null}

                {isStreaming ? (
                  <p className="text-center text-xs italic text-[var(--ink-secondary)]">
                    Transcribing and reviewing your response...
                  </p>
                ) : null}

                {session.eval_mode === "coach" && latestCoachFeedback ? (
                  <div className="rounded-md border border-[#EED9B3] bg-[var(--signal-amber-bg)]/70 px-4 py-3 text-xs text-[var(--signal-amber)]">
                    <span className="font-semibold">Coach Feedback: </span>
                    {latestCoachFeedback}
                  </div>
                ) : null}

                {/* Captions (hidden by default in Voice Mode, toggled or auto-shown on tts_fallback) */}
                {captionsVisible && latestInterviewerTurn ? (
                  <div
                    data-testid="voice-captions-panel"
                    className="space-y-2 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-4"
                  >
                    <div className="flex items-center justify-between text-[11px] uppercase tracking-wider text-[var(--ink-secondary)]">
                      <span>
                        {PERSONA_NAMES[session.persona] ?? "Interviewer"} ·{" "}
                        {ACTION_BADGE_LABELS[latestInterviewerTurn.action_type] ??
                          latestInterviewerTurn.action_type}
                      </span>
                      <span>Captions On</span>
                    </div>
                    <p className="whitespace-pre-wrap text-sm leading-relaxed text-[var(--ink-primary)]">
                      {latestInterviewerTurn.transcript}
                    </p>
                  </div>
                ) : null}

                {/* Voice Bottom Dock */}
                {session.status === "in_progress" ? (
                  <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-hairline)] pt-4">
                    <div className="flex flex-wrap items-center gap-2">
                      <Button
                        type="button"
                        variant={captionsVisible ? "secondary" : "outline"}
                        size="sm"
                        onClick={toggleCaptions}
                      >
                        {captionsVisible ? "Hide Captions" : "Show Captions"}
                      </Button>

                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={
                          !lastTtsAudioBase64 ||
                          isStreaming ||
                          isStarting ||
                          voiceState === "AI_SPEAKING" ||
                          voiceState === "SUBMITTING_TURN"
                        }
                        title={
                          lastTtsAudioBase64
                            ? "Replay last prompt audio"
                            : "Available after next prompt"
                        }
                        onClick={() => void handleRepeatTts()}
                      >
                        Repeat
                      </Button>

                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={isStreaming || isStarting || voiceState === "SUBMITTING_TURN"}
                        onClick={() => void handleVoiceAction("rephrase")}
                      >
                        Rephrase
                      </Button>

                      {session.eval_mode === "coach" ? (
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          disabled={isStreaming || isStarting || voiceState === "SUBMITTING_TURN"}
                          onClick={() => void handleVoiceAction("hint")}
                        >
                          Hint / Nudge
                        </Button>
                      ) : null}
                    </div>

                    <Button
                      type="button"
                      disabled={!isListeningVoice || isStreaming || isStarting}
                      onClick={manualDoneSpeaking}
                    >
                      Done Speaking
                    </Button>
                  </div>
                ) : isFinished ? (
                  <div
                    data-testid="interview-finished-panel"
                    className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-hairline)] pt-4"
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <Button
                        type="button"
                        variant={captionsVisible ? "secondary" : "outline"}
                        size="sm"
                        onClick={toggleCaptions}
                      >
                        {captionsVisible ? "Hide Captions" : "Show Captions"}
                      </Button>

                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={!lastTtsAudioBase64 || voiceState === "AI_SPEAKING"}
                        title={
                          lastTtsAudioBase64
                            ? "Replay final prompt audio"
                            : "Audio replay unavailable"
                        }
                        onClick={() => void handleRepeatTts()}
                      >
                        Repeat
                      </Button>
                    </div>

                    <Button type="button" onClick={handleGoToReport}>
                      {finishCtaLabel}
                    </Button>
                  </div>
                ) : null}
              </div>
            ) : (
              /* Text Mode Editorial Conversation Sheet */
              <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-surface)]">
                <div className="max-h-[540px] space-y-5 overflow-y-auto p-6">
                  {isStarting && turns.length === 0 ? (
                    <p className="text-sm text-[var(--ink-secondary)]">
                      Preparing your interview plan and opening prompt...
                    </p>
                  ) : null}

                  {turns.map((turn) => {
                    const isInterviewer = turn.speaker === "interviewer";
                    return (
                      <div
                        key={turn.id}
                        className={cn(
                          "space-y-1.5",
                          isInterviewer
                            ? "border-l-2 border-[var(--accent-primary)] pl-4"
                            : "rounded-md border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-4",
                        )}
                      >
                        <div className="flex flex-wrap items-center gap-2 text-xs">
                          <span className="font-semibold text-[var(--ink-primary)]">
                            {isInterviewer
                              ? PERSONA_NAMES[session.persona] ?? "Interviewer"
                              : user.display_name}
                          </span>
                          <Badge>
                            {ACTION_BADGE_LABELS[turn.action_type] ?? turn.action_type}
                          </Badge>
                          {turn.scratchpad_snapshot ? (
                            <Badge variant="accent">Scratchpad shared</Badge>
                          ) : null}
                        </div>

                        <p className="whitespace-pre-wrap text-sm leading-relaxed text-[var(--ink-primary)]">
                          {turn.transcript}
                        </p>

                        {session.eval_mode === "coach" && turn.coach_feedback ? (
                          <div className="mt-2 rounded border border-[#EED9B3] bg-[var(--signal-amber-bg)] px-3 py-2 text-xs text-[var(--signal-amber)]">
                            <span className="font-semibold">Coach Note: </span>
                            {turn.coach_feedback}
                          </div>
                        ) : null}
                      </div>
                    );
                  })}

                  {isStreaming ? (
                    <p className="text-xs italic text-[var(--ink-secondary)]">
                      Interviewer is reviewing your response...
                    </p>
                  ) : null}
                  <div ref={transcriptEndRef} />
                </div>

                {showTextLatestCoachBanner ? (
                  <div className="border-t border-[var(--border-hairline)] bg-[var(--signal-amber-bg)]/60 px-6 py-3 text-xs text-[var(--signal-amber)]">
                    <span className="font-semibold">Latest Coach Feedback: </span>
                    {latestCoachFeedback}
                  </div>
                ) : null}

                {/* Composer */}
                {session.status === "in_progress" ? (
                  <div className="space-y-3 border-t border-[var(--border-hairline)] bg-[var(--bg-subtle)]/40 p-4">
                    <textarea
                      rows={4}
                      value={draft}
                      disabled={isStreaming || isStarting}
                      onChange={(e) => setDraft(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" && !e.shiftKey) {
                          e.preventDefault();
                          void sendTurn("answer");
                        }
                      }}
                      placeholder="Type your response, ask a clarifying question, or toggle Scratchpad to share code/notes..."
                      className="w-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 py-2 text-sm text-[var(--ink-primary)] placeholder:text-[var(--ink-secondary)]/65 focus-visible:outline-none focus-visible:border-[var(--ink-primary)] disabled:opacity-60"
                    />

                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          disabled={isStreaming || isStarting}
                          onClick={() => void sendTurn("rephrase", "")}
                        >
                          Rephrase
                        </Button>

                        {session.eval_mode === "coach" ? (
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            disabled={isStreaming || isStarting}
                            onClick={() => void sendTurn("hint", "")}
                          >
                            Hint / Nudge
                          </Button>
                        ) : null}

                        <span className="text-[11px] text-[var(--ink-secondary)]">
                          Enter to send · Shift+Enter for newline
                        </span>
                      </div>

                      <Button
                        type="button"
                        disabled={
                          isStreaming ||
                          isStarting ||
                          (!draft.trim() && !(scratchpadShared && scratchpadText.trim()))
                        }
                        onClick={() => void sendTurn("answer")}
                      >
                        {isStreaming ? "Sending..." : "Send Answer"}
                      </Button>
                    </div>
                  </div>
                ) : isFinished ? (
                  <div
                    data-testid="interview-finished-panel"
                    className="flex flex-wrap items-center justify-between gap-3 border-t border-[var(--border-hairline)] bg-[var(--bg-subtle)]/40 px-5 py-4"
                  >
                    <div className="space-y-0.5">
                      <p className="text-sm font-medium text-[var(--ink-primary)]">
                        Interview Complete
                      </p>
                      <p className="text-xs text-[var(--ink-secondary)]">
                        {canGradeReport
                          ? "Review the interviewer's final response above, then view your evaluation."
                          : "Session ended before any core questions were attempted."}
                      </p>
                    </div>
                    <Button type="button" onClick={handleGoToReport}>
                      {finishCtaLabel}
                    </Button>
                  </div>
                ) : null}
              </div>
            )}
          </div>

          {scratchpadOpen ? (
            <div className="lg:col-span-5">
              <ShareableScratchpad
                value={scratchpadText}
                onChange={setScratchpadText}
                shared={scratchpadShared}
                onToggleShared={setScratchpadShared}
              />
            </div>
          ) : null}
        </div>
      </div>
    </PageShell>
  );
}

