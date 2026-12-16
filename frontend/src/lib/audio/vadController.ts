import { MicVAD } from "@ricky0123/vad-web";

import { computeRmsAmplitude } from "./pcmWorklet";

export const SILERO_REDEMPTION_MS = 800;

export interface VadControllerCallbacks {
  onSpeechStart: () => void;
  onSpeechEnd: () => void;
  onAmplitude?: (level: number) => void;
}

export interface VadController {
  stream: MediaStream;
  setMuted: (muted: boolean) => Promise<void>;
  destroy: () => Promise<void>;
}

export class MicPermissionDeniedError extends Error {
  constructor(message = "Microphone permission was denied.") {
    super(message);
    this.name = "MicPermissionDeniedError";
  }
}

export async function createVadController(
  callbacks: VadControllerCallbacks,
): Promise<VadController> {
  if (
    typeof navigator === "undefined" ||
    !navigator.mediaDevices ||
    typeof navigator.mediaDevices.getUserMedia !== "function"
  ) {
    throw new MicPermissionDeniedError(
      "Microphone capture is unavailable. Open Chisel via http://localhost:5173 or switch to Text Mode.",
    );
  }

  let stream: MediaStream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        echoCancellation: true,
        autoGainControl: true,
        noiseSuppression: true,
      },
    });
  } catch (err) {
    const msg =
      err instanceof DOMException && err.name === "NotAllowedError"
        ? "Microphone access was blocked. Allow microphone permission in your browser or switch to Text Mode."
        : "Could not access a microphone. Check your audio input device or switch to Text Mode.";
    throw new MicPermissionDeniedError(msg);
  }

  let muted = true;
  let destroyed = false;

  let vad: MicVAD;
  try {
    vad = await MicVAD.new({
      model: "v5",
      redemptionMs: SILERO_REDEMPTION_MS,
      baseAssetPath: "/libs/",
      onnxWASMBasePath: "/libs/",
      startOnLoad: false,
      getStream: async () => stream,
      // Keep the shared MediaStream alive across AI_SPEAKING / listening turns
      pauseStream: async () => {},
      resumeStream: async () => stream,
      onSpeechStart: () => {
        if (!muted && !destroyed) {
          callbacks.onSpeechStart();
        }
      },
      onSpeechEnd: () => {
        if (!muted && !destroyed) {
          callbacks.onSpeechEnd();
        }
      },
      onFrameProcessed: (_probs, frame) => {
        if (!muted && !destroyed && callbacks.onAmplitude) {
          callbacks.onAmplitude(computeRmsAmplitude(frame));
        }
      },
    });
  } catch (err) {
    stream.getTracks().forEach((track) => track.stop());
    throw err;
  }

  return {
    stream,
    setMuted: async (nextMuted: boolean) => {
      if (destroyed) return;
      muted = nextMuted;
      if (nextMuted) {
        callbacks.onAmplitude?.(0);
        await vad.pause();
      } else {
        await vad.start();
      }
    },
    destroy: async () => {
      if (destroyed) return;
      destroyed = true;
      muted = true;
      callbacks.onAmplitude?.(0);
      try {
        await vad.destroy();
      } catch {
        // Ignore teardown errors if AudioContext already closed
      }
      stream.getTracks().forEach((track) => track.stop());
    },
  };
}
