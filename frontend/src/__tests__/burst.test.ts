import test from 'node:test';
import assert from 'node:assert/strict';
import type { CapturedFrame } from '../camera/types.ts';
import { captureVideoFrame } from '../utils/captureFrame.ts';

const burstModule = await import('../utils/collectFrameBurst.ts').catch(() => null);
const collect = (...args: Parameters<NonNullable<typeof burstModule>['collectFrameBurst']>) => {
  assert.ok(burstModule, 'The burst collector must exist');
  return burstModule.collectFrameBurst(...args);
};

function fixture(native = true) {
  let now = 0; let id = 0; let totalVideoFrames = 0; let droppedVideoFrames = 0;
  const timers = new Map<number, { at: number; callback: () => void }>();
  const callbacks = new Map<number, (time: number, metadata: VideoFrameCallbackMetadata) => void>();
  const animation = new Map<number, FrameRequestCallback>();
  const video = { getVideoPlaybackQuality: () => ({ totalVideoFrames, droppedVideoFrames }), readyState: 2, videoWidth: 640, videoHeight: 480, currentTime: 0,
    ...(native ? { requestVideoFrameCallback: (callback: (time: number, metadata: VideoFrameCallbackMetadata) => void) => {
      callbacks.set(++id, callback); return id;
    }, cancelVideoFrameCallback: (handle: number) => { callbacks.delete(handle); } } : {}),
  } as unknown as HTMLVideoElement;
  const environment = {
    now: () => now,
    setTimer: (callback: () => void, delay: number) => { timers.set(++id, { at: now + delay, callback }); return id; },
    clearTimer: (handle: number) => { timers.delete(handle); },
    requestAnimationFrame: (callback: FrameRequestCallback) => { animation.set(++id, callback); return id; },
    cancelAnimationFrame: (handle: number) => { animation.delete(handle); },
  };
  const flush = async () => { for (let n = 0; n < 8; n++) await Promise.resolve(); };
  const advance = async (time: number) => {
    for (;;) {
      const next = [...timers].filter(([, task]) => task.at <= time).sort((a, b) => a[1].at - b[1].at)[0];
      if (!next) break;
      now = next[1].at; timers.delete(next[0]); next[1].callback(); await flush();
    }
    now = time; await flush();
  };
  const frame = async (time: number, source: number, presented?: { total: number; dropped: number }) => {
    await advance(time); video.currentTime = source; totalVideoFrames = presented?.total ?? Math.round(source * 30); droppedVideoFrames = presented?.dropped ?? 0;
    const nativeCallbacks = [...callbacks.values()]; callbacks.clear();
    const rafCallbacks = [...animation.values()]; animation.clear();
    nativeCallbacks.forEach((callback) => callback(now, { mediaTime: source, presentedFrames: Math.round(source * 30) } as VideoFrameCallbackMetadata));
    rafCallbacks.forEach((callback) => callback(now)); await flush();
  };
  return { environment, video, advance, frame, flush, pending: () => timers.size + callbacks.size + animation.size };
}
const encoded = (text = 'jpeg'): CapturedFrame => ({ blob: new Blob([text], { type: 'image/jpeg' }), width: 640, height: 480 });

// Counting scheduled callbacks instead of completed JPEGs breaks this accounting test.
test('burst reports completed JPEGs over actual monotonic elapsed time and preserves order', async () => {
  const f = fixture(); let index = 0;
  const result = collect(f.video, async () => encoded(String(++index)), undefined, { environment: f.environment });
  await f.frame(100, 1); await f.frame(200, 2); await f.frame(300, 3); await f.advance(4000);
  const { frames, measurement } = await result;
  assert.deepEqual(await Promise.all(frames.map((blob) => blob.text())), ['1', '2', '3']);
  assert.equal(measurement.frameCount, 3); assert.equal(measurement.elapsedMs, 4000);
  assert.equal(measurement.fps, 0.75); assert.equal(measurement.targetFps, 30);
  assert.equal(measurement.totalBytes, 3); assert.equal(measurement.scheduler, 'video-frame');
  assert.equal(measurement.stopReason, 'duration'); assert.equal(f.pending(), 0);
  assert.ok(!Object.values(measurement).some((value) => value instanceof Blob));
});

test('one encode at a time, duplicate source frames skipped, late completion excluded', async () => {
  const f = fixture(); let active = 0; let peak = 0; let count = 0;
  const result = collect(f.video, () => {
    active++; peak = Math.max(peak, active); const value = ++count;
    return new Promise<CapturedFrame>((resolve) => f.environment.setTimer(() => { active--; resolve(encoded(String(value))); }, 150));
  }, undefined, { environment: f.environment, durationMs: 500 });
  await f.frame(10, 1); await f.frame(50, 2); await f.frame(170, 1);
  await f.frame(200, 3); await f.frame(400, 4); await f.advance(500);
  const resultValue = await result;
  assert.equal(peak, 1); assert.deepEqual(await Promise.all(resultValue.frames.map((blob) => blob.text())), ['1', '2']);
  assert.equal(resultValue.measurement.fps, 4); await f.advance(600);
  assert.equal(resultValue.frames.length, 2); assert.equal(f.pending(), 0);
});

test('stalled video terminates on deadline without a source callback', async () => {
  const f = fixture(); const result = collect(f.video, async () => encoded(), undefined, { environment: f.environment });
  await f.advance(4000); assert.equal((await result).measurement.frameCount, 0); assert.equal(f.pending(), 0);
});

test('rAF fallback captures only newly presented frame counts', async () => {
  const f = fixture(false); const result = collect(f.video, async () => encoded(), undefined, { environment: f.environment, durationMs: 100 });
  await f.frame(10, 1); await f.frame(20, 1); await f.frame(40, 2); await f.advance(100);
  assert.equal((await result).measurement.frameCount, 2); assert.equal((await result).measurement.scheduler, 'animation-frame');
});

for (const [options, expectedCount, reason] of [
  [{ maxFrames: 2 }, 2, 'frame-limit'],
  [{ maxTotalBytes: 3 }, 1, 'byte-limit'],
  [{ maxImageBytes: 1 }, 0, 'image-limit'],
] as const) {
  test(`burst enforces ${reason} before retaining an excess frame`, async () => {
    const f = fixture(); const result = collect(f.video, async () => encoded('ab'), undefined, { ...options, targetFps: 120, environment: f.environment });
    await f.frame(10, 1); await f.frame(20, 2); await f.frame(30, 3);
    const value = await result;
    assert.equal(value.frames.length, expectedCount); assert.equal(value.measurement.stopReason, reason); assert.equal(f.pending(), 0);
  });
}

test('abort discards retained frames and ignores late encoding completion', async () => {
  const f = fixture(); const abort = new AbortController(); let next = 0; let resolveLate!: (frame: CapturedFrame) => void;
  const result = collect(f.video, async () => ++next === 1 ? encoded() : new Promise<CapturedFrame>((resolve) => { resolveLate = resolve; }), abort.signal, { targetFps: 120, environment: f.environment });
  const rejected = assert.rejects(result, (error: unknown) => (error as { code?: string }).code === 'CAPTURE_CANCELLED');
  await f.frame(10, 1); await f.frame(20, 2); abort.abort(); await rejected;
  resolveLate(encoded()); await f.flush(); assert.equal(f.pending(), 0);
});

test('capture draws source pixels directly at 640 by 360 and JPEG quality .8', async () => {
  const video = { readyState: 2, videoWidth: 1920, videoHeight: 1080 } as HTMLVideoElement;
  let drawn: unknown[] = []; let outputType = ''; let quality = 0;
  const canvas = { width: 0, height: 0, getContext: () => ({ drawImage: (...args: unknown[]) => { drawn = args; } }),
    toBlob: (callback: BlobCallback, type: string, value: number) => { outputType = type; quality = value; callback(new Blob(['jpeg'], { type })); },
  } as unknown as HTMLCanvasElement;
  const frame = await captureVideoFrame(video, () => canvas, undefined, { maxWidth: 640, maxHeight: 480, mimeType: 'image/jpeg', quality: 0.8 });
  assert.deepEqual(drawn, [video, 0, 0, 640, 360]); assert.equal(frame.width, 640); assert.equal(frame.height, 360);
  assert.equal(outputType, 'image/jpeg'); assert.equal(quality, 0.8); assert.equal(canvas.width, 0);
});

// Dropping capture options at the provider boundary would violate JPEG size/quality constraints.
test('camera provider forwards bounded JPEG capture options without changing stream ownership', async () => {
  const { BrowserCameraProvider } = await import('../camera/BrowserCameraProvider.ts');
  const track = { readyState: 'live', addEventListener() {}, removeEventListener() {}, stop() {} };
  const stream = { getTracks: () => [track], getVideoTracks: () => [track] } as unknown as MediaStream;
  const media = new EventTarget() as EventTarget & Pick<MediaDevices, 'getUserMedia' | 'enumerateDevices'>;
  media.getUserMedia = async () => stream; media.enumerateDevices = async () => [];
  let quality = 0;
  const camera = new BrowserCameraProvider({ isSecure: () => true, mediaDevices: () => media,
    createCanvas: () => ({ width: 0, height: 0, getContext: () => ({ drawImage() {} }),
      toBlob: (callback: BlobCallback, type: string, value: number) => { quality = value; callback(new Blob(['jpeg'], { type })); },
    }) as unknown as HTMLCanvasElement,
  });
  await camera.startCamera('FACE');
  const video = { readyState: 2, videoWidth: 1920, videoHeight: 1080, srcObject: stream } as HTMLVideoElement;
  const frame = await camera.captureFrame(video, undefined, { maxWidth: 640, maxHeight: 480, mimeType: 'image/jpeg', quality: 0.8 });
  assert.equal(frame.width, 640); assert.equal(frame.height, 360); assert.equal(quality, 0.8);
  assert.equal(camera.getCameraStatus().stream, stream); camera.stopCamera();
});

test('collector enforces hard 150-frame limit even when caller asks for more', async () => {
  const f = fixture(); const result = collect(f.video, async () => encoded(), undefined, { maxFrames: 500, targetFps: 120, environment: f.environment });
  for (let n = 1; n <= 151; n++) await f.frame(n * 10, n);
  const value = await result; assert.equal(value.frames.length, 150); assert.equal(value.measurement.stopReason, 'frame-limit');
});

for (const durationMs of [5000, 5001, 60_000]) {
  test(`capture window never exceeds five seconds when caller requests ${durationMs}ms`, async () => {
    const f = fixture(); let settled = false;
    const result = collect(f.video, async () => encoded(), undefined, { durationMs, environment: f.environment });
    void result.then(() => { settled = true; });
    await f.advance(4999); assert.equal(settled, false);
    await f.advance(5000); assert.equal(settled, true, 'the capture must finish at the five-second deadline even with no frames');
    const { measurement, frames } = await result;
    assert.equal(measurement.requestedDurationMs, 5000); assert.equal(measurement.elapsedMs, 5000);
    assert.equal(measurement.stopReason, 'duration'); assert.equal(frames.length, 0); assert.equal(f.pending(), 0);
  });
}

test('a slow webcam never extends the five-second window to fill 150 frames', async () => {
  const f = fixture(); let captures = 0; let settled = false;
  const result = collect(f.video, async () => { captures++; return encoded(); }, undefined,
    { durationMs: 60_000, maxFrames: 500, environment: f.environment });
  void result.then(() => { settled = true; });
  for (let n = 1; n < 50; n++) await f.frame(n * 100, n / 10);
  await f.advance(5000); assert.equal(settled, true, 'low FPS must not extend capture');
  const { measurement, frames } = await result;
  assert.equal(frames.length, 49); assert.equal(measurement.elapsedMs, 5000);
  assert.equal(measurement.stopReason, 'duration'); assert.equal(f.pending(), 0);
  await f.frame(5100, 5.1); assert.equal(captures, 49); assert.equal(frames.length, 49);
});

test('collector rejects a source frame revisited after another source frame', async () => {
  const f = fixture(); const result = collect(f.video, async () => encoded(), undefined, { durationMs: 100, targetFps: 120, environment: f.environment });
  await f.frame(10, 1); await f.frame(20, 2); await f.frame(30, 1); await f.advance(100);
  assert.equal((await result).frames.length, 2);
});

test('invalid JPEG output rejects the burst instead of returning partial image data', async () => {
  const f = fixture(); let n = 0;
  const result = collect(f.video, async () => ++n === 1 ? encoded() : { ...encoded(), blob: new Blob(['png'], { type: 'image/png' }) }, undefined, { targetFps: 120, environment: f.environment });
  const rejected = assert.rejects(result, (error: unknown) => (error as { code?: string }).code === 'CAPTURE_FAILED');
  await f.frame(10, 1); await f.frame(20, 2); await rejected; assert.equal(f.pending(), 0);
});

test('abort before capture never schedules or encodes a source frame', async () => {
  const f = fixture(); const abort = new AbortController(); abort.abort(); let captures = 0;
  await assert.rejects(collect(f.video, async () => { captures++; return encoded(); }, abort.signal, { environment: f.environment }),
    (error: unknown) => (error as { code?: string }).code === 'CAPTURE_CANCELLED');
  assert.equal(captures, 0); assert.equal(f.pending(), 0);
});

test('60fps source is sampled near 30fps throughout a full four-second window', async () => {
  const f = fixture(); const result = collect(f.video, async () => encoded(), undefined, { environment: f.environment });
  for (let n = 1; n < 240; n++) await f.frame(n * 1000 / 60, n / 60);
  await f.advance(4000);
  const { measurement } = await result;
  assert.ok(measurement.frameCount >= 119 && measurement.frameCount <= 121);
  assert.equal(measurement.elapsedMs, 4000); assert.equal(measurement.stopReason, 'duration');
  assert.ok(measurement.fps >= 29.75 && measurement.fps <= 30.25);
});

test('slightly jittered 30fps source does not lose every second frame to pacing', async () => {
  const f = fixture(); const result = collect(f.video, async () => encoded(), undefined, { environment: f.environment });
  for (let n = 1; n < 120; n++) await f.frame(n * 1000 / 30 + (n % 2 ? -0.8 : 0.8), n / 30);
  await f.advance(4000); const { measurement } = await result;
  assert.equal(measurement.frameCount, 119); assert.equal(measurement.elapsedMs, 4000); assert.equal(measurement.fps, 29.75);
});

test('60Hz rAF with a 10fps source counts about 40 distinct JPEGs in four seconds', async () => {
  const f = fixture(false); const result = collect(f.video, async () => encoded(), undefined, { environment: f.environment });
  for (let n = 1; n < 240; n++) await f.frame(n * 1000 / 60, n / 60, { total: Math.floor(n / 6), dropped: 0 });
  await f.advance(4000); const { measurement } = await result;
  assert.equal(measurement.frameCount, 39); assert.equal(measurement.elapsedMs, 4000);
  assert.equal(measurement.fps, 9.75); assert.equal(measurement.stopReason, 'duration');
});

test('advancing playback clock without new decoded frames yields zero JPEGs', async () => {
  const f = fixture(false); const result = collect(f.video, async () => encoded(), undefined, { environment: f.environment });
  for (let n = 1; n < 240; n++) await f.frame(n * 1000 / 60, n / 60, { total: 0, dropped: 0 });
  await f.advance(4000); const { measurement } = await result;
  assert.equal(measurement.frameCount, 0); assert.equal(measurement.fps, 0);
});

test('drop-only increments never create JPEG frames', async () => {
  const f = fixture(false); const result = collect(f.video, async () => encoded(), undefined, { environment: f.environment });
  await f.frame(10, 0.01, { total: 1, dropped: 0 });
  await f.frame(50, 0.05, { total: 2, dropped: 1 });
  await f.frame(100, 0.1, { total: 3, dropped: 2 });
  await f.frame(150, 0.15, { total: 4, dropped: 2 });
  await f.advance(4000); const { measurement } = await result;
  assert.equal(measurement.frameCount, 2); assert.equal(measurement.fps, 0.5);
});

test('fallback without a reliable frame counter rejects clearly before capturing', async () => {
  const f = fixture(false); Object.defineProperty(f.video, 'getVideoPlaybackQuality', { value: undefined }); let captures = 0;
  const result = collect(f.video, async () => { captures++; return encoded(); }, undefined, { environment: f.environment });
  const rejected = assert.rejects(result, (error: unknown) => (error as { code?: string }).code === 'CAPTURE_UNSUPPORTED');
  await f.frame(10, 1); await f.advance(4000); await rejected;
  assert.equal(captures, 0); assert.equal(f.pending(), 0);
});

for (const [total, dropped] of [[Number.NaN, 0], [1, 2], [-1, 0], [1.5, 0]] as const) {
  test(`fallback rejects malformed quality counters (${total}, ${dropped})`, async () => {
    const f = fixture(false); f.video.getVideoPlaybackQuality = () => ({ totalVideoFrames: total, droppedVideoFrames: dropped }) as VideoPlaybackQuality;
    const result = collect(f.video, async () => encoded(), undefined, { environment: f.environment });
    const rejected = assert.rejects(result, (error: unknown) => (error as { code?: string }).code === 'CAPTURE_UNSUPPORTED');
    await f.advance(4000); await rejected; assert.equal(f.pending(), 0);
  });
}
