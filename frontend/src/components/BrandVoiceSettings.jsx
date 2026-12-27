import React, { useState, useEffect, useCallback } from 'react';
import { Save } from 'lucide-react';
import { api } from '../services/api';
import { useToast } from './Toast';

function ToggleRow({ id, label, description, checked, onChange }) {
  return (
    <label htmlFor={id} className="py-3.5 flex items-start justify-between gap-4 cursor-pointer">
      <div className="min-w-0">
        <span className="block text-sm font-semibold text-ink">{label}</span>
        {description && <span className="block help-text mt-0.5">{description}</span>}
      </div>
      <input
        id={id}
        type="checkbox"
        checked={Boolean(checked)}
        onChange={(e) => onChange(e.target.checked)}
        className="mt-1 h-4 w-4 rounded border-border-strong text-accent focus:ring-accent flex-shrink-0"
      />
    </label>
  );
}

export default function BrandVoiceSettings({ formData, setFormData, saving, onSave }) {
  const toast = useToast();
  const [overview, setOverview] = useState({ won_exemplars: [], decided_rfps: [] });
  const [loadingOverview, setLoadingOverview] = useState(true);
  const [togglingId, setTogglingId] = useState(null);

  const loadOverview = useCallback(async () => {
    setLoadingOverview(true);
    try {
      const data = await api.getLearningOverview();
      setOverview({
        won_exemplars: Array.isArray(data?.won_exemplars) ? data.won_exemplars : [],
        decided_rfps: Array.isArray(data?.decided_rfps) ? data.decided_rfps : [],
      });
    } catch (err) {
      toast.error(err.message || 'Could not load learning sources.');
    } finally {
      setLoadingOverview(false);
    }
  }, []);

  useEffect(() => {
    loadOverview();
  }, [loadOverview]);

  function set(field, val) {
    setFormData((prev) => ({ ...prev, [field]: val }));
  }

  async function toggleKBExclusion(doc) {
    setTogglingId(`kb-${doc.id}`);
    try {
      const next = !doc.exclude_from_learning;
      await api.updateKBDocument(doc.id, { exclude_from_learning: next });
      setOverview((prev) => ({
        ...prev,
        won_exemplars: prev.won_exemplars.map((d) =>
          d.id === doc.id ? { ...d, exclude_from_learning: next } : d
        ),
      }));
      toast.success(next ? 'Excluded from tone & retrieval learning.' : 'Included in tone & retrieval learning.');
    } catch (err) {
      toast.error(err.message || 'Could not update document learning setting.');
    } finally {
      setTogglingId(null);
    }
  }

  async function toggleRFPExclusion(rfp) {
    setTogglingId(`rfp-${rfp.id}`);
    try {
      const next = !rfp.exclude_from_learning;
      await api.updateRFP(rfp.id, { exclude_from_learning: next });
      setOverview((prev) => ({
        ...prev,
        decided_rfps: prev.decided_rfps.map((r) =>
          r.id === rfp.id ? { ...r, exclude_from_learning: next } : r
        ),
      }));
      toast.success(next ? 'RFP excluded from future bid lessons.' : 'RFP included in future bid lessons.');
    } catch (err) {
      toast.error(err.message || 'Could not update RFP learning setting.');
    } finally {
      setTogglingId(null);
    }
  }

  return (
    <div className="space-y-10 max-w-4xl">
      <form onSubmit={onSave} className="space-y-6">
        <div className="space-y-1 pb-4 border-b border-border">
          <h2 className="text-lg font-bold text-ink">Brand voice &amp; learning</h2>
          <p className="help-text">
            Shape house writing style and control which past proposals and win/loss feedback influence future drafts. Available to administrators and brand/commercial leads.
          </p>
        </div>

        <div className="space-y-4">
          <div>
            <label htmlFor="tov-prompt" className="field-label">
              House tone of voice instructions
            </label>
            <p className="help-text mb-2">
              Supports <code className="font-mono">{'{{agency_name}}'}</code> so updates automatically follow your brand identity.
            </p>
            <textarea
              id="tov-prompt"
              rows={7}
              value={formData.tone_of_voice_prompt || ''}
              onChange={(e) => set('tone_of_voice_prompt', e.target.value)}
              className="input-field font-mono text-xs leading-relaxed"
            />
          </div>

          <div>
            <label htmlFor="tov-banned" className="field-label">
              Banned clichés &amp; phrases
            </label>
            <p className="help-text mb-1.5">
              Comma- or line-separated phrases the drafting assistant should avoid.
            </p>
            <textarea
              id="tov-banned"
              rows={2}
              value={formData.tov_banned_phrases || ''}
              onChange={(e) => set('tov_banned_phrases', e.target.value)}
              placeholder="leverage synergies, world-class, best-in-class, seamless end-to-end"
              className="input-field text-xs"
            />
          </div>

          <div className="divide-y divide-border border-y border-border">
            <ToggleRow
              id="tov-uk-english"
              label="Enforce British English"
              description="Instructs drafts to use UK spelling (organise, colour, programme), £ GBP, and DD MMM YYYY dates."
              checked={formData.tov_uk_english}
              onChange={(v) => set('tov_uk_english', v)}
            />
            <ToggleRow
              id="tov-learn-won"
              label="Learn tone from previously won proposals"
              description="Automatically pulls short voice excerpts from non-excluded won proposals alongside your written instructions (style only — never copies old client details or figures)."
              checked={formData.tov_learn_from_won}
              onChange={(v) => set('tov_learn_from_won', v)}
            />
          </div>
        </div>

        <div className="flex justify-end">
          <button type="submit" disabled={saving} className="btn-primary text-sm">
            <Save className="w-4 h-4" aria-hidden="true" />
            <span>{saving ? 'Saving…' : 'Save brand voice'}</span>
          </button>
        </div>
      </form>

      {/* Won TOV exemplars manager */}
      <section className="space-y-3 border-t border-border pt-6" aria-labelledby="tov-exemplars-heading">
        <div>
          <h3 id="tov-exemplars-heading" className="text-base font-bold text-ink">
            Won proposal voice exemplars
          </h3>
          <p className="help-text mt-0.5">
            Won past proposals carry higher weight in both retrieval and tone learning. Exclude any legacy or off-brand bid you don&apos;t want shaping future writing.
          </p>
        </div>
        {loadingOverview ? (
          <p className="text-xs text-ink-muted py-4" role="status">Loading learning sources…</p>
        ) : overview.won_exemplars.length === 0 ? (
          <p className="text-xs text-ink-muted py-4 border-y border-border">
            No won past proposals in the knowledge base yet. Archive won bids from their detail page or upload them in Knowledge base.
          </p>
        ) : (
          <ul className="divide-y divide-border border-y border-border list-none p-0 m-0">
            {overview.won_exemplars.map((doc) => (
              <li key={doc.id} className="py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-2 text-xs">
                <div className="min-w-0">
                  <p className={`font-semibold ${doc.exclude_from_learning ? 'text-ink-muted line-through' : 'text-ink'}`}>
                    {doc.title}
                  </p>
                  <p className="text-ink-muted mt-0.5">
                    {doc.exclude_from_learning ? 'Excluded from tone learning & RAG' : 'Active — shaping tone & boosted in retrieval'}
                  </p>
                </div>
                <button
                  type="button"
                  disabled={togglingId === `kb-${doc.id}`}
                  onClick={() => toggleKBExclusion(doc)}
                  className="btn-secondary text-xs px-2.5 py-1 self-start sm:self-auto flex-shrink-0"
                >
                  {doc.exclude_from_learning ? 'Include again' : 'Exclude'}
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

      {/* Decided RFPs learning filter */}
      <section className="space-y-3 border-t border-border pt-6" aria-labelledby="rfp-learnings-overview-heading">
        <div>
          <h3 id="rfp-learnings-overview-heading" className="text-base font-bold text-ink">
            Past bid feedback &amp; lessons
          </h3>
          <p className="help-text mt-0.5">
            Actionable lessons appear automatically on new RFPs and during drafting. Losses tagged as price, incumbent relationship, or timing noise are kept for reference but suppressed from prompts.
          </p>
        </div>
        {loadingOverview ? (
          <p className="text-xs text-ink-muted py-4" role="status">Loading past bids…</p>
        ) : overview.decided_rfps.length === 0 ? (
          <p className="text-xs text-ink-muted py-4 border-y border-border">
            No won or lost RFPs recorded yet.
          </p>
        ) : (
          <ul className="divide-y divide-border border-y border-border list-none p-0 m-0">
            {overview.decided_rfps.map((rfp) => {
              const rawCat = rfp.feedback_category || '';
              const inferredNoise = !rawCat && /\b(price|pricing|cheaper|cost|budget|incumbent|existing relationship|cancelled|postponed)\b/i.test(rfp.outcome_feedback || '');
              const isNoise = ['commercial_noise', 'relationship_noise', 'timing_scope', 'unhelpful_other'].includes(rawCat) || inferredNoise;
              const isActionable = rawCat === 'actionable' || Boolean(rfp.learning_note);
              const isActive = !rfp.exclude_from_learning && (rfp.status === 'lost' ? isActionable : (!isNoise || Boolean(rfp.learning_note)));
              return (
                <li key={rfp.id} className="py-3 flex flex-col sm:flex-row sm:items-start justify-between gap-2 text-xs">
                  <div className="min-w-0 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="inline-flex items-center gap-1.5 font-semibold text-ink">
                        <span className={`w-1.5 h-1.5 rounded-sm ${rfp.status === 'won' ? 'bg-success' : 'bg-danger'}`} aria-hidden="true" />
                        <span className={rfp.exclude_from_learning ? 'line-through text-ink-muted' : ''}>{rfp.client_name}</span>
                      </span>
                      <span className="font-mono text-ink-muted uppercase">{rfp.status}</span>
                      <span className="text-ink-muted">· {rfp.category_label}</span>
                    </div>
                    {(rfp.learning_note || rfp.outcome_feedback) && (
                      <p className="text-ink-muted">
                        {rfp.learning_note || rfp.outcome_feedback}
                      </p>
                    )}
                    <p className="text-ink-muted font-mono">
                      {rfp.exclude_from_learning
                        ? 'Excluded from learning'
                        : isActive && (rfp.learning_note || rfp.outcome_feedback)
                          ? 'Applied on future bids'
                          : 'Not injected (noise / no takeaway)'}
                    </p>
                  </div>
                  <button
                    type="button"
                    disabled={togglingId === `rfp-${rfp.id}`}
                    onClick={() => toggleRFPExclusion(rfp)}
                    className="btn-secondary text-xs px-2.5 py-1 self-start flex-shrink-0"
                  >
                    {rfp.exclude_from_learning ? 'Include' : 'Exclude'}
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </section>
    </div>
  );
}
