/**
 * MediaRecorder wrapper negotiating MIME priority and avoiding timeslice fragmentation.
 */

export const AUDIO_MIME_PRIORITY = [
  "audio/webm;codecs=opus",
  "audio/webm",
  "audio/ogg;codecs=opus",
  "audio/mp4",
] as const;

export function negotiateAudioMimeType(): string | undefined {
  if (typeof MediaRecorder === "undefined" || typeof MediaRecorder.isTypeSupported !== "function") {
    return undefined;
  }
  for (const mime of AUDIO_MIME_PRIORITY) {
    if (MediaRecorder.isTypeSupported(mime)) {
      return mime;
    }
  }
  return undefined;
}

export function extensionForMimeType(mimeType: string): string {
  const lower = mimeType.toLowerCase();
  if (lower.includes("ogg")) return "ogg";
  if (lower.includes("mp4")) return "mp4";
  return "webm";
}

export interface RecordedAudioClip {
  blob: Blob;
  mimeType: string;
  filename: string;
}

export class TurnAudioRecorder {
  private recorder: MediaRecorder | null = null;
  private chunks: BlobPart[] = [];
  private discarded = false;
  private activeMimeType = "audio/webm";
  private stopResolver: ((clip: RecordedAudioClip | null) => void) | null = null;

  start(stream: MediaStream): void {
    this.discard();
    if (typeof MediaRecorder === "undefined") {
      return;
    }

    this.chunks = [];
    this.discarded = false;
    const preferred = negotiateAudioMimeType();
    this.recorder = preferred
      ? new MediaRecorder(stream, { mimeType: preferred })
      : new MediaRecorder(stream);
    this.activeMimeType = this.recorder.mimeType || preferred || "audio/webm";

    this.recorder.ondataavailable = (evt: BlobEvent) => {
      if (!this.discarded && evt.data && evt.data.size > 0) {
        this.chunks.push(evt.data);
      }
    };

    this.recorder.onstop = () => {
      const resolve = this.stopResolver;
      this.stopResolver = null;
      const recordedChunks = this.chunks;
      const wasDiscarded = this.discarded;
      const mime = this.recorder?.mimeType || this.activeMimeType;
      this.chunks = [];
      this.recorder = null;

      if (!resolve) return;
      if (wasDiscarded || recordedChunks.length === 0) {
        resolve(null);
        return;
      }
      const blob = new Blob(recordedChunks, { type: mime });
      if (blob.size === 0) {
        resolve(null);
        return;
      }
      resolve({
        blob,
        mimeType: mime,
        filename: `answer.${extensionForMimeType(mime)}`,
      });
    };

    // Spec requirement: call start() without a timeslice argument
    this.recorder.start();
  }

  isActive(): boolean {
    return this.recorder !== null && this.recorder.state === "recording";
  }

  async stopAndCollect(): Promise<RecordedAudioClip | null> {
    if (!this.recorder) {
      return null;
    }
    const rec = this.recorder;
    if (rec.state === "inactive") {
      this.recorder = null;
      return null;
    }
    return new Promise<RecordedAudioClip | null>((resolve) => {
      this.stopResolver = resolve;
      rec.onerror = () => {
        if (this.stopResolver) {
          const finish = this.stopResolver;
          this.stopResolver = null;
          this.chunks = [];
          this.recorder = null;
          finish(null);
        }
      };
      try {
        rec.stop();
      } catch {
        if (this.stopResolver) {
          const finish = this.stopResolver;
          this.stopResolver = null;
          this.chunks = [];
          this.recorder = null;
          finish(null);
        }
      }
    });
  }

  discard(): void {
    this.discarded = true;
    this.chunks = [];
    if (this.recorder && this.recorder.state !== "inactive") {
      try {
        this.recorder.stop();
      } catch {
        // Ignore stop errors if stream tracks already ended
      }
    }
    if (this.stopResolver) {
      const resolve = this.stopResolver;
      this.stopResolver = null;
      resolve(null);
    }
    this.recorder = null;
  }
}
