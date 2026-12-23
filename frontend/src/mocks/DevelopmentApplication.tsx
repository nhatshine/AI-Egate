import { useState } from 'react';
import App from '../App';
import { createMockVerificationApi } from './browser';
import type { MockScenario } from '../api/types';
import { BrowserCameraProvider } from '../camera/BrowserCameraProvider';
import DevelopmentControls from './DevelopmentControls';
import type { DevelopmentMode } from './DevelopmentControls';
import type { VerificationApi } from '../api/types';
import { BackendVerificationApi } from '../api/BackendVerificationApi';

/** Chỉ được import khi Vite đang serve development, không nằm trong production bundle. */
export default function DevelopmentApplication() {
  const [configuration, setConfiguration] = useState<{ mode: DevelopmentMode; scenario: MockScenario; revision: number; api: VerificationApi }>(
    () => ({ mode: 'backend-ticket', scenario: 'ALL_PASS', revision: 0, api: new BackendVerificationApi() }));
  const [technical, setTechnical] = useState(false);
  // Singleton ở trên keyed App để không mất acquire queue khi đổi scenario.
  const [cameraProvider] = useState(() => new BrowserCameraProvider());
  const configure = (mode: DevelopmentMode, scenario: MockScenario) => setConfiguration((previous) => ({
    mode, scenario, revision: previous.revision + 1,
    api: mode === 'backend-ticket' ? new BackendVerificationApi() : createMockVerificationApi(scenario),
  }));
  return <App key={configuration.revision} api={configuration.api} cameraProvider={cameraProvider} technicalMode={technical} backendTicket={configuration.mode === 'backend-ticket'}
    developerControls={<DevelopmentControls mode={configuration.mode} onMode={(mode) => configure(mode, configuration.scenario)} scenario={configuration.scenario}
      onScenario={(scenario) => configure(configuration.mode, scenario)}
      technical={technical} onTechnical={setTechnical} />} />;
}
