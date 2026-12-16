/**
 * Shared AudioContext & HTMLAudioElement playback manager for unary WAV TTS.
 * Unlocked on user click gesture ("Start Interview" / "Resume") to avoid autoplay AbortError.
 */

const SILENT_WAV_DATA_URI =
  "data:audio/wav;base64,UklGRigAAABXQVZFZm10IBIAAAABAAEARKwAAIhYAQACABAAAABkYXRhAgAAAAEA";

let sharedAudioEl: HTMLAudioElement | null = null;
let sharedAudioCtx: AudioContext | null = null;
let sharedMediaSource: MediaElementAudioSourceNode | null = null;
let sharedAnalyser: AnalyserNode | null = null;
let currentObjectUrl: string | null = null;
let amplitudeRafId: number | null = null;
let playbackCleanup: (() => void) | null = null;

function getAudioContextClass(): typeof AudioContext | undefined {
  if (typeof window === "undefined") return undefined;
  return (
    window.AudioContext ||
    (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext
  );
}

function getOrCreateAudioElement(): HTMLAudioElement | null {
  if (typeof window === "undefined" || typeof Audio === "undefined") return null;
  if (!sharedAudioEl) {
    sharedAudioEl = new Audio();
    sharedAudioEl.preload = "auto";
  }
  return sharedAudioEl;
}

function ensureAnalyserConnected(audioEl: HTMLAudioElement): AnalyserNode | null {
  const Ctx = getAudioContextClass();
  if (!Ctx) return null;
  if (!sharedAudioCtx) {
    sharedAudioCtx = new Ctx();
  }
  if (!sharedMediaSource && typeof sharedAudioCtx.createMediaElementSource === "function") {
    try {
      sharedMediaSource = sharedAudioCtx.createMediaElementSource(audioEl);
      sharedAnalyser = sharedAudioCtx.createAnalyser();
      sharedAnalyser.fftSize = 256;
      sharedMediaSource.connect(sharedAnalyser);
      sharedAnalyser.connect(sharedAudioCtx.destination);
    } catch {
      sharedAnalyser = null;
    }
  }
  return sharedAnalyser;
}

export function unlockSharedAudioGesture(): void {
  const Ctx = getAudioContextClass();
  if (Ctx) {
    if (!sharedAudioCtx) {
      sharedAudioCtx = new Ctx();
    }
    if (sharedAudioCtx.state === "suspended") {
      void sharedAudioCtx.resume().catch(() => {});
    }
  }

  const audioEl = getOrCreateAudioElement();
  if (audioEl) {
    ensureAnalyserConnected(audioEl);
    if (!audioEl.src) {
      audioEl.muted = true;
      audioEl.src = SILENT_WAV_DATA_URI;
      void audioEl
        .play()
        .then(() => {
          audioEl.pause();
          audioEl.currentTime = 0;
          audioEl.muted = false;
        })
        .catch(() => {
          audioEl.muted = false;
        });
    }
  }
}

export function stopTtsPlayback(): void {
  if (amplitudeRafId !== null) {
    cancelAnimationFrame(amplitudeRafId);
    amplitudeRafId = null;
  }
  if (playbackCleanup) {
    playbackCleanup();
    playbackCleanup = null;
  }
  if (sharedAudioEl) {
    sharedAudioEl.pause();
    sharedAudioEl.currentTime = 0;
  }
  if (currentObjectUrl) {
    URL.revokeObjectURL(currentObjectUrl);
    currentObjectUrl = null;
  }
}

function base64ToBlob(base64: string, mimeType: string): Blob {
  const binary = atob(base64);
  const len = binary.length;
  const bytes = new Uint8Array(len);
  for (let i = 0; i < len; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }
  return new Blob([bytes], { type: mimeType || "audio/wav" });
}

export interface PlayTtsOptions {
  onAmplitude?: (level: number) => void;
  onEnded?: () => void;
  onAutoplayBlocked?: () => void;
}

export async function playTtsWavBase64(
  audioBase64: string,
  mimeType = "audio/wav",
  options: PlayTtsOptions = {},
): Promise<boolean> {
  stopTtsPlayback();

  const audioEl = getOrCreateAudioElement();
  if (!audioEl) {
    options.onEnded?.();
    return false;
  }

  const analyser = ensureAnalyserConnected(audioEl);
  if (sharedAudioCtx && sharedAudioCtx.state === "suspended") {
    await sharedAudioCtx.resume().catch(() => {});
  }

  const blob = base64ToBlob(audioBase64, mimeType);
  const objectUrl = URL.createObjectURL(blob);
  currentObjectUrl = objectUrl;
  audioEl.muted = false;
  audioEl.src = objectUrl;

  const dataArray = analyser ? new Uint8Array(analyser.fftSize) : null;
  let finished = false;

  const finish = (invokeEnded: boolean) => {
    if (finished) return;
    finished = true;
    if (amplitudeRafId !== null) {
      cancelAnimationFrame(amplitudeRafId);
      amplitudeRafId = null;
    }
    options.onAmplitude?.(0);
    if (playbackCleanup) {
      playbackCleanup();
      playbackCleanup = null;
    }
    if (currentObjectUrl === objectUrl) {
      URL.revokeObjectURL(objectUrl);
      currentObjectUrl = null;
    }
    if (invokeEnded) {
      options.onEnded?.();
    }
  };

  const handleEnded = () => finish(true);
  const handleError = () => finish(true);
  audioEl.addEventListener("ended", handleEnded);
  audioEl.addEventListener("error", handleError);

  playbackCleanup = () => {
    audioEl.removeEventListener("ended", handleEnded);
    audioEl.removeEventListener("error", handleError);
  };

  const pumpAmplitude = () => {
    if (finished) return;
    if (analyser && dataArray) {
      analyser.getByteTimeDomainData(dataArray);
      let sumSq = 0;
      for (let i = 0; i < dataArray.length; i += 1) {
        const centered = (dataArray[i] - 128) / 128;
        sumSq += centered * centered;
      }
      const rms = Math.min(1, Math.sqrt(sumSq / dataArray.length) * 3.2);
      options.onAmplitude?.(rms);
    } else {
      options.onAmplitude?.(0.35);
    }
    amplitudeRafId = requestAnimationFrame(pumpAmplitude);
  };

  try {
    await audioEl.play();
    pumpAmplitude();
    return true;
  } catch (err) {
    const isBlocked =
      err instanceof DOMException &&
      (err.name === "NotAllowedError" || err.name === "AbortError");
    if (isBlocked && options.onAutoplayBlocked) {
      finish(false);
      options.onAutoplayBlocked();
      return false;
    }
    finish(true);
    return false;
  }
}
