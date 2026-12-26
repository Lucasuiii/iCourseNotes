import type { RecognitionActions } from '../hooks/useRecognitionActions';
import {
  type RecognitionMonitor,
  useHardwareHistory,
  useQueueSnapshot,
} from '../lib/recognitionMonitor';
import { RecognizeView } from '../views/RecognizeView';
import { HardwarePanel } from './HardwarePanel';

function RecognizeHardwarePanel({ monitor }: { monitor: RecognitionMonitor }) {
  const history = useHardwareHistory(monitor);
  return <HardwarePanel history={history} />;
}

interface RecognizeTabProps {
  monitor: RecognitionMonitor;
  recognition: RecognitionActions;
  primaryModelName: string;
  workspaceMode?: 'personal' | 'project';
  onOpenCoursePicker: () => void;
  onOpenMaterials: (courseId: string) => void;
  onGoToNote: (noteId: string) => void;
}

export function RecognizeTab({
  monitor,
  recognition,
  primaryModelName,
  workspaceMode,
  onOpenCoursePicker,
  onOpenMaterials,
  onGoToNote,
}: RecognizeTabProps) {
  const queue = useQueueSnapshot(monitor);
  return (
    <RecognizeView
      queue={queue}
      hardwareSlot={<RecognizeHardwarePanel monitor={monitor} />}
      primaryModelName={primaryModelName}
      workspaceMode={workspaceMode}
      scanning={recognition.scanning}
      onScan={() => void recognition.scanQueue()}
      onOpenCoursePicker={onOpenCoursePicker}
      onImportAudio={() => void recognition.importAudio()}
      onEnqueue={(lectureIds) => void recognition.enqueueLectures(lectureIds)}
      onPause={() => void recognition.pauseQueue()}
      onResume={() => void recognition.resumeQueue()}
      onOpenMaterials={onOpenMaterials}
      onGoToNote={onGoToNote}
    />
  );
}
