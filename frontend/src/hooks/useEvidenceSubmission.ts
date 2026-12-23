import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { recoveryActionFor } from '../api/errorMapping';
import type { VerificationState } from '../state/verificationReducer';
import type { VerificationController } from '../state/VerificationController';
import type { useFrameCapture } from './useFrameCapture';
import type { useFrameBurst } from './useFrameBurst';

/** Owns one transient capture -> request operation. Image bytes never enter component state. */
export function useEvidenceSubmission(state: VerificationState, controller: VerificationController,
  capture: ReturnType<typeof useFrameCapture>, burst: ReturnType<typeof useFrameBurst>) {
  const active = useRef<object | null>(null);
  const mounted = useRef(true);
  const [acquiring, setAcquiring] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const cancel = useCallback(() => { active.current = null; setAcquiring(false); setNotice(null); }, []);
  useLayoutEffect(cancel, [cancel, state.generation, state.session?.sessionId, state.session?.currentStep]);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; active.current = null; }; }, []);

  const submit = async () => {
    if (!controller.ensureActive()) return;
    const before = controller.getSnapshot(); const session = before.session;
    if (active.current || before.request || !session || session.source !== 'backend' || session.sessionStatus !== 'ACTIVE' || session.currentStep === 'result') return;
    if (before.issue && (recoveryActionFor(before.issue) !== 'capture' || !controller.prepareRetry())) return;
    const token = {}; active.current = token; setAcquiring(true); setNotice(null);
    const current = () => {
      const now = controller.getSnapshot();
      return mounted.current && active.current === token && now.generation === before.generation
        && now.session?.sessionId === session.sessionId && now.session.currentStep === session.currentStep && now.session.sessionStatus === 'ACTIVE';
    };
    try {
      if (session.currentStep === 'face' && session.livenessStatus !== 'PASSED') {
        const result = await burst.collect();
        if (!result) return;
        try {
          if (!current()) return;
          if (result.frames.length === 0) { setNotice('Không thu được JPEG hợp lệ trong 4 giây. Kiểm tra camera rồi thu lại.'); return; }
          await controller.verify({ kind: 'liveness-frames', frames: result.frames });
        } finally { result.frames.length = 0; }
      } else {
        const frame = await capture.capture(session.currentStep === 'face'
          ? { maxWidth: 640, maxHeight: 480, mimeType: 'image/jpeg', quality: 0.8 } : undefined);
        if (frame && current()) await controller.verify({ kind: session.currentStep === 'face' ? 'face-image' : 'qr-image', image: frame.blob });
      }
    } finally {
      if (mounted.current && active.current === token) { active.current = null; setAcquiring(false); }
    }
  };
  return { submit, cancel, acquiring, notice, locked: () => active.current !== null };
}
