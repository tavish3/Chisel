/**
 * AudioWorklet & 16kHz PCM utilities for Silero VAD and AcousticRing metering.
 */

export const TARGET_PCM_SAMPLE_RATE = 16000;
export const PCM_METER_PROCESSOR_NAME = "chisel-pcm-meter-processor";

export function computeRmsAmplitude(samples: Float32Array): number {
  if (samples.length === 0) return 0;
  let sumSq = 0;
  for (let i = 0; i < samples.length; i += 1) {
    const s = samples[i];
    sumSq += s * s;
  }
  const rms = Math.sqrt(sumSq / samples.length);
  return Math.min(1, rms * 4.0);
}

export function downsampleTo16kPcm(
  input: Float32Array,
  inputSampleRate: number,
): Int16Array {
  if (inputSampleRate <= 0 || input.length === 0) {
    return new Int16Array(0);
  }
  if (inputSampleRate === TARGET_PCM_SAMPLE_RATE) {
    const out = new Int16Array(input.length);
    for (let i = 0; i < input.length; i += 1) {
      const clamped = Math.max(-1, Math.min(1, input[i]));
      out[i] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff;
    }
    return out;
  }

  const ratio = inputSampleRate / TARGET_PCM_SAMPLE_RATE;
  const newLength = Math.max(1, Math.round(input.length / ratio));
  const out = new Int16Array(newLength);
  for (let i = 0; i < newLength; i += 1) {
    const start = Math.floor(i * ratio);
    const end = Math.min(input.length, Math.floor((i + 1) * ratio));
    let sum = 0;
    let count = 0;
    for (let j = start; j < end; j += 1) {
      sum += input[j];
      count += 1;
    }
    const sample = count > 0 ? sum / count : input[Math.min(start, input.length - 1)];
    const clamped = Math.max(-1, Math.min(1, sample));
    out[i] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff;
  }
  return out;
}

export interface MicLevelMonitor {
  stop: () => void;
}

export function createMicAnalyserMonitor(
  stream: MediaStream,
  onLevel: (amplitude: number) => void,
): MicLevelMonitor {
  const Ctx =
    typeof window !== "undefined"
      ? window.AudioContext ||
        (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext
      : undefined;

  if (!Ctx) {
    return { stop: () => onLevel(0) };
  }

  const ctx = new Ctx();
  const source = ctx.createMediaStreamSource(stream);
  const analyser = ctx.createAnalyser();
  analyser.fftSize = 256;
  source.connect(analyser);

  const buf = new Float32Array(analyser.fftSize);
  let stopped = false;
  let rafId: number | null = null;

  const tick = () => {
    if (stopped) return;
    analyser.getFloatTimeDomainData(buf);
    onLevel(computeRmsAmplitude(buf));
    rafId = requestAnimationFrame(tick);
  };
  tick();

  return {
    stop: () => {
      stopped = true;
      if (rafId !== null) {
        cancelAnimationFrame(rafId);
        rafId = null;
      }
      source.disconnect();
      onLevel(0);
      void ctx.close().catch(() => {});
    },
  };
}
