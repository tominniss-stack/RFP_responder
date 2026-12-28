import React, { useState } from 'react';
import { ArrowUpRight, Check, Copy, Download, Edit2, FileText, Printer, Save } from 'lucide-react';
import { MarkdownRenderer, MarkdownToolbar } from '../MarkdownRenderer';
import { api } from '../../services/api';
import Logo from '../Logo';
import { DEFAULT_AGENCY_NAME } from '../../utils/branding';
import { isSampleText, sortSections } from './markdownInsert';

function formatSectionHeading(idx, rawHeading) {
  const heading = String(rawHeading || `Section ${idx}`).trim();
  const num = String(idx).padStart(2, '0');
  const secWord = heading.match(/^\s*section\s+\d+(?:\.0)?\s*[:.\-)]\s*(.+)$/i);
  if (secWord && secWord[1].trim()) return { prefix: num, title: secWord[1].trim() };
  const top = heading.match(/^\s*(\d{1,3})(?:\.0\.?\s+|[:.\)\-]\s+)(.+)$/);
  if (top && top[2].trim()) return { prefix: num, title: top[2].trim() };
  if (/^\s*\d{1,3}\.\d+(?:\.\d+)*\s*[:.\)\-\s]+\S/.test(heading)) return { prefix: null, title: heading };
  return { prefix: num, title: heading };
}

function formatUkDate(raw, fallback = 'TBD') {
  if (!raw) return fallback;
  const d = new Date(raw);
  if (isNaN(d.getTime())) return String(raw);
  return d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' });
}

export default function FullDocumentView({ canEdit = true, rfp, sections, branding = {}, isDark = false, readiness = null, onSyncPricing, syncingPricing = false, copied, onCopy, onExport, onDownloadDocx, onDownloadPdf, downloadingFormat = null, exporting, inline, onStartInline, onInlineChange, onInlineInsert, onInlineSave, onInlineCancel, inlinePreview, onToggleInlinePreview }) {
  const sorted = sortSections(sections);
  const [draftWatermark, setDraftWatermark] = useState(rfp?.approval_status !== 'approved');
  const [stripMarkers, setStripMarkers] = useState(false);
  const sampleCount = sections.filter(isSampleText).length;
  const wordCount = sections.reduce((acc, s) => acc + (s.final_content || s.draft_content || '').split(/\s+/).filter(Boolean).length, 0);
  const agencyName = branding.agency_name || DEFAULT_AGENCY_NAME;
  const coverSubtitle = branding.doc_cover_subtitle || 'Proposal response';
  const showTagline = Boolean(branding.doc_cover_show_tagline);
  const logoSrc = isDark ? branding.logo_dark || branding.logo_light : branding.logo_light || branding.logo_dark;
  const legalLine = [
    branding.doc_company_legal_name,
    branding.doc_company_jurisdiction,
    branding.doc_company_reg_number,
    branding.doc_vat_number,
    branding.doc_registered_address,
    branding.doc_contact_line,
  ].filter(Boolean).join(' · ');
  const footerText = branding.doc_footer_text
    ? branding.doc_footer_text.replaceAll('{{agency_name}}', agencyName).replaceAll('{{client_name}}', rfp.client_name || '')
    : `Confidential — prepared for ${rfp.client_name || 'Client'}`;
  const footerImg = branding.doc_footer_image || '';
  const showFooterImg = Boolean(footerImg && branding.doc_footer_image_position && branding.doc_footer_image_position !== 'none');

  return (
    <div className="space-y-6">
      <div className="card p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-4 print:hidden">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded bg-accent-soft text-accent flex items-center justify-center flex-shrink-0">
            <FileText className="w-5 h-5" aria-hidden="true" />
          </div>
          <div>
            <h2 className="text-base font-bold text-ink">Complete proposal document</h2>
            <p className="help-text font-mono">
              {sections.length} sections · {wordCount} words drafted
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" onClick={onCopy} className="btn-secondary text-xs">
            {copied ? <Check className="w-3.5 h-3.5 text-success" aria-hidden="true" /> : <Copy className="w-3.5 h-3.5" aria-hidden="true" />}
            <span>{copied ? 'Copied' : 'Copy Markdown'}</span>
          </button>
          <button type="button" onClick={() => window.print()} className="btn-secondary text-xs">
            <Printer className="w-3.5 h-3.5" aria-hidden="true" />
            <span>Print / save PDF</span>
          </button>
          <button
            type="button"
            disabled={downloadingFormat === 'docx'}
            onClick={() => (onDownloadDocx ? onDownloadDocx() : window.open(api.getDocxExportUrl(rfp.id), '_blank'))}
            className="btn-secondary text-xs"
          >
            <Download className="w-3.5 h-3.5" aria-hidden="true" />
            <span>{downloadingFormat === 'docx' ? 'Preparing…' : 'Download .docx'}</span>
          </button>
          <button
            type="button"
            disabled={downloadingFormat === 'pdf'}
            onClick={() => (onDownloadPdf ? onDownloadPdf({ draftWatermark, stripMarkers }) : window.open(api.getPdfExportUrl(rfp.id), '_blank'))}
            className="btn-secondary text-xs"
          >
            <Download className="w-3.5 h-3.5" aria-hidden="true" />
            <span>{downloadingFormat === 'pdf' ? 'Preparing…' : 'Download PDF'}</span>
          </button>
          {canEdit && <button type="button" onClick={onExport} disabled={exporting || sections.length === 0} className="btn-primary text-xs">
            <ArrowUpRight className="w-3.5 h-3.5" aria-hidden="true" />
            <span>Export to Google Doc</span>
          </button>}
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-x-6 gap-y-2 text-xs text-ink-muted max-w-4xl mx-auto print:hidden">
        <label className="inline-flex items-center gap-2 cursor-pointer">
          <input
            type="checkbox"
            checked={draftWatermark}
            onChange={(e) => setDraftWatermark(e.target.checked)}
            className="rounded border-border-strong text-accent focus:ring-accent"
          />
          <span>Add DRAFT watermark to PDF</span>
        </label>
        <label className="inline-flex items-center gap-2 cursor-pointer">
          <input
            type="checkbox"
            checked={stripMarkers}
            onChange={(e) => setStripMarkers(e.target.checked)}
            className="rounded border-border-strong text-accent focus:ring-accent"
          />
          <span>Strip [MORE INFO REQUIRED] markers in PDF</span>
        </label>
      </div>

      {sampleCount > 0 && (
        <div role="alert" className="border-l-2 border-warning pl-4 py-2 text-xs max-w-4xl mx-auto print:hidden space-y-0.5">
          <p className="font-semibold text-ink">
            {sampleCount} section{sampleCount === 1 ? ' is' : 's are'} sample text, not a real draft
          </p>
          <p className="text-ink-muted">No AI model was connected when {sampleCount === 1 ? 'it was' : 'they were'} generated, so the facts and figures are made up. Replace {sampleCount === 1 ? 'it' : 'them'} before you send this.</p>
        </div>
      )}

      {readiness?.expired_accreditations?.length > 0 && (
        <div role="alert" className="border-l-2 border-warning pl-4 py-2 text-xs max-w-4xl mx-auto print:hidden space-y-0.5">
          <p className="font-semibold text-ink">Expired KB accreditation{readiness.expired_accreditations.length === 1 ? '' : 's'} detected</p>
          <p className="text-ink-muted">
            {readiness.expired_accreditations.map((a) => `${a.title} (expired ${a.expiry})`).join(' · ')}. Renew in Knowledge Base before citing.
          </p>
        </div>
      )}

      {readiness?.pricing_out_of_sync && (
        <div role="alert" className="border-l-2 border-warning pl-4 py-2 flex flex-col sm:flex-row sm:items-center justify-between gap-3 text-xs max-w-4xl mx-auto print:hidden">
          <div className="space-y-0.5">
            <p className="font-semibold text-ink">Pricing section is out of sync with the Pricing &amp; discounts builder</p>
            <p className="text-ink-muted">
              Latest builder total: <strong className="text-ink font-mono">£{Number(readiness.vat_mode === 'uk_20' ? readiness.pricing_expected_total : readiness.pricing_expected_net).toLocaleString('en-GB', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</strong>{' '}
              ({readiness.vat_mode === 'uk_20' ? 'inc-VAT' : 'ex-VAT'}). Insert it before sending to avoid quoting stale master rates.
            </p>
          </div>
          {canEdit && onSyncPricing && (
            <button type="button" onClick={onSyncPricing} disabled={syncingPricing} className="btn-secondary text-xs flex-shrink-0">
              {syncingPricing ? 'Updating…' : 'Update pricing section'}
            </button>
          )}
        </div>
      )}

      <div className="card p-6 sm:p-12 space-y-10 max-w-4xl mx-auto print:shadow-none print:border-0">
        <header className="border-b-2 border-ink pb-8">
          <div className="flex items-center gap-2.5 mb-3">
            <Logo className="w-7 h-7" src={logoSrc} title={agencyName} />
            <p className="text-xs font-mono uppercase tracking-widest text-ink-muted">
              {showTagline ? `${agencyName} · ${coverSubtitle}` : agencyName}
            </p>
          </div>
          <h2 className="text-3xl sm:text-4xl font-black text-ink tracking-tight mb-4">{rfp.client_name}</h2>
          <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-ink-muted">
            <span>
              <strong className="text-ink">Deadline:</strong> {formatUkDate(rfp.deadline)}
            </span>
            <span aria-hidden="true">·</span>
            <span>
              <strong className="text-ink">Submitted:</strong> {rfp.date_submitted ? formatUkDate(rfp.date_submitted) : 'Draft'}
            </span>
            <span aria-hidden="true">·</span>
            <span>
              <strong className="text-ink">Status:</strong> {rfp.status || 'Draft'}
            </span>
          </p>
        </header>

        {sorted.length === 0 ? (
          <p className="text-sm text-ink-muted italic text-center py-10">No sections defined for this proposal yet.</p>
        ) : (
          sorted.map((sec, idx) => {
            const content = sec.final_content || sec.draft_content;
            const isEditing = inline.sectionId === sec.id;
            const { prefix, title } = formatSectionHeading(idx + 1, sec.heading);
            return (
              <section key={sec.id || idx} className="space-y-3 pb-8 border-b border-border last:border-b-0" aria-labelledby={`doc-sec-${sec.id}`}>
                <div className="flex items-center justify-between gap-3">
                  <h3 id={`doc-sec-${sec.id}`} className="text-xl font-bold text-ink flex items-baseline gap-2">
                    {prefix && <span className="text-xs font-mono font-bold text-ink-muted">{prefix}.</span>}
                    {title}
                  </h3>
                  {canEdit && !isEditing && (
                    <button type="button" onClick={() => onStartInline(sec)} className="btn-secondary text-xs px-2.5 py-1 print:hidden" aria-label={`Edit section ${sec.heading}`}>
                      <Edit2 className="w-3 h-3" aria-hidden="true" />
                      <span>Edit</span>
                    </button>
                  )}
                </div>

                {isEditing ? (
                  <div className="space-y-3">
                    <MarkdownToolbar onInsert={onInlineInsert} isPreview={inlinePreview} onTogglePreview={onToggleInlinePreview} />
                    {inlinePreview ? (
                      <div className="bg-surface border border-border-strong rounded-md p-4 min-h-[160px] text-sm">
                        <MarkdownRenderer content={inline.content || '*No content yet.*'} />
                      </div>
                    ) : (
                      <>
                        <label htmlFor={`inline-editor-${sec.id}`} className="sr-only">
                          Edit {sec.heading}
                        </label>
                        <textarea id={`inline-editor-${sec.id}`} rows={10} value={inline.content} onChange={(e) => onInlineChange(e.target.value)} className="input-field font-mono leading-relaxed" />
                      </>
                    )}
                    <div className="flex items-center justify-end gap-2">
                      <button type="button" onClick={onInlineCancel} className="btn-secondary text-xs">
                        Cancel
                      </button>
                      <button type="button" disabled={inline.saving} onClick={() => onInlineSave(sec.id)} className="btn-primary text-xs">
                        <Save className="w-3.5 h-3.5" aria-hidden="true" />
                        <span>{inline.saving ? 'Saving…' : 'Save'}</span>
                      </button>
                    </div>
                  </div>
                ) : content ? (
                  <MarkdownRenderer content={content} />
                ) : (
                  <p className="p-4 bg-surface-raised border border-dashed border-border-strong rounded text-xs text-ink-muted italic">No draft generated for this section yet.</p>
                )}
              </section>
            );
          })
        )}

        {(footerText || legalLine || showFooterImg) && (
          <footer className="pt-6 border-t border-border space-y-2 text-xs text-ink-muted">
            <div className={`flex flex-wrap items-center justify-between gap-3 ${branding.doc_footer_image_position === 'center' ? 'flex-col text-center' : ''}`}>
              <div className="space-y-0.5 min-w-0">
                {footerText && <p>{footerText}</p>}
                {legalLine && <p className="text-ink-muted">{legalLine}</p>}
              </div>
              {showFooterImg && (
                <img src={footerImg} alt="Document footer badge" className="h-8 w-auto object-contain flex-shrink-0" />
              )}
            </div>
          </footer>
        )}
      </div>
    </div>
  );
}
