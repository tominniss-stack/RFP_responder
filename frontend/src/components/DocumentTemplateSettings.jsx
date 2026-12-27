import React, { useState } from 'react';
import { Save, Upload, X } from 'lucide-react';
import { useToast } from './Toast';

const MAX_IMG_BYTES = 450 * 1024;
const ACCEPTED_TYPES = ['image/png', 'image/jpeg', 'image/webp', 'image/svg+xml'];

function ImageUploader({ id, label, description, value, onChange, hint = 'PNG or JPEG recommended for PDF and Word exports (max 450 KB).' }) {
  const toast = useToast();
  const isSvg = Boolean(value && value.startsWith('data:image/svg+xml'));
  const isWebp = Boolean(value && value.startsWith('data:image/webp'));

  function handleFile(e) {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    if (!ACCEPTED_TYPES.includes(file.type)) {
      toast.error('Upload a PNG, JPEG, WebP, or SVG image.');
      return;
    }
    if (file.size > MAX_IMG_BYTES) {
      toast.error('Image must be under 450 KB.');
      return;
    }
    const reader = new FileReader();
    reader.onload = () => onChange(String(reader.result || ''));
    reader.readAsDataURL(file);
  }

  return (
    <div className="py-4 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
      <div className="min-w-0 space-y-0.5">
        <label htmlFor={id} className="block text-sm font-semibold text-ink">
          {label}
        </label>
        <p className="help-text">{description}</p>
        <p className="help-text">{hint}</p>
        {(isSvg || isWebp) && (
          <p className="text-xs text-ink font-medium border-l-2 border-warning pl-2 mt-1">
            {isSvg
              ? 'SVG logos render cleanly in web previews and PDF exports; Word (.docx) exports require PNG or JPEG.'
              : 'WebP images show in web previews, while PDF accepts PNG, JPEG, or SVG and Word (.docx) requires PNG or JPEG.'}
          </p>
        )}
      </div>
      <div className="flex items-center gap-3 flex-shrink-0">
        <div className="w-24 h-12 rounded border border-border bg-surface flex items-center justify-center p-1 overflow-hidden">
          {value ? (
            <img src={value} alt={label} className="max-h-full max-w-full object-contain" />
          ) : (
            <span className="text-xs text-ink-muted">None</span>
          )}
        </div>
        <label htmlFor={id} className="btn-secondary text-xs cursor-pointer">
          <Upload className="w-3.5 h-3.5" aria-hidden="true" />
          <span>Upload</span>
          <input
            id={id}
            type="file"
            accept=".png,.jpg,.jpeg,.webp,.svg,image/png,image/jpeg,image/webp,image/svg+xml"
            onChange={handleFile}
            className="sr-only"
          />
        </label>
        {value && (
          <button
            type="button"
            onClick={() => onChange('')}
            className="btn-icon hover:text-danger"
            aria-label={`Remove ${label}`}
          >
            <X className="w-4 h-4" aria-hidden="true" />
          </button>
        )}
      </div>
    </div>
  );
}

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

function interpolatePreview(str, agency, client) {
  return String(str || '').replaceAll('{{agency_name}}', agency).replaceAll('{{client_name}}', client);
}

function TemplateMiniPreview({ formData }) {
  const agency = formData.agency_name || 'Another Marketing Agency';
  const client = 'Harbourview NHS Trust';
  const headerText = formData.doc_header_text ? interpolatePreview(formData.doc_header_text, agency, client) : agency;
  const footerText = formData.doc_footer_text !== undefined && formData.doc_footer_text !== ''
    ? interpolatePreview(formData.doc_footer_text, agency, client)
    : `Confidential — prepared for ${client}`;
  const headerImg = formData.doc_header_logo || formData.logo_light || '';
  const footerImg = formData.doc_footer_image || '';
  const legalParts = [
    formData.doc_company_legal_name,
    formData.doc_company_jurisdiction,
    formData.doc_company_reg_number,
    formData.doc_vat_number,
    formData.doc_registered_address,
    formData.doc_contact_line,
  ].filter(Boolean);
  const legalLine = legalParts.join(' · ');
  const diffFirst = Boolean(formData.doc_different_first_page);

  return (
    <div className="space-y-3">
      <div className="flex items-baseline justify-between">
        <h3 className="text-sm font-bold text-ink">Live export preview</h3>
        <span className="text-xs font-mono text-ink-muted uppercase">{formData.doc_page_size || 'a4'}</span>
      </div>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
        {/* Page 1 / Cover */}
        <div className="bg-surface border border-border rounded overflow-hidden flex flex-col justify-between min-h-[260px]">
          <div>
            {formData.doc_show_cover_accent_bar && <div className="h-2 bg-accent w-full" aria-hidden="true" />}
            {!diffFirst && (
              <div className="px-4 py-2 border-b border-border flex items-center justify-between gap-2 text-xs text-ink-muted">
                <div className="flex items-center gap-2 min-w-0">
                  {headerImg && formData.doc_header_image_position === 'left' && (
                    <img src={headerImg} alt="" className="h-4 w-auto object-contain" />
                  )}
                  <span className="truncate font-semibold text-ink">{headerText}</span>
                </div>
                {formData.doc_header_show_client && <span className="truncate">{client}</span>}
              </div>
            )}
            <div className="px-5 pt-7 pb-5 space-y-2">
              {formData.logo_light && (
                <img src={formData.logo_light} alt="" className="h-6 w-auto object-contain mb-2" />
              )}
              <p className="text-xs font-semibold uppercase tracking-wide text-accent truncate">
                {formData.doc_cover_show_tagline ? `${agency} · ${formData.product_tagline || 'RFP Response Assistant'}` : agency}
              </p>
              <p className="text-lg font-bold text-ink leading-tight">{client}</p>
              <p className="text-xs text-ink-muted">{formData.doc_cover_subtitle || 'Proposal Response'}</p>
              <div className="h-0.5 w-10 bg-accent mt-3" aria-hidden="true" />
              {formData.doc_show_toc && (
                <div className="pt-4 space-y-1 text-xs text-ink-muted font-mono">
                  <p>01. Agency Overview &amp; Credentials</p>
                  <p>02. Headless CMS Architecture</p>
                  <p>03. Commercial Pricing Schedule</p>
                </div>
              )}
            </div>
          </div>
          {(!diffFirst || formData.doc_cover_show_legal_footer) && (legalLine || (footerImg && formData.doc_footer_image_position !== 'none')) && (
            <div className="px-4 py-2 border-t border-border space-y-1">
              {!diffFirst && (
                <div className="flex items-center justify-between text-xs text-ink-muted">
                  <span className="truncate">{footerText}</span>
                  {formData.doc_show_page_numbers && <span className="font-mono flex-shrink-0">Page 1 of 2</span>}
                </div>
              )}
              <div className={`flex items-center gap-2 ${formData.doc_footer_image_position === 'center' ? 'flex-col' : formData.doc_footer_image_position === 'right' ? 'flex-row-reverse justify-between' : ''}`}>
                {footerImg && formData.doc_footer_image_position !== 'none' && (
                  <img src={footerImg} alt="" className="h-4 w-auto object-contain flex-shrink-0" />
                )}
                {legalLine && <p className="text-xs text-ink-muted truncate">{legalLine}</p>}
              </div>
            </div>
          )}
        </div>

        {/* Page 2 / Body */}
        <div className="bg-surface border border-border rounded overflow-hidden flex flex-col justify-between min-h-[260px]">
          <div>
            <div className="px-4 py-2 border-b border-border flex items-center justify-between gap-2 text-xs text-ink-muted">
              <div className="flex items-center gap-2 min-w-0">
                {headerImg && formData.doc_header_image_position === 'left' && (
                  <img src={headerImg} alt="" className="h-4 w-auto object-contain" />
                )}
                <span className="truncate font-semibold text-ink">{headerText}</span>
              </div>
              <div className="flex items-center gap-2 min-w-0">
                {formData.doc_header_show_client && <span className="truncate">{client}</span>}
                {headerImg && formData.doc_header_image_position === 'right' && (
                  <img src={headerImg} alt="" className="h-4 w-auto object-contain" />
                )}
              </div>
            </div>
            <div className="px-5 py-5 space-y-2">
              <p className="text-xs font-mono font-semibold text-accent">SECTION 01</p>
              <p className="text-base font-bold text-ink">Agency Overview &amp; Credentials</p>
              <div className="space-y-1.5 pt-1" aria-hidden="true">
                <div className="h-2 w-full bg-border rounded-sm" />
                <div className="h-2 w-11/12 bg-border rounded-sm" />
                <div className="h-2 w-4/5 bg-border rounded-sm" />
              </div>
            </div>
          </div>
          <div className="px-4 py-2 border-t border-border space-y-1">
            <div className="flex items-center justify-between gap-2 text-xs text-ink-muted">
              <span className="truncate">{footerText}</span>
              {formData.doc_show_page_numbers && (
                <span className="font-mono flex-shrink-0">
                  {diffFirst ? 'Page 1 of 1' : 'Page 2 of 2'}
                </span>
              )}
            </div>
            {(legalLine || (footerImg && formData.doc_footer_image_position !== 'none')) && (
              <div className={`flex items-center gap-2 ${formData.doc_footer_image_position === 'center' ? 'flex-col' : formData.doc_footer_image_position === 'right' ? 'flex-row-reverse justify-between' : ''}`}>
                {footerImg && formData.doc_footer_image_position !== 'none' && (
                  <img src={footerImg} alt="" className="h-4 w-auto object-contain flex-shrink-0" />
                )}
                {legalLine && <p className="text-xs text-ink-muted truncate">{legalLine}</p>}
              </div>
            )}
          </div>
        </div>
      </div>
      <p className="help-text">
        Applied consistently to both PDF and Word (.docx) exports. Placeholders supported: <code className="font-mono">{'{{agency_name}}'}</code> and <code className="font-mono">{'{{client_name}}'}</code>.
      </p>
    </div>
  );
}

export default function DocumentTemplateSettings({ formData, setFormData, saving, onSave }) {
  const [savingLocal, setSavingLocal] = useState(false);

  function set(field, val) {
    setFormData((prev) => ({ ...prev, [field]: val }));
  }

  async function handleSubmit(e) {
    e.preventDefault();
    setSavingLocal(true);
    try {
      await onSave(e);
    } finally {
      setSavingLocal(false);
    }
  }

  const busy = saving || savingLocal;

  return (
    <form onSubmit={handleSubmit} className="space-y-8 max-w-4xl">
      <div className="space-y-1 pb-4 border-b border-border">
        <h2 className="text-lg font-bold text-ink">Document template</h2>
        <p className="help-text">
          Control how exported PDF and Word (.docx) proposals look — page size, cover page behaviour, header and footer images, and statutory company details.
        </p>
      </div>

      <TemplateMiniPreview formData={formData} />

      {/* Page layout & cover */}
      <section className="space-y-2 pt-2 border-t border-border" aria-labelledby="tpl-layout-heading">
        <h3 id="tpl-layout-heading" className="text-base font-bold text-ink pt-4">
          Page layout &amp; cover page
        </h3>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 py-3">
          <div>
            <label htmlFor="doc-page-size" className="field-label">Page size</label>
            <select
              id="doc-page-size"
              value={formData.doc_page_size || 'a4'}
              onChange={(e) => set('doc_page_size', e.target.value)}
              className="input-field"
            >
              <option value="a4">A4 (210 × 297 mm — UK / international)</option>
              <option value="letter">US Letter (8.5 × 11 in)</option>
            </select>
          </div>
          <div>
            <label htmlFor="doc-cover-subtitle" className="field-label">Cover subtitle</label>
            <input
              id="doc-cover-subtitle"
              type="text"
              value={formData.doc_cover_subtitle || ''}
              onChange={(e) => set('doc_cover_subtitle', e.target.value)}
              placeholder="Proposal Response"
              className="input-field"
            />
          </div>
        </div>
        <div className="divide-y divide-border border-t border-border">
          <ToggleRow
            id="doc-diff-first-page"
            label="Different first page"
            description="Suppress the running header and page number on the cover page."
            checked={formData.doc_different_first_page}
            onChange={(v) => set('doc_different_first_page', v)}
          />
          <ToggleRow
            id="doc-cover-legal"
            label="Show legal footer on cover page"
            description="Display your registered company number, VAT, address, and footer badge along the bottom of page 1."
            checked={formData.doc_cover_show_legal_footer}
            onChange={(v) => set('doc_cover_show_legal_footer', v)}
          />
          <ToggleRow
            id="doc-cover-accent"
            label="Cover accent bar"
            description="Draw a thin brand-coloured strip along the top edge of the cover page (PDF) and divider rule (.docx)."
            checked={formData.doc_show_cover_accent_bar}
            onChange={(v) => set('doc_show_cover_accent_bar', v)}
          />
          <ToggleRow
            id="doc-cover-tagline"
            label="Show product tagline on cover"
            description="Off by default so internal labels like 'RFP Response Assistant' never appear on client-facing exports."
            checked={formData.doc_cover_show_tagline}
            onChange={(v) => set('doc_cover_show_tagline', v)}
          />
          <ToggleRow
            id="doc-show-toc"
            label="Include contents list on cover"
            description="Automatically list every section on page 1 without repeating existing section numbers."
            checked={formData.doc_show_toc}
            onChange={(v) => set('doc_show_toc', v)}
          />
          <ToggleRow
            id="doc-show-page-nums"
            label="Show page numbers"
            description="Render Page X of Y numbering in running footers."
            checked={formData.doc_show_page_numbers}
            onChange={(v) => set('doc_show_page_numbers', v)}
          />
        </div>
      </section>

      {/* Header */}
      <section className="space-y-2 border-t border-border pt-6" aria-labelledby="tpl-header-heading">
        <h3 id="tpl-header-heading" className="text-base font-bold text-ink">
          Running header
        </h3>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 py-2">
          <div>
            <label htmlFor="doc-header-text" className="field-label">Header text</label>
            <input
              id="doc-header-text"
              type="text"
              value={formData.doc_header_text || ''}
              onChange={(e) => set('doc_header_text', e.target.value)}
              placeholder="Defaults to your agency name"
              className="input-field"
            />
          </div>
          <div>
            <label htmlFor="doc-header-img-pos" className="field-label">Header image position</label>
            <select
              id="doc-header-img-pos"
              value={formData.doc_header_image_position || 'left'}
              onChange={(e) => set('doc_header_image_position', e.target.value)}
              className="input-field"
            >
              <option value="left">Left</option>
              <option value="right">Right</option>
              <option value="none">Hidden</option>
            </select>
          </div>
        </div>
        <div className="divide-y divide-border border-t border-border">
          <ToggleRow
            id="doc-header-show-client"
            label="Show client name in header"
            description="Place the client name on the right-hand side of running headers."
            checked={formData.doc_header_show_client}
            onChange={(v) => set('doc_header_show_client', v)}
          />
          <ImageUploader
            id="doc-header-logo-upload"
            label="Header image / logo"
            description="Optional custom image for running headers. Leave blank to reuse your light-mode brand logo."
            value={formData.doc_header_logo || ''}
            onChange={(v) => set('doc_header_logo', v)}
          />
        </div>
      </section>

      {/* Footer & Statutory Company Details */}
      <section className="space-y-2 border-t border-border pt-6" aria-labelledby="tpl-footer-heading">
        <h3 id="tpl-footer-heading" className="text-base font-bold text-ink">
          Footer, images &amp; company details
        </h3>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 py-2">
          <div>
            <label htmlFor="doc-footer-text" className="field-label">Footer text</label>
            <input
              id="doc-footer-text"
              type="text"
              value={formData.doc_footer_text ?? ''}
              onChange={(e) => set('doc_footer_text', e.target.value)}
              placeholder="Confidential — prepared for {{client_name}}"
              className="input-field"
            />
          </div>
          <div>
            <label htmlFor="doc-footer-img-pos" className="field-label">Footer image position</label>
            <select
              id="doc-footer-img-pos"
              value={formData.doc_footer_image_position || 'none'}
              onChange={(e) => set('doc_footer_image_position', e.target.value)}
              className="input-field"
            >
              <option value="none">Hidden</option>
              <option value="left">Left</option>
              <option value="center">Centre</option>
              <option value="right">Right</option>
            </select>
          </div>
        </div>

        <div className="border-t border-border">
          <ImageUploader
            id="doc-footer-img-upload"
            label="Footer badge strip / image"
            description="Ideal for ISO 27001, Cyber Essentials Plus, B Corp, or partner accreditation badges."
            value={formData.doc_footer_image || ''}
            onChange={(v) => {
              set('doc_footer_image', v);
              if (v && (formData.doc_footer_image_position || 'none') === 'none') {
                set('doc_footer_image_position', 'right');
              }
            }}
          />
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 pt-4 border-t border-border">
          <div>
            <label htmlFor="doc-legal-name" className="field-label">Registered company name</label>
            <input
              id="doc-legal-name"
              type="text"
              value={formData.doc_company_legal_name || ''}
              onChange={(e) => set('doc_company_legal_name', e.target.value)}
              placeholder="e.g. Another Marketing Agency Ltd"
              className="input-field"
            />
          </div>
          <div>
            <label htmlFor="doc-jurisdiction" className="field-label">Place of registration (UK requirement)</label>
            <input
              id="doc-jurisdiction"
              type="text"
              value={formData.doc_company_jurisdiction || ''}
              onChange={(e) => set('doc_company_jurisdiction', e.target.value)}
              placeholder="e.g. Registered in England and Wales"
              className="input-field"
            />
          </div>
          <div>
            <label htmlFor="doc-reg-num" className="field-label">Company registration number</label>
            <input
              id="doc-reg-num"
              type="text"
              value={formData.doc_company_reg_number || ''}
              onChange={(e) => set('doc_company_reg_number', e.target.value)}
              placeholder="e.g. Company No. 12345678"
              className="input-field"
            />
          </div>
          <div>
            <label htmlFor="doc-vat-num" className="field-label">VAT number</label>
            <input
              id="doc-vat-num"
              type="text"
              value={formData.doc_vat_number || ''}
              onChange={(e) => set('doc_vat_number', e.target.value)}
              placeholder="e.g. VAT: GB 123 4567 89"
              className="input-field"
            />
          </div>
          <div>
            <label htmlFor="doc-contact-line" className="field-label">Contact / website</label>
            <input
              id="doc-contact-line"
              type="text"
              value={formData.doc_contact_line || ''}
              onChange={(e) => set('doc_contact_line', e.target.value)}
              placeholder="e.g. hello@example.co.uk · example.co.uk"
              className="input-field"
            />
          </div>
          <div className="sm:col-span-2">
            <label htmlFor="doc-reg-addr" className="field-label">Registered office address</label>
            <input
              id="doc-reg-addr"
              type="text"
              value={formData.doc_registered_address || ''}
              onChange={(e) => set('doc_registered_address', e.target.value)}
              placeholder="e.g. 1 Example Street, Exampletown, EX1 1AA, United Kingdom"
              className="input-field"
            />
          </div>
        </div>
      </section>

      <div className="pt-4 border-t border-border flex items-center justify-end">
        <button type="submit" disabled={busy} className="btn-primary text-sm">
          <Save className="w-4 h-4" aria-hidden="true" />
          <span>{busy ? 'Saving…' : 'Save template'}</span>
        </button>
      </div>
    </form>
  );
}
