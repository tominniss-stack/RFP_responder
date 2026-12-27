import React, { useState, useEffect, useCallback } from 'react';
import { Check, MessageSquare, RotateCcw, Send, Trash2 } from 'lucide-react';
import { api } from '../../services/api';
import { useToast } from '../Toast';
import { useConfirm } from '../ConfirmDialog';

const APPROVAL_META = {
  draft: { label: 'Draft', dot: 'bg-ink-muted/60', text: 'text-ink-muted' },
  in_review: { label: 'In review', dot: 'bg-warning', text: 'text-warning' },
  changes_requested: { label: 'Changes requested', dot: 'bg-danger', text: 'text-danger' },
  approved: { label: 'Approved', dot: 'bg-success', text: 'text-success' },
};

export default function ReviewApprovalPanel({ rfp, sections = [], userRole = 'admin', onRFPUpdated, onReload }) {
  const toast = useToast();
  const confirm = useConfirm();
  const [comments, setComments] = useState([]);
  const [loading, setLoading] = useState(true);
  const [newBody, setNewBody] = useState('');
  const [newSectionId, setNewSectionId] = useState('');
  const [submitting, setSubmitting] = useState(false);

  const [approvalNotes, setApprovalNotes] = useState(rfp.approval_notes || '');
  const [savingApproval, setSavingApproval] = useState(false);
  const [changedNotice, setChangedNotice] = useState(false);

  const canApprove = ['admin', 'brand_lead', 'viewer'].includes(userRole);
  const approvalStatus = rfp.approval_status || 'draft';
  const meta = APPROVAL_META[approvalStatus] || APPROVAL_META.draft;

  const loadComments = useCallback(async () => {
    setLoading(true);
    try {
      const data = await api.getComments(rfp.id);
      setComments(Array.isArray(data) ? data : []);
    } catch (err) {
      toast.error(err.message || 'Could not load review comments.');
    } finally {
      setLoading(false);
    }
  }, [rfp.id]);

  useEffect(() => {
    loadComments();
  }, [loadComments]);

  async function handleAddComment(e) {
    e.preventDefault();
    if (!newBody.trim()) return;
    setSubmitting(true);
    try {
      await api.createComment(rfp.id, {
        body: newBody.trim(),
        section_id: newSectionId ? Number(newSectionId) : null,
      });
      setNewBody('');
      setNewSectionId('');
      toast.success('Review feedback added.');
      loadComments();
    } catch (err) {
      toast.error(err.message || 'Could not add comment.');
    } finally {
      setSubmitting(false);
    }
  }

  async function handleToggleComment(comment) {
    const next = comment.status === 'resolved' ? 'open' : 'resolved';
    try {
      await api.updateCommentStatus(rfp.id, comment.id, next);
      loadComments();
    } catch (err) {
      toast.error(err.message || 'Could not update comment status.');
    }
  }

  async function handleDeleteComment(commentId) {
    try {
      await api.deleteComment(rfp.id, commentId);
      loadComments();
    } catch (err) {
      toast.error(err.message || 'Could not delete comment.');
    }
  }

  async function handleSetApproval(nextStatus) {
    if (nextStatus === 'approved') {
      const openCommentCount = comments.filter((c) => c.status === 'open').length;
      const markerCount = sections.reduce(
        (acc, s) => acc + ((s.final_content || s.draft_content || '').match(/\[MORE INFO REQUIRED:[^\]]+\]/g) || []).length,
        0
      );
      if (openCommentCount > 0 || markerCount > 0) {
        const parts = [];
        if (openCommentCount > 0) parts.push(`${openCommentCount} open review comment${openCommentCount === 1 ? '' : 's'}`);
        if (markerCount > 0) parts.push(`${markerCount} unresolved [MORE INFO REQUIRED] marker${markerCount === 1 ? '' : 's'}`);
        const ok = await confirm({
          title: 'Approve with open items?',
          message: `This proposal still has ${parts.join(' and ')}. Approve anyway?`,
          confirmLabel: 'Approve anyway',
        });
        if (!ok) return;
      }
    }
    setSavingApproval(true);
    try {
      const res = await api.setApproval(rfp.id, {
        approval_status: nextStatus,
        approval_notes: approvalNotes,
        // The version on this screen, so an approval can't cover edits made after it was opened.
        content_version: rfp.content_version,
      });
      setChangedNotice(false);
      toast.success(`Proposal marked "${(APPROVAL_META[nextStatus] || APPROVAL_META.draft).label}".`);
      onRFPUpdated?.({
        ...rfp,
        approval_status: res.approval_status,
        approved_by: res.approved_by,
        approved_at: res.approved_at,
        approval_notes: res.approval_notes,
      });
    } catch (err) {
      toast.error(err.message || 'Could not update approval status.');
      if (err.status === 409) {
        try {
          await onReload?.();
          setChangedNotice(true);
        } catch (reloadErr) {
          toast.error(reloadErr.message || 'Could not load the latest version.');
        }
      }
    } finally {
      setSavingApproval(false);
    }
  }

  const openCount = comments.filter((c) => c.status === 'open').length;

  return (
    <div className="space-y-8 max-w-4xl">
      {/* Final approval workflow */}
      <section className="card space-y-4" aria-labelledby="approval-heading">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 pb-3 border-b border-border">
          <div>
            <h2 id="approval-heading" className="text-lg font-bold text-ink">
              Review &amp; final approval
            </h2>
            <p className="help-text mt-0.5">
              Read-only reviewers can leave feedback and approve or request changes without editing bid content.
            </p>
          </div>
          <span className={`inline-flex items-center gap-1.5 text-xs font-semibold ${meta.text}`}>
            <span className={`w-1.5 h-1.5 rounded-sm ${meta.dot}`} aria-hidden="true" />
            <span>{meta.label}</span>
          </span>
        </div>

        {rfp.approved_by && approvalStatus === 'approved' && (
          <p className="text-xs text-ink-muted border-l-2 border-success pl-3 py-1">
            Approved by <strong className="text-ink">{rfp.approved_by}</strong>
            {rfp.approved_at ? ` on ${new Date(rfp.approved_at).toLocaleString('en-GB')}` : ''}.
          </p>
        )}

        {changedNotice && (
          <p role="alert" className="text-xs text-ink border-l-2 border-warning pl-3 py-1">
            This bid changed after you opened it, so it wasn’t approved. The latest version is now loaded: check the
            sections and pricing, then approve.
          </p>
        )}

        <div>
          <label htmlFor="approval-notes" className="field-label">
            Sign-off or revision note
          </label>
          <textarea
            id="approval-notes"
            rows={2}
            value={approvalNotes}
            onChange={(e) => setApprovalNotes(e.target.value)}
            placeholder="e.g. Approved subject to checking VAT line, or clarify SLA response times in section 5…"
            className="input-field"
          />
        </div>

        <div className="flex flex-wrap items-center gap-2 pt-1">
          {approvalStatus !== 'in_review' && (
            <button
              type="button"
              disabled={savingApproval}
              onClick={() => handleSetApproval('in_review')}
              className="btn-secondary text-xs"
            >
              Submit for review
            </button>
          )}
          {canApprove && (
            <>
              <button
                type="button"
                disabled={savingApproval}
                onClick={() => handleSetApproval('changes_requested')}
                className="btn-secondary text-xs"
              >
                Request changes
              </button>
              <button
                type="button"
                disabled={savingApproval}
                onClick={() => handleSetApproval('approved')}
                className="btn-primary text-xs"
              >
                <Check className="w-3.5 h-3.5" aria-hidden="true" />
                <span>Approve proposal</span>
              </button>
            </>
          )}
          {!canApprove && (
            <span className="help-text">A reviewer, brand/commercial lead, or admin records final approval.</span>
          )}
        </div>
      </section>

      {/* Review comments feed */}
      <section className="space-y-4" aria-labelledby="comments-heading">
        <div className="flex items-baseline justify-between pb-3 border-b border-border">
          <div className="flex items-baseline gap-2.5">
            <h2 id="comments-heading" className="text-lg font-bold text-ink">
              Review feedback
            </h2>
            <span className="text-xs font-mono text-ink-muted">
              {openCount} open · {comments.length} total
            </span>
          </div>
        </div>

        <form onSubmit={handleAddComment} className="space-y-3 pb-5 border-b border-border">
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div className="sm:col-span-2">
              <label htmlFor="review-comment-body" className="sr-only">
                Review feedback
              </label>
              <textarea
                id="review-comment-body"
                rows={2}
                value={newBody}
                onChange={(e) => setNewBody(e.target.value)}
                placeholder="Leave feedback, flag a risk, or ask the bid team to clarify something…"
                className="input-field"
              />
            </div>
            <div className="flex flex-col justify-between gap-2">
              <div>
                <label htmlFor="review-comment-section" className="sr-only">
                  Section (optional)
                </label>
                <select
                  id="review-comment-section"
                  value={newSectionId}
                  onChange={(e) => setNewSectionId(e.target.value)}
                  className="input-field text-xs"
                >
                  <option value="">General proposal feedback</option>
                  {sections.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.heading}
                    </option>
                  ))}
                </select>
              </div>
              <button type="submit" disabled={submitting || !newBody.trim()} className="btn-primary text-xs w-full">
                <Send className="w-3.5 h-3.5" aria-hidden="true" />
                <span>{submitting ? 'Posting…' : 'Post feedback'}</span>
              </button>
            </div>
          </div>
        </form>

        {loading ? (
          <p className="py-6 text-sm text-ink-muted" role="status">Loading feedback…</p>
        ) : comments.length === 0 ? (
          <div className="py-8 text-center text-ink-muted">
            <MessageSquare className="w-6 h-6 mx-auto mb-2" aria-hidden="true" />
            <p className="text-sm font-medium text-ink">No review feedback yet</p>
            <p className="text-xs mt-0.5">Add comments here for the bid team to address before final approval.</p>
          </div>
        ) : (
          <ul className="divide-y divide-border list-none p-0 m-0">
            {comments.map((c) => {
              const sec = c.section_id ? sections.find((s) => s.id === c.section_id) : null;
              const isResolved = c.status === 'resolved';
              return (
                <li key={c.id} className="py-4 flex flex-col sm:flex-row sm:items-start justify-between gap-3">
                  <div className="min-w-0 space-y-1">
                    <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-ink-muted">
                      <span className="font-semibold text-ink">{c.author_email}</span>
                      <span className="font-mono">{c.author_role}</span>
                      {sec && (
                        <>
                          <span>·</span>
                          <span className="text-accent">{sec.heading}</span>
                        </>
                      )}
                      <span>·</span>
                      <span>{c.created_at ? new Date(c.created_at + 'Z').toLocaleString('en-GB') : ''}</span>
                    </div>
                    <p className={`text-sm leading-relaxed whitespace-pre-wrap ${isResolved ? 'text-ink-muted line-through' : 'text-ink'}`}>
                      {c.body}
                    </p>
                    {isResolved && c.resolved_by && (
                      <p className="text-xs text-ink-muted">Resolved by {c.resolved_by}</p>
                    )}
                  </div>
                  <div className="flex items-center gap-2 flex-shrink-0">
                    <button
                      type="button"
                      onClick={() => handleToggleComment(c)}
                      className="inline-flex items-center gap-1 text-xs font-medium text-ink-muted hover:text-ink underline underline-offset-2"
                    >
                      {isResolved ? (
                        <>
                          <RotateCcw className="w-3 h-3" aria-hidden="true" />
                          <span>Reopen</span>
                        </>
                      ) : (
                        <>
                          <Check className="w-3 h-3" aria-hidden="true" />
                          <span>Resolve</span>
                        </>
                      )}
                    </button>
                    <button
                      type="button"
                      onClick={() => handleDeleteComment(c.id)}
                      className="btn-icon p-1 hover:text-danger"
                      aria-label="Delete comment"
                    >
                      <Trash2 className="w-3.5 h-3.5" aria-hidden="true" />
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </section>
    </div>
  );
}
