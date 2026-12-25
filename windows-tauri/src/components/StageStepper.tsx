import { Check } from 'lucide-react';

const CAMPUS_STEPS = ['获取', '切分', '课件', '识别', '摘要', '校验', '审核'];
const FILE_STEPS = ['导入', '切分', '识别', '完成'];

interface StageStepperProps {
  kind: 'campus' | 'file';
  activeIndex: number;
  failed?: boolean;
  completed?: boolean;
}

export function StageStepper({ kind, activeIndex, failed, completed }: StageStepperProps) {
  const steps = kind === 'file' ? FILE_STEPS : CAMPUS_STEPS;
  const safeIndex = Number.isFinite(activeIndex)
    ? Math.max(0, Math.min(steps.length - 1, Math.trunc(activeIndex)))
    : 0;

  return (
    <div className="stepper" style={{ gridTemplateColumns: `repeat(${steps.length}, 1fr)` }}>
      {steps.map((label, idx) => {
        const isDone = completed || idx < safeIndex;
        const isActive = !completed && idx === safeIndex;
        const isFailed = Boolean(failed && isActive);
        return (
          <div key={label} className="stepper-node">
            {idx > 0 && <span className={`stepper-line ${isDone || isActive ? 'done' : ''}`} />}
            <span className={`stepper-dot ${isFailed ? 'failed' : isDone ? 'done' : isActive ? 'active' : ''}`}>
              {isDone && !isFailed && <Check size={9} strokeWidth={3} color="var(--accent-ink)" />}
            </span>
            <span className={`stepper-label ${isDone ? 'done' : isActive ? 'active' : ''}`}>{label}</span>
          </div>
        );
      })}
    </div>
  );
}
