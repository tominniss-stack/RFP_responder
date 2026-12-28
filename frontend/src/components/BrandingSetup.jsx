import React, { useState, useEffect } from 'react';
import { Upload, X, RotateCcw, Save, Check, Download } from 'lucide-react';
import Logo from './Logo';
import { api } from '../services/api';
import { useToast } from './Toast';
import {
  BRAND_PRESETS,
  DEFAULT_AGENCY_NAME,
  DEFAULT_PRODUCT_TAGLINE,
  DEFAULT_THEME_HEX,
  FONT_PRESETS,
  RADIUS_PRESETS,
  SURFACE_TONES,
  SWATCH_BACKGROUNDS,
  applyBranding,
  contrastAgainstSurface,
  isValidHex,
} from '../utils/branding';

const MAX_LOGO_BYTES = 450 * 1024;
const ACCEPTED_TYPES = ['image/png', 'image/jpeg', 'image/webp', 'image/svg+xml'];

function ContrastReadout({ hex, isDark, autoAdapt = false, surfaceTone = 'stone' }) {
  const ratio = contrastAgainstSurface(hex, isDark, autoAdapt, surfaceTone);
  if (ratio === null) return <span className="text-xs text-ink-muted">Using default</span>;
  const passAA = ratio >= 4.5;
  return (
    <span className={`text-xs font-mono ${passAA ? 'text-success' : 'text-danger'}`}>
      {ratio.toFixed(1)}:1 {passAA ? (isDark && autoAdapt ? 'AA (auto)' : 'AA pass') : 'Low contrast'}
    </span>
  );
}

function ColorRow({ id, label, description, value, fallbackHex, onChange, isDark, autoAdapt = false, surfaceTone = 'stone' }) {
  const pickerVal = isValidHex(value) ? value : fallbackHex;
  return (
    <div className="py-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
      <div className="min-w-0">
        <label htmlFor={id} className="block text-sm font-semibold text-ink">
          {label}
        </label>
        <p className="help-text mt-0.5">{description}</p>
      </div>
      <div className="flex items-center gap-3 flex-shrink-0">
        <ContrastReadout hex={value || fallbackHex} isDark={isDark} autoAdapt={autoAdapt} surfaceTone={surfaceTone} />
        <input
          type="color"
          aria-label={`${label} colour swatch`}
          value={pickerVal}
          onChange={(e) => onChange(e.target.value.toUpperCase())}
          className="h-9 w-11 rounded border border-border-strong bg-surface p-0.5 cursor-pointer"
        />
        <input
          id={id}
          type="text"
          value={value}
          onChange={(e) => onChange(e.target.value.toUpperCase())}
          placeholder={fallbackHex}
          maxLength={7}
          spellCheck={false}
          className="input-field font-mono text-xs w-28"
        />
        {value && (
          <button
            type="button"
            onClick={() => onChange('')}
            className="text-xs text-ink-muted hover:text-ink underline underline-offset-2"
          >
            Reset
          </button>
        )}
      </div>
    </div>
  );
}

function LogoUploadRow({ id, label, description, value, onChange, onError, isDarkPreview }) {
  function handleFile(e) {
    const file = e.target.files?.[0];
    if (!file) return;
    if (!ACCEPTED_TYPES.includes(file.type)) {
      onError('Upload a PNG, JPEG, WebP, or SVG image.');
      return;
    }
    if (file.size > MAX_LOGO_BYTES) {
      onError('Logo file must be under 450 KB.');
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      onError(null);
      onChange(String(reader.result || ''));
    };
    reader.readAsDataURL(file);
    e.target.value = '';
  }

  return (
    <div className="py-4 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
      <div className="min-w-0">
        <label htmlFor={id} className="block text-sm font-semibold text-ink">
          {label}
        </label>
        <p className="help-text mt-0.5">{description}</p>
        {value && (value.startsWith('data:image/svg+xml') || value.startsWith('data:image/webp')) && (
          <p className="text-xs text-ink font-medium border-l-2 border-warning pl-2 mt-1">
            SVG/WebP logos display in the web app, while PDF and Word exports require PNG or JPEG.
          </p>
        )}
      </div>
      <div className="flex items-center gap-3 flex-shrink-0">
        <div
          className="w-11 h-11 rounded border border-border flex items-center justify-center p-1.5"
          style={{ backgroundColor: isDarkPreview ? SWATCH_BACKGROUNDS.dark : SWATCH_BACKGROUNDS.light }}
        >
          <Logo className="w-8 h-8" src={value} title={label} />
        </div>
        <label
          htmlFor={id}
          className="btn-secondary text-xs cursor-pointer"
        >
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

export default function BrandingSetup({
  formData,
  setFormData,
  isDark,
  saving,
  onSave,
  onGoToTab,
  kbCount = 0,
  priceCount = 0,
  hasAnyKey = false,
  onSeedSampleData,
  onRemoveSampleData,
  seeding = false,
  onBundleApplied,
}) {
  const toast = useToast();
  const [logoError, setLogoError] = useState(null);
  const [pendingBundle, setPendingBundle] = useState(null);
  const [bundlePreview, setBundlePreview] = useState(null);
  const [bundleBusy, setBundleBusy] = useState(false);

  // Live-preview colour, surface tone, font, and radius overrides immediately while editing.
  useEffect(() => {
    applyBranding(formData, isDark);
  }, [
    formData.agency_name,
    formData.product_tagline,
    formData.surface_tone,
    formData.font_preset,
    formData.radius_preset,
    formData.accent_color,
    formData.accent_dark_color,
    formData.danger_color,
    formData.warning_color,
    formData.success_color,
    isDark,
  ]);

  function set(field, val) {
    setFormData((prev) => ({ ...prev, [field]: val }));
  }

  function applyPreset(preset) {
    setLogoError(null);
    setFormData((prev) => ({
      ...prev,
      agency_name: preset.agency_name,
      product_tagline: preset.product_tagline,
      surface_tone: preset.surface_tone || 'stone',
      font_preset: preset.font_preset || 'sans',
      radius_preset: preset.radius_preset || 'balanced',
      accent_color: preset.accent_color,
      accent_dark_color: preset.accent_dark_color,
      danger_color: preset.danger_color,
      warning_color: preset.warning_color,
      success_color: preset.success_color,
      logo_light: preset.logo_light,
      logo_dark: preset.logo_dark,
    }));
  }

  async function handleExportBundle() {
    setBundleBusy(true);
    try {
      const bundle = await api.exportConfigBundle({ include_pricing: true, include_boilerplate: true });
      const slug = (formData.agency_name || 'workspace').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
      const blob = new Blob([JSON.stringify(bundle, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `${slug || 'workspace'}-config-bundle.json`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      toast.success('Config bundle exported (secrets and client RFPs excluded).');
    } catch (err) {
      toast.error(err.message || 'Could not export config bundle.');
    } finally {
      setBundleBusy(false);
    }
  }

  async function handleBundleFile(e) {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    setBundleBusy(true);
    try {
      const text = await file.text();
      const parsed = JSON.parse(text);
      const diff = await api.importConfigBundle(parsed, true);
      setPendingBundle(parsed);
      setBundlePreview(diff);
    } catch (err) {
      toast.error(err.message || 'Invalid config bundle JSON.');
      setPendingBundle(null);
      setBundlePreview(null);
    } finally {
      setBundleBusy(false);
    }
  }

  async function handleApplyBundle() {
    if (!pendingBundle) return;
    setBundleBusy(true);
    try {
      const res = await api.importConfigBundle(pendingBundle, false);
      setPendingBundle(null);
      setBundlePreview(null);
      toast.success(`Bundle applied (${res.counts?.settings_fields || 0} settings updated).`);
      onBundleApplied?.();
    } catch (err) {
      toast.error(err.message || 'Could not apply config bundle.');
    } finally {
      setBundleBusy(false);
    }
  }

  const brandComplete = Boolean(formData.agency_name && formData.agency_name !== DEFAULT_AGENCY_NAME);
  const aiComplete = hasAnyKey || formData.classification_provider === 'local' || formData.generation_provider === 'local';
  const dataComplete = kbCount > 0 && priceCount > 0;
  const exportReady = !formData.mock_google_export;

  const previewLogo = isDark
    ? formData.logo_dark || formData.logo_light
    : formData.logo_light || formData.logo_dark;

  return (
    <form onSubmit={onSave} className="max-w-4xl space-y-10">
      {/* Unified Onboarding Checklist — flat hairline rows, no nested boxes */}
      <section aria-labelledby="onboarding-heading">
        <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-3 pb-3 border-b border-border">
          <div>
            <h2 id="onboarding-heading" className="text-lg font-bold text-ink">
              Workspace onboarding
            </h2>
            <p className="help-text mt-0.5">
              Go from fresh install to a branded, working RFP desk. Use trial sample data to explore before importing your own.
            </p>
          </div>
          <label className="inline-flex items-center gap-2 text-xs font-medium text-ink cursor-pointer flex-shrink-0">
            <input
              type="checkbox"
              checked={Boolean(formData.trial_mode)}
              onChange={(e) => set('trial_mode', e.target.checked)}
              className="rounded border-border-strong text-accent focus:ring-accent"
            />
            <span>Show trial mode notice</span>
          </label>
        </div>

        <ol className="divide-y divide-border list-none p-0 m-0">
          {[
            {
              done: brandComplete || Boolean(formData.setup_completed),
              title: 'Company identity & visual theme',
              detail: 'Set your company name, upload light/dark logos, and verify WCAG contrast for your accent and error colours below.',
              actionLabel: null,
            },
            {
              done: aiComplete,
              title: 'LLM provider & model selection',
              detail: 'Connect Gemini, Claude, Groq, or a local Ollama / LM Studio server and pick models dynamically.',
              actionLabel: 'Configure AI',
              onAction: () => onGoToTab?.('ai'),
            },
            {
              done: dataComplete,
              title: 'Knowledge base & rate card',
              detail: dataComplete
                ? `${kbCount} knowledge base documents and ${priceCount} pricing line items loaded.`
                : 'Load sample demo records to test immediately, or add your own past proposals and rates.',
              actionLabel: dataComplete ? 'Manage pricing' : 'Load sample data',
              onAction: dataComplete ? () => onGoToTab?.('pricing') : onSeedSampleData,
              busy: seeding,
              extraLabel: kbCount + priceCount > 0 ? 'Remove sample data' : null,
              onExtra: onRemoveSampleData,
            },
            {
              done: exportReady,
              title: 'Google Docs export (optional)',
              detail: exportReady
                ? 'Live Google Docs export enabled.'
                : 'Dry-run mode active so proposals can be tested without OAuth credentials.',
              actionLabel: 'Export settings',
              onAction: () => onGoToTab?.('ai'),
            },
          ].map((step, i) => (
            <li key={i} className="py-3.5 flex flex-col sm:flex-row sm:items-center justify-between gap-2">
              <div className="flex items-start gap-3 min-w-0">
                <span
                  className={`mt-0.5 w-5 h-5 rounded-sm border flex items-center justify-center flex-shrink-0 text-xs font-mono ${
                    step.done
                      ? 'bg-accent border-accent text-accent-ink'
                      : 'border-border-strong text-ink-muted'
                  }`}
                  aria-hidden="true"
                >
                  {step.done ? <Check className="w-3.5 h-3.5" /> : i + 1}
                </span>
                <div className="min-w-0">
                  <p className="text-sm font-semibold text-ink">{step.title}</p>
                  <p className="help-text mt-0.5">{step.detail}</p>
                </div>
              </div>
              {step.actionLabel && (
                <div className="flex flex-wrap gap-x-4 gap-y-2 self-start sm:self-center flex-shrink-0">
                  {step.extraLabel && (
                    <button
                      type="button"
                      onClick={step.onExtra}
                      disabled={step.busy}
                      className="text-xs font-semibold text-ink-muted underline underline-offset-2 hover:text-ink disabled:opacity-50"
                    >
                      {step.extraLabel}
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={step.onAction}
                    disabled={step.busy}
                    className="text-xs font-semibold text-accent underline underline-offset-2 hover:text-accent-hover disabled:opacity-50"
                  >
                    {step.busy ? 'Working…' : step.actionLabel}
                  </button>
                </div>
              )}
            </li>
          ))}
        </ol>
      </section>

      {/* Company Identity & Logo */}
      <section aria-labelledby="identity-heading">
        <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-3 pb-3 border-b border-border">
          <div>
            <h2 id="identity-heading" className="text-lg font-bold text-ink">
              Company identity &amp; logo
            </h2>
            <p className="help-text mt-0.5">Shown in the navigation bar, browser tab title, and footer.</p>
          </div>
          <div className="flex flex-wrap items-center gap-3 text-xs">
            <span className="text-ink-muted">Presets:</span>
            {BRAND_PRESETS.map((preset) => (
              <button
                key={preset.id}
                type="button"
                onClick={() => applyPreset(preset)}
                className="font-medium text-ink-muted hover:text-accent underline underline-offset-2"
              >
                {preset.label.split(' (')[0]}
              </button>
            ))}
          </div>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-5 py-5 border-b border-border">
          <div>
            <label htmlFor="brand-agency-name" className="block text-sm font-semibold text-ink mb-1">
              Company name
            </label>
            <input
              id="brand-agency-name"
              type="text"
              value={formData.agency_name || ''}
              onChange={(e) => set('agency_name', e.target.value)}
              placeholder={DEFAULT_AGENCY_NAME}
              maxLength={120}
              className="input-field"
            />
          </div>
          <div>
            <label htmlFor="brand-tagline" className="block text-sm font-semibold text-ink mb-1">
              Workspace subtitle
            </label>
            <input
              id="brand-tagline"
              type="text"
              value={formData.product_tagline || ''}
              onChange={(e) => set('product_tagline', e.target.value)}
              placeholder={DEFAULT_PRODUCT_TAGLINE}
              maxLength={120}
              className="input-field"
            />
          </div>
        </div>

        {logoError && (
          <p role="alert" className="mt-3 text-xs font-semibold text-danger">
            {logoError}
          </p>
        )}

        <div className="divide-y divide-border">
          <LogoUploadRow
            id="brand-logo-light"
            label="Logo (light mode)"
            description="PNG, JPEG, WebP, or SVG under 450 KB. Displayed on light headers."
            value={formData.logo_light || ''}
            onChange={(v) => set('logo_light', v)}
            onError={setLogoError}
            isDarkPreview={false}
          />
          <LogoUploadRow
            id="brand-logo-dark"
            label="Logo (dark mode)"
            description="Optional dark-theme variant. Falls back to the light logo if omitted."
            value={formData.logo_dark || ''}
            onChange={(v) => set('logo_dark', v)}
            onError={setLogoError}
            isDarkPreview={true}
          />
        </div>
      </section>

      {/* Semantic Colour Palette */}
      <section aria-labelledby="palette-heading">
        <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-2 pb-3 border-b border-border">
          <div>
            <h2 id="palette-heading" className="text-lg font-bold text-ink">
              Theme colours
            </h2>
            <p className="help-text mt-0.5">
              Changes preview live across the entire interface. Contrast ratios are checked against the active surface colour.
            </p>
          </div>
          <button
            type="button"
            onClick={() => applyPreset(BRAND_PRESETS[0])}
            className="inline-flex items-center gap-1.5 text-xs font-medium text-ink-muted hover:text-ink self-start sm:self-auto"
          >
            <RotateCcw className="w-3.5 h-3.5" aria-hidden="true" />
            <span>Reset defaults</span>
          </button>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 py-5 border-b border-border">
          <div>
            <label htmlFor="brand-surface-tone" className="block text-sm font-semibold text-ink mb-1">
              Surface &amp; canvas tone
            </label>
            <select
              id="brand-surface-tone"
              value={formData.surface_tone || 'stone'}
              onChange={(e) => set('surface_tone', e.target.value)}
              className="input-field"
            >
              {Object.entries(SURFACE_TONES).map(([key, cfg]) => (
                <option key={key} value={key}>{cfg.label}</option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="brand-font-preset" className="block text-sm font-semibold text-ink mb-1">
              Typography
            </label>
            <select
              id="brand-font-preset"
              value={formData.font_preset || 'sans'}
              onChange={(e) => set('font_preset', e.target.value)}
              className="input-field"
            >
              {Object.entries(FONT_PRESETS).map(([key, cfg]) => (
                <option key={key} value={key}>{cfg.label}</option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="brand-radius-preset" className="block text-sm font-semibold text-ink mb-1">
              Corner style
            </label>
            <select
              id="brand-radius-preset"
              value={formData.radius_preset || 'balanced'}
              onChange={(e) => set('radius_preset', e.target.value)}
              className="input-field"
            >
              {Object.entries(RADIUS_PRESETS).map(([key, cfg]) => (
                <option key={key} value={key}>{cfg.label}</option>
              ))}
            </select>
          </div>
        </div>

        <div className="divide-y divide-border">
          <ColorRow
            id="brand-accent"
            label="Primary accent (light)"
            description="Primary buttons, active navigation underline, focus rings, and links."
            value={formData.accent_color || ''}
            fallbackHex={DEFAULT_THEME_HEX.accent}
            onChange={(v) => set('accent_color', v)}
            isDark={false}
            surfaceTone={formData.surface_tone || 'stone'}
          />
          <ColorRow
            id="brand-accent-dark"
            label="Primary accent (dark)"
            description="Optional override for dark mode. Leave blank to auto-lighten the light accent."
            value={formData.accent_dark_color || ''}
            fallbackHex={DEFAULT_THEME_HEX.accentDark}
            onChange={(v) => set('accent_dark_color', v)}
            isDark={true}
            surfaceTone={formData.surface_tone || 'stone'}
          />
          <ColorRow
            id="brand-danger"
            label="Error / danger colour"
            description="Validation errors, lost outcomes, overdue deadlines, and destructive actions."
            value={formData.danger_color || ''}
            fallbackHex={DEFAULT_THEME_HEX.danger}
            onChange={(v) => set('danger_color', v)}
            isDark={isDark}
            autoAdapt={true}
            surfaceTone={formData.surface_tone || 'stone'}
          />
          <ColorRow
            id="brand-warning"
            label="Warning / gap colour"
            description="Open information gaps and unresolved questions requiring review."
            value={formData.warning_color || ''}
            fallbackHex={DEFAULT_THEME_HEX.warning}
            onChange={(v) => set('warning_color', v)}
            isDark={isDark}
            autoAdapt={true}
            surfaceTone={formData.surface_tone || 'stone'}
          />
          <ColorRow
            id="brand-success"
            label="Success colour"
            description="Won proposals, resolved sections, and healthy connection indicators."
            value={formData.success_color || ''}
            fallbackHex={DEFAULT_THEME_HEX.success}
            onChange={(v) => set('success_color', v)}
            isDark={isDark}
            autoAdapt={true}
            surfaceTone={formData.surface_tone || 'stone'}
          />
        </div>
      </section>

      {/* Flat Live Preview Strip */}
      <section aria-labelledby="preview-heading">
        <div className="pb-3 border-b border-border mb-4">
          <h2 id="preview-heading" className="text-lg font-bold text-ink">
            Live preview
          </h2>
          <p className="help-text mt-0.5">Neutral layout sample reflecting your current brand settings.</p>
        </div>

        <div className="bg-surface border border-border rounded-lg p-5 space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-4 pb-4 border-b border-border">
            <div className="flex items-center gap-3 min-w-0">
              <Logo className="w-8 h-8" src={previewLogo} title={formData.agency_name || DEFAULT_AGENCY_NAME} />
              <div className="min-w-0 leading-tight">
                <p className="text-sm font-semibold text-ink truncate">{formData.agency_name || DEFAULT_AGENCY_NAME}</p>
                <p className="text-xs text-ink-muted truncate">{formData.product_tagline || DEFAULT_PRODUCT_TAGLINE}</p>
              </div>
            </div>
            <button type="button" className="btn-primary text-xs">
              New RFP response
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-x-6 gap-y-2 text-xs">
            <span className="inline-flex items-center gap-1.5 font-semibold text-success">
              <span className="w-1.5 h-1.5 rounded-sm bg-success" aria-hidden="true" />
              Won
            </span>
            <span className="inline-flex items-center gap-1.5 font-semibold text-warning">
              <span className="w-1.5 h-1.5 rounded-sm bg-warning" aria-hidden="true" />
              2 open gaps
            </span>
            <span className="inline-flex items-center gap-1.5 font-semibold text-danger">
              <span className="w-1.5 h-1.5 rounded-sm bg-danger" aria-hidden="true" />
              Validation error
            </span>
            <span className="inline-flex items-center gap-1.5 text-ink-muted">
              <span className="w-1.5 h-1.5 rounded-sm bg-ink-muted/60" aria-hidden="true" />
              Draft
            </span>
          </div>

          <div className="border-l-2 border-warning pl-3.5 py-1 text-xs text-ink">
            <span className="font-semibold">Open gap example:</span> Confirm security accreditation certificate number before exporting.
          </div>
          <div className="border-l-2 border-danger pl-3.5 py-1 text-xs text-danger font-medium">
            Error example: Could not reach the selected LLM endpoint. Verify credentials and try again.
          </div>
        </div>
      </section>

      {/* Portable Config Bundle Import/Export */}
      <section aria-labelledby="bundle-heading">
        <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-3 pb-3 border-b border-border">
          <div>
            <h2 id="bundle-heading" className="text-lg font-bold text-ink">
              Portable config bundle
            </h2>
            <p className="help-text mt-0.5">
              Export or import branding, prompts, RAG weights, services, rates, and boilerplate as JSON. API keys and client RFPs are strictly excluded.
            </p>
          </div>
          <div className="flex items-center gap-2 flex-shrink-0">
            <button type="button" onClick={handleExportBundle} disabled={bundleBusy} className="btn-secondary text-xs">
              <Download className="w-3.5 h-3.5" aria-hidden="true" />
              <span>Export JSON</span>
            </button>
            <label htmlFor="bundle-upload" className="btn-secondary text-xs cursor-pointer">
              <Upload className="w-3.5 h-3.5" aria-hidden="true" />
              <span>Import JSON</span>
              <input id="bundle-upload" type="file" accept=".json,application/json" onChange={handleBundleFile} className="sr-only" />
            </label>
          </div>
        </div>

        {bundlePreview && (
          <div className="mt-4 border-l-2 border-accent pl-4 py-2 space-y-3">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
              <p className="text-sm font-semibold text-ink">
                Preview: {bundlePreview.changes?.length || 0} change{(bundlePreview.changes?.length || 0) === 1 ? '' : 's'} detected
              </p>
              <div className="flex items-center gap-3">
                <button
                  type="button"
                  onClick={() => {
                    setPendingBundle(null);
                    setBundlePreview(null);
                  }}
                  className="text-xs text-ink-muted hover:text-ink"
                >
                  Cancel
                </button>
                <button type="button" onClick={handleApplyBundle} disabled={bundleBusy || (bundlePreview.changes?.length || 0) === 0} className="btn-primary text-xs">
                  Apply bundle
                </button>
              </div>
            </div>
            {(bundlePreview.changes || []).length > 0 ? (
              <ul className="divide-y divide-border text-xs list-none p-0 m-0">
                {bundlePreview.changes.map((c, idx) => (
                  <li key={idx} className="py-1.5 flex flex-wrap items-baseline gap-2">
                    <span className="font-mono text-ink-muted">{c.section}.{c.field}</span>
                    <span className="text-ink-muted">{String(c.from)}</span>
                    <span className="text-ink-muted">→</span>
                    <span className="font-semibold text-ink">{String(c.to)}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="help-text">This workspace already matches the uploaded bundle.</p>
            )}
          </div>
        )}
      </section>

      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pt-2 border-t border-border">
        <label className="inline-flex items-center gap-2 text-xs text-ink-muted cursor-pointer">
          <input
            type="checkbox"
            checked={Boolean(formData.setup_completed)}
            onChange={(e) => set('setup_completed', e.target.checked)}
            className="rounded border-border-strong text-accent focus:ring-accent"
          />
          <span>Mark initial setup complete</span>
        </label>
        <button type="submit" disabled={saving} className="btn-primary px-6 self-start sm:self-auto">
          <Save className="w-4 h-4" aria-hidden="true" />
          <span>{saving ? 'Saving…' : 'Save branding & setup'}</span>
        </button>
      </div>
    </form>
  );
}
