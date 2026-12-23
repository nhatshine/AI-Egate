import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { RefObject } from 'react';
import { CameraError, cameraIssue } from '../camera/errors';
import type { CameraIssue, CameraProvider } from '../camera/types';
import { collectFrameBurst } from '../utils/collectFrameBurst';
import type { FrameBurst, FrameBurstMeasurement } from '../utils/collectFrameBurst';
export type { FrameBurst, FrameBurstMeasurement } from '../utils/collectFrameBurst';

/** State contains only measurements. Frame arrays belong to the caller until request completion. */
export function useFrameBurst(provider: CameraProvider, videoRef: RefObject<HTMLVideoElement | null>, scopeKey: string, stream: MediaStream | null) {
  const generation = useRef(0);
  const pending = useRef<AbortController | null>(null);
  const mounted = useRef(true);
  const [running, setRunning] = useState(false);
  const [progress, setProgress] = useState(0);
  const [measurement, setMeasurement] = useState<FrameBurstMeasurement | null>(null);
  const [issue, setIssue] = useState<CameraIssue | null>(null);
  const invalidate = useCallback(() => { ++generation.current; pending.current?.abort(); pending.current = null; }, []);
  const cancel = useCallback(() => {
    invalidate();
    if (mounted.current) { setRunning(false); setProgress(0); setMeasurement(null); setIssue(null); }
  }, [invalidate]);
  useLayoutEffect(() => { cancel(); }, [cancel, provider, scopeKey, stream]);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; invalidate(); };
  }, [invalidate]);

  const collect = async (): Promise<FrameBurst | null> => {
    if (pending.current || !mounted.current) return null;
    const video = videoRef.current;
    if (!video || !stream) { setIssue(cameraIssue('CAMERA_NOT_ACTIVE')); return null; }
    const abort = new AbortController(); pending.current = abort;
    const attempt = ++generation.current; const started = performance.now();
    const current = () => mounted.current && generation.current === attempt && !abort.signal.aborted;
    setRunning(true); setProgress(0); setMeasurement(null); setIssue(null);
    const timer = globalThis.setInterval(() => { if (current()) setProgress(Math.min(1, (performance.now() - started) / 4000)); }, 100);
    try {
      const burst = await collectFrameBurst(video, (signal) => provider.captureFrame(video, signal,
        { maxWidth: 640, maxHeight: 480, mimeType: 'image/jpeg', quality: 0.8 }), abort.signal);
      if (!current()) { burst.frames.length = 0; return null; }
      setMeasurement(burst.measurement); setProgress(1);
      return burst;
    } catch (error) {
      if (current()) setIssue(cameraIssue(error instanceof CameraError ? error.code : 'CAPTURE_FAILED'));
      return null;
    } finally {
      globalThis.clearInterval(timer);
      if (pending.current === abort) { pending.current = null; if (mounted.current) setRunning(false); }
    }
  };
  return { collect, cancel, running, progress, measurement, issue };
}
