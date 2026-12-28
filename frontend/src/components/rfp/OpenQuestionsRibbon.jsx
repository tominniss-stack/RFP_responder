import React from 'react';
import { CheckCircle2, ChevronDown, ChevronUp, CornerDownRight, Loader2, PenLine } from 'lucide-react';

export default function OpenQuestionsRibbon({ questions, sections, expanded, onToggle, inputs, onInputChange, resolving, onResolve, onJump, canEdit = true }) {
  if (questions.length === 0) {
    return (
      <div className="mb-6 border-l-2 border-success pl-4 py-2 flex items-center justify-between text-sm" role="status">
        <div className="flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 text-success flex-shrink-0" aria-hidden="true" />
          <span className="font-semibold text-ink">All information gaps resolved</span>
          <span className="hidden md:inline text-ink-muted">— no missing-data markers across generated drafts.</span>
        </div>
        <span className="text-xs text-ink-muted font-mono">0 open</span>
      </div>
    );
  }

  return (
    <section className="mb-6 border-l-2 border-warning bg-surface border-y border-r border-y-border border-r-border rounded-r-lg text-ink p-5" aria-labelledby="oq-heading">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h2 id="oq-heading" className="text-base font-bold tracking-tight text-ink">
            {questions.length} open information gap{questions.length === 1 ? '' : 's'} need{questions.length === 1 ? 's' : ''} attention
          </h2>
          <p className="text-sm text-ink-muted mt-0.5">Missing facts or strategic decisions were flagged.{canEdit && ' Add a resolution to clear the marker and regenerate the section.'}</p>
        </div>
        <button type="button" onClick={onToggle} className="btn-icon" aria-expanded={expanded} aria-controls="oq-list" aria-label={expanded ? 'Collapse open questions' : 'Expand open questions'}>
          {expanded ? <ChevronUp className="w-5 h-5" aria-hidden="true" /> : <ChevronDown className="w-5 h-5" aria-hidden="true" />}
        </button>
      </div>

      {expanded && (
        <ul id="oq-list" className="mt-4 pt-2 border-t border-border divide-y divide-border">
          {questions.map((q) => {
            const targetSec = sections.find((s) => s.id === q.section_id);
            const secLabel = targetSec ? targetSec.heading : `Section #${q.section_id}`;
            const isResolving = Boolean(resolving[q.id]);
            const inputId = `res-input-${q.id}`;
            return (
              <li key={q.id} className="py-4 first:pt-3 last:pb-1">
                <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-1 mb-1.5">
                  <button type="button" onClick={() => onJump(q.section_id)} className="inline-flex items-center gap-1 text-xs font-semibold text-accent underline underline-offset-2 self-start">
                    <CornerDownRight className="w-3.5 h-3.5" aria-hidden="true" />
                    <span>Jump to {secLabel}</span>
                  </button>
                  <span className="text-xs text-ink-muted font-mono">Q#{q.id}</span>
                </div>
                <blockquote className="text-sm font-medium text-ink mb-3 pl-3 border-l border-border-strong">{q.question}</blockquote>
                {canEdit && <>
                <label htmlFor={inputId} className="field-label">
                  Resolution &amp; evidence
                </label>
                <textarea
                  id={inputId}
                  rows={2}
                  value={inputs[q.id] || ''}
                  onChange={(e) => onInputChange(q.id, e.target.value)}
                  placeholder="Enter the facts, team decision, or client evidence that resolves this gap…"
                  className="input-field"
                />
                <div className="flex justify-end mt-2">
                  <button type="button" onClick={() => onResolve(q.id, q.section_id)} disabled={isResolving || !(inputs[q.id] || '').trim()} className="btn-primary text-xs">
                    {isResolving ? <Loader2 className="w-3.5 h-3.5 animate-spin" aria-hidden="true" /> : <PenLine className="w-3.5 h-3.5" aria-hidden="true" />}
                    <span>{isResolving ? 'Resolving & regenerating…' : 'Resolve & regenerate section'}</span>
                  </button>
                </div>
                </>}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
