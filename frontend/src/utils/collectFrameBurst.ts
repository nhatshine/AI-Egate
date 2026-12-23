import { CameraError } from '../camera/errors.ts';
import type { CapturedFrame } from '../camera/types.ts';

export type BurstStopReason = 'duration' | 'frame-limit' | 'byte-limit' | 'image-limit';
export interface FrameBurstMeasurement {
  frameCount: number; elapsedMs: number; fps: number; totalBytes: number;
  width: number; height: number; requestedDurationMs: number; targetFps: number;
  stopReason: BurstStopReason; scheduler: 'video-frame' | 'animation-frame';
  sourceCallbacks: number; captureMs: number;
}
export interface FrameBurst { frames: Blob[]; measurement: FrameBurstMeasurement }
/** Browser timing boundary; injected clocks can exercise the real orchestration without a camera. */
export interface BurstEnvironment {
  now(): number;
  setTimer(callback: () => void, delayMs: number): number;
  clearTimer(handle: number): void;
  requestAnimationFrame(callback: FrameRequestCallback): number;
  cancelAnimationFrame(handle: number): void;
}
export interface BurstOptions {
  durationMs?: number; targetFps?: number; maxFrames?: number; maxImageBytes?: number; maxTotalBytes?: number;
  environment?: BurstEnvironment;
}
const browserEnvironment: BurstEnvironment = {
  now: () => performance.now(),
  setTimer: (callback, delay) => window.setTimeout(callback, delay),
  clearTimer: (handle) => globalThis.clearTimeout(handle),
  requestAnimationFrame: (callback) => globalThis.requestAnimationFrame(callback),
  cancelAnimationFrame: (handle) => globalThis.cancelAnimationFrame(handle),
};
const bounded = (value: number | undefined, fallback: number, maximum = fallback) =>
  Number.isFinite(value) && (value ?? 0) > 0 ? Math.min(value!, maximum) : fallback;

/** Only completed, unique JPEG frames count. Blobs remain in this transient return value. */
export function collectFrameBurst(video: HTMLVideoElement, capture: (signal?: AbortSignal) => Promise<CapturedFrame>,
  signal?: AbortSignal, options: BurstOptions = {}): Promise<FrameBurst> {
  const environment = options.environment ?? browserEnvironment;
  // Never prolong a low-FPS recording to fill the Backend's 150-frame allowance.
  const durationMs = bounded(options.durationMs, 4000, 5000);
  const targetFps = bounded(options.targetFps, 30, 120);
  const intervalMs = 1000 / targetFps;
  const pacingToleranceMs = Math.min(2, intervalMs / 10);
  const maxFrames = Math.floor(bounded(options.maxFrames, 150));
  const maxImageBytes = bounded(options.maxImageBytes, 5 * 1024 * 1024);
  const maxTotalBytes = bounded(options.maxTotalBytes, 30 * 1024 * 1024);
  const native = typeof video.requestVideoFrameCallback === 'function' && typeof video.cancelVideoFrameCallback === 'function';
  const scheduler = native ? 'video-frame' : 'animation-frame';
  const presentedFrames = () => {
    try {
      if (typeof video.getVideoPlaybackQuality !== 'function') throw new CameraError('CAPTURE_UNSUPPORTED');
      const { totalVideoFrames, droppedVideoFrames } = video.getVideoPlaybackQuality();
      if (!Number.isSafeInteger(totalVideoFrames) || !Number.isSafeInteger(droppedVideoFrames)
        || totalVideoFrames < 0 || droppedVideoFrames < 0 || droppedVideoFrames > totalVideoFrames) throw new CameraError('CAPTURE_UNSUPPORTED');
      return totalVideoFrames - droppedVideoFrames;
    } catch { throw new CameraError('CAPTURE_UNSUPPORTED'); }
  };
  return new Promise((resolve, reject) => {
    const frames: Blob[] = [];
    const abort = new AbortController();
    const started = environment.now(); const deadline = started + durationMs;
    let finished = false; let callbackId: number | null = null; let timer: number | null = null;
    let nextDue = started; let lastSource: number | null = null; let totalBytes = 0; let width = 0; let height = 0;
    let sourceCallbacks = 0; let captureMs = 0;
    const cleanup = () => {
      signal?.removeEventListener('abort', onAbort);
      if (timer !== null) environment.clearTimer(timer);
      if (callbackId !== null) {
        if (native) video.cancelVideoFrameCallback(callbackId); else environment.cancelAnimationFrame(callbackId);
      }
      callbackId = null; timer = null; abort.abort();
    };
    const fail = (error: unknown) => {
      if (finished) return;
      finished = true; cleanup(); frames.length = 0; reject(error);
    };
    const onAbort = () => fail(new CameraError('CAPTURE_CANCELLED'));
    const finish = (stopReason: BurstStopReason) => {
      if (finished) return;
      finished = true;
      const elapsedMs = Math.max(0, environment.now() - started);
      cleanup();
      resolve({ frames, measurement: { frameCount: frames.length, elapsedMs, fps: elapsedMs > 0 ? frames.length * 1000 / elapsedMs : 0,
        totalBytes, width, height, requestedDurationMs: durationMs, targetFps, stopReason, scheduler, sourceCallbacks, captureMs } });
    };
    const schedule = () => {
      if (finished) return;
      if (environment.now() >= deadline) { finish('duration'); return; }
      callbackId = native ? video.requestVideoFrameCallback((_time, metadata) => { void onFrame(metadata.mediaTime); })
        : environment.requestAnimationFrame(() => {
          try {
            const count = presentedFrames();
            if (lastSource !== null && count < lastSource) { fail(new CameraError('CAPTURE_UNSUPPORTED')); return; }
            void onFrame(count);
          } catch (error) { fail(error); }
        });
    };
    const onFrame = async (sourceTime: number) => {
      callbackId = null;
      if (finished) return;
      sourceCallbacks++;
      if (environment.now() >= deadline) { finish('duration'); return; }
      if (!Number.isFinite(sourceTime) || (lastSource !== null && sourceTime <= lastSource)) { schedule(); return; }
      const now = environment.now();
      if (now + pacingToleranceMs < nextDue) { schedule(); return; }
      // Anchor slots to the window, so callback jitter and slow encodes never accumulate drift.
      // Skip overdue slots rather than encoding a catch-up burst or repeating a source frame.
      nextDue = started + (Math.floor((now - started + pacingToleranceMs) / intervalMs) + 1) * intervalMs;
      lastSource = sourceTime;
      try {
        const captureStarted = environment.now();
        const frame = await capture(abort.signal);
        if (finished || abort.signal.aborted) return;
        captureMs += environment.now() - captureStarted;
        if (environment.now() > deadline) { finish('duration'); return; }
        if (frame.blob.type !== 'image/jpeg' || frame.blob.size <= 0 || frame.width <= 0 || frame.height <= 0
          || frame.width > 640 || frame.height > 480) throw new CameraError('CAPTURE_FAILED');
        if (frame.blob.size > maxImageBytes) { finish('image-limit'); return; }
        if (totalBytes + frame.blob.size > maxTotalBytes) { finish('byte-limit'); return; }
        frames.push(frame.blob); totalBytes += frame.blob.size; width = frame.width; height = frame.height;
        if (frames.length >= maxFrames) finish('frame-limit'); else schedule();
      } catch (error) { fail(error); }
    };
    if (signal?.aborted) { onAbort(); return; }
    // Establish a baseline before the window: an existing picture and playback-clock ticks are not new frames.
    if (!native) {
      try { lastSource = presentedFrames(); } catch (error) { fail(error); return; }
    }
    signal?.addEventListener('abort', onAbort, { once: true });
    timer = environment.setTimer(() => finish('duration'), durationMs);
    schedule();
  });
}
