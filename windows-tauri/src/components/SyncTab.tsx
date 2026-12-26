import type { SyncWorkspace } from '../hooks/useSyncWorkspace';
import { type RecognitionMonitor, useSyncStatus } from '../lib/recognitionMonitor';
import type { NoteMeta } from '../lib/types';
import { SyncView } from '../views/SyncView';

interface SyncTabProps {
  monitor: RecognitionMonitor;
  sync: SyncWorkspace;
  workspaceMode?: 'personal' | 'project';
  repository: string;
  notes: NoteMeta[];
  onGoToNote: (noteId: string) => void;
}

export function SyncTab({
  monitor,
  sync,
  workspaceMode,
  repository,
  notes,
  onGoToNote,
}: SyncTabProps) {
  const syncStatus = useSyncStatus(monitor);
  return (
    <SyncView
      workspaceMode={workspaceMode}
      repository={repository}
      queue={syncStatus}
      notes={notes}
      syncing={sync.syncing}
      mcpStatus={sync.mcpStatus}
      mcpBusy={sync.mcpBusy}
      onRefreshMcp={() => void sync.refreshMcp()}
      onInstallMcp={(agentId, label) => void sync.installMcp(agentId, label)}
      onUninstallMcp={(agentId, label) => void sync.uninstallMcp(agentId, label)}
      onSyncNotes={(opts) => void sync.syncNotes(opts)}
      onOpenBatchReview={sync.openBatchReview}
      onOpenCompare={(noteId) => void sync.openCompare(noteId)}
      onBatchPublish={(noteIds) => void sync.batchPublish(noteIds)}
      onOpenLocalTitles={() => void sync.openLocalTitles()}
      onGoToNote={onGoToNote}
    />
  );
}
