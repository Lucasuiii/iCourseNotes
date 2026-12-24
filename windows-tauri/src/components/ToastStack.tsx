import { AlertCircle, CheckCircle2, Info } from 'lucide-react';
import type { ToastMessage } from '../lib/types';

export function ToastStack({ toasts }: { toasts: ToastMessage[] }) {
  if (toasts.length === 0) return null;
  return (
    <div className="toast-stack" role="status" aria-live="polite">
      {toasts.map((toast) => (
        <div key={toast.id} className={`toast-item ${toast.kind}`}>
          {toast.kind === 'error' ? (
            <AlertCircle size={14} />
          ) : toast.kind === 'success' ? (
            <CheckCircle2 size={14} />
          ) : (
            <Info size={14} />
          )}
          <span>{toast.text}</span>
        </div>
      ))}
    </div>
  );
}
