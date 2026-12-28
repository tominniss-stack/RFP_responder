import React, { useState, useEffect, useCallback } from 'react';
import { ArrowRight, ClipboardCheck, Loader2, RefreshCw } from 'lucide-react';
import ScrollRegion from '../ScrollRegion';
import { api } from '../../services/api';
import { EngineBadge } from '../Badge';
import { useToast } from '../Toast';

const STATUS_META = {
  meets: { label: 'Meets brief', dot: 'bg-success' },
  ready: { label: 'Structurally complete', dot: 'bg-success' },
  partial: { label: 'Needs review', dot: 'bg-warning' },
  missing: { label: 'Missing / blocker', dot: 'bg-danger' },
};

const CRITERION_META = {
  met: { label: 'Met', dot: 'bg-success' },
  partial: { label: 'Partial', dot: 'bg-warning' },
  unmet: { label: 'Unmet', dot: 'bg-danger' },
};

const VERDICT_DOT = {
  'Strong bid — ready for final review': 'bg-success',
  'Structurally ready': 'bg-success',
  'Needs targeted edits': 'bg-warning',
  'Minor items to check': 'bg-warning',
  'Not ready — gaps remain': 'bg-danger',
  'Blockers found': 'bg-danger',
};

export default function BriefAssessmentPanel({ rfp, canRun = true, onJump }) {
  const toast = useToast();
  const [assessment, setAssessment] = useState(null);
  const [engineInfo, setEngineInfo] = useState(null);
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);

  const loadLatest = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.getAssessment(rfp.id);
      setAssessment(res?.assessment || null);
      setEngineInfo(res?.engine_info || null);
    } catch (err) {
      toast.error(err.message || 'Could not load brief assessment.');
    } finally {
      setLoading(false);
    }
  }, [rfp.id]);

  useEffect(() => {
    loadLatest();
  }, [loadLatest]);

  async function handleRun() {
    setRunning(true);
    try {
      const report = await api.runAssessment(rfp.id);
      setAssessment({ ...report, created_at: new Date().toISOString() });
      const msg =
        report.mode === 'ai_rubric' && report.overall_score !== null
          ? `Assessment complete — ${report.overall_score}/100 (${report.verdict}).`
          : `Structural check complete — ${report.verdict}.`;
      if (['Blockers found', 'Not ready — gaps remain'].includes(report.verdict)) {
        toast.warning(msg);
      } else if (['Minor items to check', 'Needs targeted edits'].includes(report.verdict)) {
        toast.info(msg);
      } else {
        toast.success(msg);
      }
    } catch (err) {
      toast.error(err.message || 'Brief assessment failed.');
    } finally {
      setRunning(false);
    }
  }

  const aiReady = Boolean(engineInfo?.ai_available);
  const isStructuralOnly = assessment?.mode === 'structural_only' || assessment?.overall_score === null || assessment?.overall_score === undefined;
  const counts = assessment?.counts || { total: 0, meets: 0, partial: 0, missing: 0, open_comments: 0 };
  const verdictDot = VERDICT_DOT[assessment?.verdict] || 'bg-ink-muted/60';
  const summaryText = assessment?.executive_verdict || assessment?.overall_summary || '';

  return (
    <div className="space-y-8 max-w-4xl">
      {/* Header & optional framing */}
      <section className="space-y-4 pb-6 border-b border-border" aria-labelledby="assessment-heading">
        <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-4">
          <div className="space-y-1">
            <h2 id="assessment-heading" className="text-lg font-bold text-ink">
              Brief assessment (optional)
            </h2>
            <p className="help-text">
              Run this only when you want a Red Team check against the buyer&apos;s requirements. You can export PDF, Word, or Google Docs and approve bids without running it.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2 flex-shrink-0">
            {canRun ? (
              <button type="button" onClick={handleRun} disabled={running} className="btn-secondary text-xs">
                {running ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" aria-hidden="true" />
                ) : assessment ? (
                  <RefreshCw className="w-3.5 h-3.5" aria-hidden="true" />
                ) : (
                  <ClipboardCheck className="w-3.5 h-3.5" aria-hidden="true" />
                )}
                <span>
                  {running
                    ? 'Checking…'
                    : assessment
                      ? aiReady ? 'Re-run AI review' : 'Re-run structural check'
                      : aiReady ? 'Run AI Red Team review' : 'Run structural check'}
                </span>
              </button>
            ) : (
              <span className="help-text">Editors and leads run assessments; reviewers can inspect saved results.</span>
            )}
          </div>
        </div>

        {/* Honest capability disclosure before or after running */}
        {engineInfo && !aiReady && (
          <div className="border-l-2 border-warning pl-3.5 py-1 text-xs text-ink space-y-1">
            <p className="font-semibold">
              {engineInfo.blocked_by_nda
                ? 'Cloud AI is blocked by this RFP’s local-models-only lock.'
                : 'No live AI provider is configured for quality scoring.'}
            </p>
            <p className="text-ink-muted">
              {engineInfo.blocked_by_nda
                ? 'Switch to a local model (Ollama, LM Studio, or vLLM) in Settings to run criterion-by-criterion evaluation, or use basic structural checks only.'
                : 'Connect Gemini, Claude, Groq, or a local model in '}
              {!engineInfo.blocked_by_nda && (
                <>
                  <a href="#/settings" className="text-accent underline underline-offset-2 font-medium">
                    Settings → AI &amp; prompts
                  </a>
                  {' to enable buyer-side criterion scoring, fluff detection, and missing-proof analysis. Without a live model, this tool only runs deterministic structural checks (no score is guessed).'}
                </>
              )}
            </p>
          </div>
        )}

        {assessment && (
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-xs text-ink-muted">
            <EngineBadge engine={assessment.engine} model={assessment.model} />
            <span className="font-mono">
              {isStructuralOnly ? 'Structural checks only' : 'AI rubric review'}
            </span>
            {assessment.created_at && (
              <span className="font-mono">
                Last run {new Date(assessment.created_at).toLocaleString('en-GB')}
              </span>
            )}
          </div>
        )}
      </section>

      {loading ? (
        <div className="py-10 text-center text-ink-muted" role="status">
          <Loader2 className="w-6 h-6 animate-spin mx-auto mb-2 text-accent" aria-hidden="true" />
          <p className="text-sm">Loading assessment…</p>
        </div>
      ) : !assessment ? (
        <div className="py-10 text-center space-y-2 border-b border-border">
          <ClipboardCheck className="w-7 h-7 mx-auto text-ink-muted" aria-hidden="true" />
          <p className="text-sm font-semibold text-ink">No assessment run</p>
          <p className="text-xs text-ink-muted max-w-md mx-auto">
            {aiReady
              ? 'Click "Run AI Red Team review" to break down every brief clause, quote evidence, catch unsupported claims, and flag bid-losing risks.'
              : 'Click "Run structural check" for blank-section, placeholder, pricing format, and open-comment checks — or connect a live model in Settings for real brief evaluation.'}
          </p>
        </div>
      ) : (
        <>
          {/* Flat hairline summary strip */}
          <section aria-label="Assessment summary" className="grid grid-cols-2 sm:grid-cols-4 border-y border-border divide-y sm:divide-y-0 sm:divide-x divide-border">
            <div className="py-4 sm:pr-5">
              <p className="text-xs text-ink-muted">{isStructuralOnly ? 'Quality score' : 'Evaluator score'}</p>
              <p className="text-2xl font-bold font-mono text-ink mt-1">
                {isStructuralOnly ? '—' : assessment.overall_score}
                {!isStructuralOnly && <span className="text-sm font-normal text-ink-muted"> / 100</span>}
              </p>
            </div>
            <div className="py-4 sm:px-5 pl-4">
              <p className="text-xs text-ink-muted">Verdict</p>
              <p className="inline-flex items-center gap-2 text-sm font-semibold text-ink mt-2">
                <span className={`w-1.5 h-1.5 rounded-sm flex-shrink-0 ${verdictDot}`} aria-hidden="true" />
                <span>{assessment.verdict}</span>
              </p>
            </div>
            <div className="py-4 sm:px-5">
              <p className="text-xs text-ink-muted">Sections</p>
              <p className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 text-sm font-mono text-ink mt-2">
                <span className="whitespace-nowrap">{counts.meets} {isStructuralOnly ? 'complete' : 'meets'}</span>
                <span className="whitespace-nowrap">
                  {counts.partial} {isStructuralOnly ? (counts.partial === 1 ? 'warning' : 'warnings') : 'partial'}
                </span>
                <span className="whitespace-nowrap">
                  {counts.missing} {isStructuralOnly ? (counts.missing === 1 ? 'blocker' : 'blockers') : 'missing'}
                </span>
              </p>
            </div>
            <div className="py-4 sm:pl-5 pl-4">
              <p className="text-xs text-ink-muted">Open comments</p>
              <p className="text-2xl font-bold font-mono text-ink mt-1">{counts.open_comments}</p>
            </div>
          </section>

          {summaryText && (
            <p className="text-sm text-ink leading-relaxed border-l-2 border-border-strong pl-4 py-1">
              {summaryText}
            </p>
          )}

          {/* Whole-bid strategic findings (only when real AI rubric ran) */}
          {!isStructuralOnly && (assessment.top_risks?.length > 0 || assessment.win_themes?.length > 0 || assessment.cross_section_issues?.length > 0) && (
            <section className="grid grid-cols-1 md:grid-cols-3 gap-6 pb-6 border-b border-border text-xs">
              <div>
                <h3 className="font-bold text-ink mb-2">Top risks</h3>
                {assessment.top_risks?.length > 0 ? (
                  <ul className="space-y-1.5 text-ink-muted list-disc pl-4 m-0">
                    {assessment.top_risks.map((item, i) => <li key={i}>{item}</li>)}
                  </ul>
                ) : (
                  <p className="text-ink-muted italic">None flagged.</p>
                )}
              </div>
              <div>
                <h3 className="font-bold text-ink mb-2">Win themes</h3>
                {assessment.win_themes?.length > 0 ? (
                  <ul className="space-y-1.5 text-ink-muted list-disc pl-4 m-0">
                    {assessment.win_themes.map((item, i) => <li key={i}>{item}</li>)}
                  </ul>
                ) : (
                  <p className="text-ink-muted italic">None identified yet.</p>
                )}
              </div>
              <div>
                <h3 className="font-bold text-ink mb-2">Cross-section issues</h3>
                {assessment.cross_section_issues?.length > 0 ? (
                  <ul className="space-y-1.5 text-ink-muted list-disc pl-4 m-0">
                    {assessment.cross_section_issues.map((item, i) => <li key={i}>{item}</li>)}
                  </ul>
                ) : (
                  <p className="text-ink-muted italic">No contradictions detected.</p>
                )}
              </div>
            </section>
          )}

          {/* Hairline-divided per-section breakdown */}
          <section aria-labelledby="section-scores-heading">
            <div className="flex items-baseline justify-between pb-3 border-b border-border">
              <h3 id="section-scores-heading" className="text-base font-bold text-ink">
                Section breakdown
              </h3>
              <span className="text-xs font-mono text-ink-muted">
                {assessment.sections?.length || 0} sections checked
              </span>
            </div>

            {(!assessment.sections || assessment.sections.length === 0) ? (
              <p className="py-6 text-sm text-ink-muted">This RFP does not have any sections yet.</p>
            ) : (
              <ul className="divide-y divide-border list-none p-0 m-0">
                {assessment.sections.map((sec, idx) => {
                  const st = STATUS_META[sec.status] || STATUS_META.partial;
                  return (
                    <li key={sec.section_id || idx} className="py-5 space-y-3">
                      <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-2">
                        <div className="min-w-0 space-y-1">
                          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                            <h4 className="text-sm font-bold text-ink">{sec.heading}</h4>
                            <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-ink">
                              <span className={`w-1.5 h-1.5 rounded-sm flex-shrink-0 ${st.dot}`} aria-hidden="true" />
                              <span>{st.label}</span>
                            </span>
                          </div>
                          <p className="text-xs font-mono text-ink-muted">
                            {sec.score !== null && sec.score !== undefined ? `Score: ${sec.score}/100 · ` : ''}
                            {sec.word_count} word{sec.word_count === 1 ? '' : 's'}
                          </p>
                        </div>
                        {onJump && (
                          <button
                            type="button"
                            onClick={() => onJump(sec.section_id, sec)}
                            className="btn-ghost text-xs px-2 py-1 self-start flex-shrink-0"
                          >
                            <span>Jump to section</span>
                            <ArrowRight className="w-3.5 h-3.5" aria-hidden="true" />
                          </button>
                        )}
                      </div>

                      {/* Criterion-by-criterion checklist (AI rubric mode) */}
                      {sec.criteria?.length > 0 && (
                        <ScrollRegion label={`Scoring criteria for ${sec.heading}`}>
                          <table className="w-full text-left text-xs border-collapse">
                            <thead>
                              <tr className="border-b border-border text-ink-muted">
                                <th className="py-2 pr-3 font-semibold">Requirement clause</th>
                                <th className="py-2 pr-3 font-semibold whitespace-nowrap">Status</th>
                                <th className="py-2 pr-3 font-semibold">Evidence quoted</th>
                                <th className="py-2 font-semibold">Evaluator note</th>
                              </tr>
                            </thead>
                            <tbody className="divide-y divide-border">
                              {sec.criteria.map((cr, ci) => {
                                const cm = CRITERION_META[cr.status] || CRITERION_META.partial;
                                return (
                                  <tr key={ci} className="align-top">
                                    <td className="py-2 pr-3 text-ink font-medium">{cr.requirement}</td>
                                    <td className="py-2 pr-3 whitespace-nowrap">
                                      <span className="inline-flex items-center gap-1.5 text-ink font-medium">
                                        <span className={`w-1.5 h-1.5 rounded-sm ${cm.dot}`} aria-hidden="true" />
                                        {cm.label}
                                      </span>
                                    </td>
                                    <td className="py-2 pr-3 text-ink-muted italic">{cr.evidence}</td>
                                    <td className="py-2 text-ink-muted">{cr.note}</td>
                                  </tr>
                                );
                              })}
                            </tbody>
                          </table>
                        </ScrollRegion>
                      )}

                      {(sec.strengths?.length > 0 || sec.gaps?.length > 0) && (
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-xs">
                          <div>
                            <p className="font-semibold text-ink mb-1">
                              {isStructuralOnly ? 'Passed checks' : 'Strengths'}
                            </p>
                            {sec.strengths?.length > 0 ? (
                              <ul className="space-y-1 text-ink-muted list-disc pl-4 m-0">
                                {sec.strengths.map((item, i) => <li key={i}>{item}</li>)}
                              </ul>
                            ) : (
                              <p className="text-ink-muted italic">None yet.</p>
                            )}
                          </div>
                          <div>
                            <p className="font-semibold text-ink mb-1">
                              {isStructuralOnly ? 'Issues to fix' : 'Missing proof & gaps'}
                            </p>
                            {sec.gaps?.length > 0 ? (
                              <ul className="space-y-1 text-ink-muted list-disc pl-4 m-0">
                                {sec.gaps.map((item, i) => <li key={i}>{item}</li>)}
                              </ul>
                            ) : (
                              <p className="text-ink-muted italic">None flagged.</p>
                            )}
                          </div>
                        </div>
                      )}

                      {sec.fluff_warnings?.length > 0 && (
                        <div className="text-xs border-l-2 border-warning pl-3 py-0.5 space-y-1">
                          <p className="font-semibold text-ink">Unsupported claims / fluff</p>
                          <ul className="list-disc pl-4 text-ink-muted space-y-0.5 m-0">
                            {sec.fluff_warnings.map((fw, i) => <li key={i}>{fw}</li>)}
                          </ul>
                        </div>
                      )}

                      {(sec.rewrite_hint || sec.suggestion) && (
                        <p className="text-xs text-ink pt-0.5">
                          <span className="font-semibold">Next step:</span>{' '}
                          <span className="text-ink-muted">{sec.rewrite_hint || sec.suggestion}</span>
                        </p>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
          </section>
        </>
      )}
    </div>
  );
}
