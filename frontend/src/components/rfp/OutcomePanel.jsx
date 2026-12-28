import React from 'react';
import { CheckCircle2, Loader2, Save } from 'lucide-react';

const OPTIONS = [
  { id: 'won', label: 'Won', desc: 'Boosts future retrieval & voice learning', cls: 'bg-success text-ink-inverse border-success' },
  { id: 'lost', label: 'Lost', desc: 'Discounted in retrieval; actionable lessons highlighted', cls: 'bg-danger text-ink-inverse border-danger' },
  { id: 'pending', label: 'Pending decision', desc: 'Awaiting client', cls: 'bg-accent text-accent-ink border-accent' },
  { id: 'no decision', label: 'No decision', desc: 'Cancelled or shelved', cls: 'bg-ink text-ink-inverse border-ink' },
];

const FEEDBACK_CATEGORIES = [
  { value: '', label: 'Auto-detect (filter out price / incumbent noise)' },
  { value: 'actionable', label: 'Actionable lesson — apply on future bids' },
  { value: 'commercial_noise', label: 'Price / budget (ignore on future bids)' },
  { value: 'relationship_noise', label: 'Incumbent / relationship (ignore on future bids)' },
  { value: 'timing_scope', label: 'Timing / scope / cancelled (ignore on future bids)' },
  { value: 'unhelpful_other', label: 'Unhelpful / generic (ignore on future bids)' },
];

export default function OutcomePanel({
  selection,
  onSelect,
  feedback,
  onFeedbackChange,
  feedbackCategory = '',
  onFeedbackCategoryChange,
  learningNote = '',
  onLearningNoteChange,
  excludeFromLearning = false,
  onExcludeChange,
  saving,
  onSave,
  canEdit = true,
}) {
  return (
    <section className="card mb-6" aria-labelledby="outcome-heading">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 border-b border-border pb-3 mb-4">
        <div className="flex items-center gap-2">
          <CheckCircle2 className="w-5 h-5 text-accent" aria-hidden="true" />
          <h2 id="outcome-heading" className="text-base font-bold text-ink">
            Outcome &amp; feedback
          </h2>
        </div>
        <label className="inline-flex items-center gap-2 text-xs text-ink-muted cursor-pointer">
          <input
            type="checkbox"
            disabled={!canEdit}
            checked={Boolean(excludeFromLearning)}
            onChange={(e) => onExcludeChange?.(e.target.checked)}
            className="rounded border-border-strong text-accent focus:ring-accent"
          />
          <span>Exclude this RFP from learning</span>
        </label>
      </div>

      <fieldset className="mb-4">
        <legend className="field-label mb-2">Proposal outcome</legend>
        <div className="flex flex-wrap gap-2">
          {OPTIONS.map((opt) => {
            const active = selection === opt.id;
            return (
              <button
                key={opt.id}
                type="button"
                aria-pressed={active}
                disabled={!canEdit}
                onClick={() => onSelect(opt.id)}
                title={opt.desc}
                className={`px-3 py-1.5 rounded-md text-xs font-semibold border transition-colors ${active ? opt.cls : 'bg-surface text-ink border-border-strong hover:bg-surface-raised'}`}
              >
                {opt.label}
              </button>
            );
          })}
        </div>
      </fieldset>

      <div className="space-y-4">
        <div>
          <label htmlFor="outcome-feedback" className="field-label">
            Client feedback &amp; decision notes
          </label>
          <p className="help-text mb-2">
            Paste any feedback received. Price, incumbent, and timing reasons are logged for reference without nagging future bids.
          </p>
          <textarea
            id="outcome-feedback"
            readOnly={!canEdit}
            rows={3}
            value={feedback}
            onChange={(e) => onFeedbackChange(e.target.value)}
            placeholder="e.g. Lost on incumbent relationship; panel also noted our SLA response table could be clearer."
            className="input-field"
          />
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <div>
            <label htmlFor="feedback-category" className="field-label">
              Feedback type
            </label>
            <select
              id="feedback-category"
              disabled={!canEdit}
              value={feedbackCategory}
              onChange={(e) => onFeedbackCategoryChange?.(e.target.value)}
              className="input-field text-xs"
            >
              {FEEDBACK_CATEGORIES.map((c) => (
                <option key={c.value} value={c.value}>{c.label}</option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="learning-note" className="field-label">
              Key takeaway for future bids (optional)
            </label>
            <input
              id="learning-note"
              readOnly={!canEdit}
              type="text"
              value={learningNote}
              onChange={(e) => onLearningNoteChange?.(e.target.value)}
              placeholder="e.g. Always include a dedicated SLA response-time table."
              className="input-field text-xs"
            />
          </div>
        </div>
      </div>

      {canEdit && <div className="flex justify-end mt-4">
        <button type="button" onClick={onSave} disabled={saving} className="btn-dark text-xs">
          {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" aria-hidden="true" /> : <Save className="w-3.5 h-3.5" aria-hidden="true" />}
          <span>{saving ? 'Saving…' : 'Save outcome'}</span>
        </button>
      </div>}
    </section>
  );
}
