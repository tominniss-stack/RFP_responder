import React, { useEffect, useRef, useState } from 'react';
import { AlertTriangle, ArrowDown, ArrowUp, Check, ChevronDown, Copy, Edit3, Loader2, MessageSquare, PenLine, RefreshCw, Trash2, X } from 'lucide-react';
import { ClassificationBadge, ProvenanceBadge, EngineBadge, normalizeClassification } from '../Badge';
import { MarkdownRenderer, MarkdownToolbar } from '../MarkdownRenderer';
import { isSampleText } from './markdownInsert';
import { onTabListKeyDown } from '../../utils/ui';

const PRICING_RE = /(?:£\s*\d[\d,]*(?:\.\d{2})?|\bday rate:\s*£|\bhourly rate:\s*£|\bmonthly retainer:\s*£)/i;
const NOTES_RE = /Commercial terms note:|Delivery instruction:|Context note:|Special requirement note:|Resolved requirement:/i;

/** Heuristic provenance detection when the generation response is not in memory (e.g. after reload). */
export function detectProvenanceSources(section, notes = []) {
  const sources = new Set();
  const draft = section.draft_content || '';
  const normCat = normalizeClassification(section.classification);

  if (draft.includes('[MORE INFO REQUIRED:') || normCat === 'gap') sources.add('gap');
  if (normCat === 'pricing' || (normCat !== 'boilerplate' && PRICING_RE.test(draft))) sources.add('pricing');
  const hasNotes = notes.some((n) => n.section_id === section.id || n.section_id == null);
  if (hasNotes || NOTES_RE.test(draft)) sources.add('notes');
  if (normCat === 'boilerplate' || /company profile|insurance|certifications|accreditation|overview/i.test(draft)) sources.add('boilerplate');
  if (normCat === 'strategic_decision' || normCat === 'strategic' || /methodology|case study|proven experience/i.test(draft)) sources.add('rag');
  return Array.from(sources);
}

function AnnotatedDraft({ draft, normCat }) {
  return (
    <div className="text-sm text-ink leading-relaxed whitespace-pre-wrap space-y-3">
      {draft.split('\n\n').map((para, pIdx) => {
        if (para.includes('[MORE INFO REQUIRED:')) {
          return (
            <div key={pIdx} className="pl-3.5 py-2 border-l-2 border-warning bg-warning-soft/50">
              <div className="flex items-center gap-1.5 mb-1 text-xs font-semibold uppercase tracking-wider text-warning">
                <AlertTriangle className="w-3.5 h-3.5" aria-hidden="true" />
                <span>Information gap</span>
              </div>
              <p className="text-sm font-medium text-ink">{para}</p>
            </div>
          );
        }
        const isPricing = normCat === 'pricing' || (normCat !== 'boilerplate' && PRICING_RE.test(para));
        if (isPricing) {
          return (
            <div key={pIdx} className="pl-3.5 py-2 border-l-2 border-accent font-mono text-xs sm:text-sm">
              <div className="mb-1">
                <ProvenanceBadge source="pricing" />
              </div>
              <p>{para}</p>
            </div>
          );
        }
        if (NOTES_RE.test(para)) {
          return (
            <div key={pIdx} className="pl-3.5 py-2 border-l-2 border-ink">
              <div className="mb-1">
                <ProvenanceBadge source="notes" />
              </div>
              <p>{para}</p>
            </div>
          );
        }
        return (
          <p key={pIdx}>
            {para}
          </p>
        );
      })}
    </div>
  );
}

export default function SectionCard({
  canEdit = true,
  section,
  index,
  isFirst,
  isLast,
  notes,
  openQuestions,
  provenance,
  engine,
  busy,
  ui,
  actions,
  innerRef,
}) {
  const normCat = normalizeClassification(section.classification);
  const sectionNotes = notes.filter((n) => n.section_id === section.id);
  const sectionOpenQuestions = openQuestions.filter((q) => q.section_id === section.id && q.status === 'open');
  const activeSources = provenance ? provenance.map((p) => p.source) : detectProvenanceSources(section, notes);
  const [writing, setWriting] = useState(false);
  const hasDraft = Boolean(section.draft_content);
  // Reviewers start on the text that will be sent. Without an AI draft there is only the final text to show.
  const viewMode = hasDraft ? ui.viewMode || (!canEdit && section.final_content ? 'editor' : 'draft') : 'editor';
  const usedEngine = section.draft_engine ? { engine: section.draft_engine, model: section.draft_model } : engine;
  const savedBaseline = section.final_content || section.draft_content || '';
  const editorValue = ui.editorContent !== undefined ? ui.editorContent : savedBaseline;
  const isDirty = editorValue !== savedBaseline;
  const wordCount = editorValue.split(/\s+/).filter(Boolean).length;
  const draftDiffersFromFinal = Boolean(section.final_content && section.draft_content && section.final_content !== section.draft_content);
  const headingId = `section-heading-${section.id}`;
  const editorRef = useRef(null);
  const [editingMeta, setEditingMeta] = useState(false);
  const [metaHeading, setMetaHeading] = useState(section.heading || '');
  const [metaReq, setMetaReq] = useState(section.original_text || '');
  const [metaWordLimit, setMetaWordLimit] = useState(section.word_limit != null ? String(section.word_limit) : '');

  useEffect(() => {
    setMetaHeading(section.heading || '');
    setMetaReq(section.original_text || '');
    setMetaWordLimit(section.word_limit != null ? String(section.word_limit) : '');
  }, [section.heading, section.original_text, section.word_limit]);

  // Auto-grow editor textarea cleanly without layout jumps
  useEffect(() => {
    const el = editorRef.current;
    if (!el || viewMode !== 'editor' || ui.previewMode) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(640, Math.max(200, el.scrollHeight + 4))}px`;
  }, [editorValue, viewMode, ui.previewMode]);

  function handleSaveMeta(e) {
    e.preventDefault();
    if (!metaHeading.trim()) return;
    const wl = metaWordLimit.trim() ? Math.max(10, parseInt(metaWordLimit.trim(), 10) || 0) : null;
    actions.updateMeta?.(section.id, { heading: metaHeading.trim(), original_text: metaReq.trim(), word_limit: wl || null });
    setEditingMeta(false);
  }

  function handleEditorKeyDown(e) {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 's') {
      e.preventDefault();
      if (!busy.savingEditor) actions.saveFinal(section.id);
    }
  }

  return (
    <article ref={innerRef} id={`section-${section.id}`} aria-labelledby={headingId} className="card scroll-mt-24 transition-shadow">
      <header className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-border pb-4 mb-4">
        <div className="flex items-center gap-2.5 min-w-0">
          {canEdit && <div className="inline-flex items-center border border-border-strong rounded overflow-hidden">
            <button type="button" onClick={() => actions.move(section.id, 'up')} disabled={isFirst} className="btn-icon rounded-none min-w-[28px] min-h-[28px] p-1.5 disabled:opacity-30" aria-label={`Move section ${section.heading} up`}>
              <ArrowUp className="w-4 h-4" aria-hidden="true" />
            </button>
            <button type="button" onClick={() => actions.move(section.id, 'down')} disabled={isLast} className="btn-icon rounded-none min-w-[28px] min-h-[28px] p-1.5 border-l border-border-strong disabled:opacity-30" aria-label={`Move section ${section.heading} down`}>
              <ArrowDown className="w-4 h-4" aria-hidden="true" />
            </button>
          </div>}
          <span className="font-mono text-xs font-bold text-ink-muted bg-surface-raised px-2 py-1 rounded">#{section.sort_order || index + 1}</span>
          <h3 id={headingId} className="text-base sm:text-lg font-bold text-ink truncate">
            {section.heading || `Section ${index + 1}`}
          </h3>
        </div>

        <div className="flex flex-wrap items-center gap-2 self-start sm:self-auto">
          <div className="relative inline-flex items-center">
            <label htmlFor={`status-${section.id}`} className="sr-only">
              Status for {section.heading}
            </label>
            <select id={`status-${section.id}`} value={section.status || 'pending'} disabled={!canEdit || busy.saving} onChange={(e) => actions.changeStatus(section.id, e.target.value)} className="input-field w-auto text-xs font-semibold py-1 pr-7 appearance-none">
              <option value="pending">Pending</option>
              <option value="drafted">Drafted</option>
              <option value="resolved">Resolved</option>
            </select>
            <ChevronDown className="w-3.5 h-3.5 text-ink-muted absolute right-2 pointer-events-none" aria-hidden="true" />
          </div>

          <ClassificationBadge classification={section.classification} />

          {canEdit && <div className="relative inline-flex items-center">
            <label htmlFor={`class-${section.id}`} className="sr-only">
              Classification for {section.heading}
            </label>
            <select id={`class-${section.id}`} value={normCat} disabled={busy.saving} onChange={(e) => actions.changeClassification(section.id, e.target.value)} className="input-field w-auto text-xs font-semibold py-1 pr-7 appearance-none">
              <option value="boilerplate">Boilerplate</option>
              <option value="pricing">Pricing</option>
              <option value="strategic_decision">Strategic decision</option>
              <option value="gap">Information gap</option>
              <option value="compliance_admin">Compliance / admin</option>
            </select>
            <ChevronDown className="w-3.5 h-3.5 text-ink-muted absolute right-2 pointer-events-none" aria-hidden="true" />
          </div>}

          <button type="button" onClick={() => actions.toggleNotes(section.id)} aria-expanded={ui.notesExpanded} aria-controls={ui.notesExpanded ? `notes-${section.id}` : undefined} className={`chip ${sectionNotes.length > 0 ? 'chip-solid' : 'chip-neutral'} hover:opacity-90`}>
            <MessageSquare className="w-3 h-3" aria-hidden="true" />
            <span>Notes ({sectionNotes.length})</span>
          </button>

          {canEdit && <>
          <button type="button" onClick={() => actions.generate(section.id)} disabled={busy.drafting} className={`${section.draft_content ? 'btn-secondary' : 'btn-primary'} text-xs py-1`}>
            {busy.drafting ? <Loader2 className="w-3 h-3 animate-spin" aria-hidden="true" /> : section.draft_content ? <RefreshCw className="w-3 h-3" aria-hidden="true" /> : <PenLine className="w-3 h-3" aria-hidden="true" />}
            <span>{busy.drafting ? 'Drafting…' : section.draft_content ? 'Regenerate' : 'Generate draft'}</span>
          </button>

          <button type="button" onClick={() => setEditingMeta((v) => !v)} className="btn-icon" aria-label={`Edit heading or requirement for ${section.heading}`} title="Edit heading & requirement">
            {editingMeta ? <X className="w-3.5 h-3.5" aria-hidden="true" /> : <Edit3 className="w-3.5 h-3.5" aria-hidden="true" />}
          </button>

          <button type="button" onClick={() => actions.remove(section.id, section.heading)} disabled={busy.deleting} className="btn-icon hover:text-danger" aria-label={`Delete section ${section.heading}`}>
            {busy.deleting ? <Loader2 className="w-3.5 h-3.5 animate-spin" aria-hidden="true" /> : <Trash2 className="w-3.5 h-3.5" aria-hidden="true" />}
          </button>
          </>}
        </div>
      </header>

      {editingMeta ? (
        <form onSubmit={handleSaveMeta} className="mb-4 sub-card space-y-3">
          <div>
            <label htmlFor={`meta-heading-${section.id}`} className="field-label">Section heading</label>
            <input id={`meta-heading-${section.id}`} type="text" required value={metaHeading} onChange={(e) => setMetaHeading(e.target.value)} className="input-field text-sm" />
          </div>
          <div>
            <label htmlFor={`meta-req-${section.id}`} className="field-label">Original RFP requirement</label>
            <textarea id={`meta-req-${section.id}`} rows={3} value={metaReq} onChange={(e) => setMetaReq(e.target.value)} className="input-field text-sm" />
          </div>
          <div>
            <label htmlFor={`meta-wl-${section.id}`} className="field-label">Target word limit <span className="normal-case font-normal text-ink-muted">(optional)</span></label>
            <input id={`meta-wl-${section.id}`} type="number" min="10" max="10000" value={metaWordLimit} onChange={(e) => setMetaWordLimit(e.target.value)} placeholder="e.g. 500" className="input-field font-mono text-sm w-36" />
          </div>
          <div className="flex justify-end gap-2">
            <button type="button" onClick={() => setEditingMeta(false)} className="btn-ghost text-xs">Cancel</button>
            <button type="submit" disabled={busy.saving || !metaHeading.trim()} className="btn-dark text-xs">Save details</button>
          </div>
        </form>
      ) : (
        <div className="mb-4">
          <p className="field-label">Original RFP requirement</p>
          <div className="sub-card whitespace-pre-wrap leading-relaxed">{section.original_text || 'No requirement text provided.'}</div>
        </div>
      )}

      {ui.notesExpanded && (
        <div id={`notes-${section.id}`} className="mb-4 sub-card">
          <div className="flex items-center justify-between mb-3">
            <span className="text-xs font-bold text-ink uppercase tracking-wider inline-flex items-center gap-2">
              <Edit3 className="w-4 h-4 text-accent" aria-hidden="true" />
              Section-specific guidance
            </span>
            <span className="help-text">Takes precedence over global notes</span>
          </div>
          {sectionNotes.length > 0 ? (
            <ul className="divide-y divide-border mb-3">
              {sectionNotes.map((n) => (
                <li key={n.id} className="py-2 text-sm text-ink flex items-center justify-between gap-2">
                  <span>{n.raw_content}</span>
                  {canEdit && <button type="button" onClick={() => actions.deleteNote(n.id)} className="btn-icon p-1 hover:text-danger flex-shrink-0" aria-label={`Delete note: ${n.raw_content.slice(0, 60)}`}>
                    <Trash2 className="w-3.5 h-3.5" aria-hidden="true" />
                  </button>}
                </li>
              ))}
            </ul>
          ) : (
            <p className="help-text italic mb-3">No section-specific guidance yet.</p>
          )}
          {canEdit && <>
          <label htmlFor={`note-input-${section.id}`} className="sr-only">
            New note for {section.heading}
          </label>
          <textarea id={`note-input-${section.id}`} rows={2} value={ui.noteInput || ''} onChange={(e) => actions.setNoteInput(section.id, e.target.value)} placeholder="e.g. Propose a headless CMS with static rendering; offer a 10% discount…" className="input-field" />
          <div className="flex justify-end mt-2">
            <button type="button" onClick={() => actions.saveNote(section.id)} disabled={busy.savingNote || !(ui.noteInput || '').trim()} className="btn-dark text-xs">
              {busy.savingNote ? 'Saving…' : 'Save note'}
            </button>
          </div>
          </>}
        </div>
      )}

      {sectionOpenQuestions.length > 0 && (
        <div className="mb-4 border-l-2 border-warning pl-4 py-2 text-ink">
          <p className="flex items-center gap-1.5 mb-2 text-xs font-semibold uppercase tracking-wider text-warning">
            <AlertTriangle className="w-3.5 h-3.5" aria-hidden="true" />
            Open gap requiring information
          </p>
          {sectionOpenQuestions.map((q) => (
            <div key={q.id} className="space-y-2 mt-2">
              <blockquote className="text-sm font-medium text-ink">{q.question}</blockquote>
              {canEdit && <>
              <label htmlFor={`inline-res-${q.id}`} className="sr-only">
                Resolution for question {q.id}
              </label>
              <textarea id={`inline-res-${q.id}`} rows={2} value={ui.resolutionInputs[q.id] || ''} onChange={(e) => actions.setResolutionInput(q.id, e.target.value)} placeholder="Enter the facts that resolve this gap, then regenerate…" className="input-field" />
              <div className="flex justify-end">
                <button type="button" onClick={() => actions.resolve(q.id, section.id)} disabled={busy.resolving[q.id] || !(ui.resolutionInputs[q.id] || '').trim()} className="btn-primary text-xs">
                  {busy.resolving[q.id] ? <Loader2 className="w-3.5 h-3.5 animate-spin" aria-hidden="true" /> : <PenLine className="w-3.5 h-3.5" aria-hidden="true" />}
                  <span>{busy.resolving[q.id] ? 'Regenerating…' : 'Resolve & regenerate'}</span>
                </button>
              </div>
              </>}
            </div>
          ))}
        </div>
      )}

      {hasDraft || section.final_content || writing ? (
        <div className="border-t border-border pt-4">
          {isSampleText(section) && (
            <p className="mb-3 border-l-2 border-warning pl-3 py-1 text-xs text-ink">
              <strong>Sample text, not a real draft.</strong> No AI model was connected, so the facts and figures below are made up. Replace them before you use this section.
            </p>
          )}
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 mb-3">
            <div className="flex flex-wrap items-center gap-1.5">
              {hasDraft ? (
                <>
                  <span className="field-label mb-0 mr-1">Provenance</span>
                  {activeSources.map((source) => (
                    <ProvenanceBadge key={source} source={source} />
                  ))}
                  {usedEngine && <EngineBadge engine={usedEngine.engine} model={usedEngine.model} />}
                </>
              ) : (
                <span className="field-label mb-0">Written by hand</span>
              )}
            </div>
            {hasDraft && <div role="tablist" aria-label={`Draft view for ${section.heading}`} onKeyDown={onTabListKeyDown} className="inline-flex rounded-md border border-border-strong p-0.5 bg-surface-raised">
              <button type="button" role="tab" aria-selected={viewMode === 'draft'} tabIndex={viewMode === 'draft' ? 0 : -1} onClick={() => actions.setViewMode(section.id, 'draft')} className={`px-3 py-1 text-xs font-semibold rounded ${viewMode === 'draft' ? 'bg-accent text-accent-ink' : 'text-ink-muted hover:text-ink'}`}>
                Draft & provenance
              </button>
              <button type="button" role="tab" aria-selected={viewMode === 'editor'} tabIndex={viewMode === 'editor' ? 0 : -1} onClick={() => actions.setViewMode(section.id, 'editor')} className={`px-3 py-1 text-xs font-semibold rounded ${viewMode === 'editor' ? 'bg-accent text-accent-ink' : 'text-ink-muted hover:text-ink'}`}>
                {canEdit ? `Editor${section.final_content ? ' · final' : ''}` : 'Final text'}
              </button>
            </div>}
          </div>

          {viewMode === 'draft' ? (
            <div className="space-y-3">
              <AnnotatedDraft draft={section.draft_content} normCat={normCat} />
              {canEdit && <div className="flex justify-end">
                <button type="button" onClick={() => actions.startEditing(section)} className="btn-ghost text-xs">
                  <Edit3 className="w-3.5 h-3.5" aria-hidden="true" />
                  <span>Edit final version</span>
                </button>
              </div>}
            </div>
          ) : !canEdit ? (
            section.final_content ? (
              <MarkdownRenderer content={section.final_content} />
            ) : (
              <p className="help-text">No final text saved yet. The draft is what will be sent.</p>
            )
          ) : (
            <div className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2 help-text">
                <span className="font-semibold uppercase tracking-wider inline-flex items-center gap-2">
                  <span>Final content editor</span>
                  {isDirty && <span className="normal-case font-mono text-warning font-semibold">· Unsaved changes</span>}
                </span>
                <span className={`font-mono ${section.word_limit && wordCount > section.word_limit ? 'text-warning font-semibold' : ''}`}>
                  {wordCount}{section.word_limit ? ` / ${section.word_limit}` : ''} word{wordCount === 1 ? '' : 's'} · {editorValue.length} chars · Cmd/Ctrl+S saves
                </span>
              </div>
              {ui.pinnedHint && (
                <div className="border-l-2 border-warning pl-3 py-1.5 text-xs flex items-start justify-between gap-3">
                  <div className="space-y-0.5 text-ink">
                    <p className="font-semibold">Red Team rewrite hint</p>
                    {ui.pinnedHint.rewrite_hint && <p className="text-ink-muted">{ui.pinnedHint.rewrite_hint}</p>}
                    {ui.pinnedHint.missing_proof?.length > 0 && (
                      <p className="text-ink-muted">Missing proof: {ui.pinnedHint.missing_proof.join('; ')}</p>
                    )}
                  </div>
                  <button type="button" onClick={() => actions.dismissHint?.(section.id)} className="btn-icon p-0.5 flex-shrink-0" aria-label="Dismiss Red Team hint">
                    <X className="w-3.5 h-3.5" aria-hidden="true" />
                  </button>
                </div>
              )}
              {draftDiffersFromFinal && (
                <p className="border-l-2 border-accent pl-3 py-1 text-xs text-ink-muted">
                  Saved final text differs from the latest AI draft. Click <strong>Reset to AI draft</strong> below if you want to pull in the regenerated draft.
                </p>
              )}
              <MarkdownToolbar onInsert={(syntax) => actions.insertMarkdown(section.id, syntax, editorRef.current)} isPreview={Boolean(ui.previewMode)} onTogglePreview={() => actions.togglePreview(section.id)} />
              {ui.previewMode ? (
                <div className="bg-surface border border-border-strong rounded-md p-4 min-h-[200px] text-sm leading-relaxed overflow-x-auto">
                  <MarkdownRenderer content={editorValue || '*No content yet.*'} />
                </div>
              ) : (
                <>
                  <label htmlFor={`editor-${section.id}`} className="sr-only">
                    Final content for {section.heading}
                  </label>
                  <textarea
                    ref={editorRef}
                    id={`editor-${section.id}`}
                    rows={9}
                    value={editorValue}
                    onKeyDown={handleEditorKeyDown}
                    onChange={(e) => actions.setEditorContent(section.id, e.target.value)}
                    placeholder="Edit the final section response. Markdown supported."
                    className="input-field font-mono leading-relaxed resize-y"
                  />
                </>
              )}
              <div className="flex flex-wrap items-center justify-between gap-2">
                {hasDraft ? (
                  <button type="button" onClick={() => actions.setEditorContent(section.id, section.draft_content)} className="btn-ghost text-xs">
                    <Copy className="w-3.5 h-3.5" aria-hidden="true" />
                    <span>Reset to AI draft</span>
                  </button>
                ) : (
                  <span />
                )}
                <button type="button" onClick={() => actions.saveFinal(section.id)} disabled={busy.savingEditor} className="btn-dark text-xs">
                  {busy.savingEditor ? <Loader2 className="w-3.5 h-3.5 animate-spin" aria-hidden="true" /> : <Check className="w-3.5 h-3.5" aria-hidden="true" />}
                  <span>{busy.savingEditor ? 'Saving…' : 'Save final response'}</span>
                </button>
              </div>
            </div>
          )}
        </div>
      ) : (
        <div className="border-t border-border pt-4 flex flex-col sm:flex-row items-center justify-between gap-3">
          <p className="help-text">No draft for this section yet.</p>
          {canEdit && <div className="flex flex-wrap items-center gap-2">
          <button type="button" onClick={() => setWriting(true)} disabled={busy.drafting} className="btn-secondary text-xs">
            <Edit3 className="w-3.5 h-3.5" aria-hidden="true" />
            <span>Write it myself</span>
          </button>
          <button type="button" onClick={() => actions.generate(section.id)} disabled={busy.drafting} className="btn-primary text-xs">
            {busy.drafting ? <Loader2 className="w-3.5 h-3.5 animate-spin" aria-hidden="true" /> : <PenLine className="w-3.5 h-3.5" aria-hidden="true" />}
            <span>{busy.drafting ? 'Synthesising context…' : 'Generate first draft'}</span>
          </button>
          </div>}
        </div>
      )}
    </article>
  );
}
