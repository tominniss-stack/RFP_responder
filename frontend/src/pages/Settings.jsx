import React, { useState, useEffect, useCallback } from 'react';
import { Key, Cpu, MessageSquare, FileCheck, Save, RotateCcw, Eye, EyeOff, ArrowUpRight, Tag, Banknote, Sliders, Trash2, RefreshCw, LayoutTemplate, Shield, FileText, UserRound } from 'lucide-react';
import { api } from '../services/api';
import ServicesAdmin from './ServicesAdmin';
import PricingAdmin from './PricingAdmin';
import BrandingSetup from '../components/BrandingSetup';
import BrandVoiceSettings from '../components/BrandVoiceSettings';
import DocumentTemplateSettings from '../components/DocumentTemplateSettings';
import SecuritySettings from '../components/SecuritySettings';
import AccountSettings from '../components/AccountSettings';
import { DEFAULT_AGENCY_NAME, DEFAULT_PRODUCT_TAGLINE, applyBranding } from '../utils/branding';
import { onTabListKeyDown } from '../utils/ui';
import { useUnsavedChanges } from '../utils/unsaved';
import { useToast } from '../components/Toast';
import { useConfirm } from '../components/ConfirmDialog';

export const DEFAULT_CLASSIFICATION_MODEL = 'gemini-2.5-flash';
export const DEFAULT_GENERATION_MODEL = 'claude-sonnet-4-5';
const DEFAULT_LOCAL_BASE_URL = 'http://127.0.0.1:11434/v1';

const LLM_PROVIDERS = [
  { value: 'gemini', label: 'Google Gemini' },
  { value: 'claude', label: 'Anthropic Claude' },
  { value: 'groq', label: 'Groq (cloud)' },
  { value: 'local', label: 'Local / OpenAI-compatible (Ollama, LM Studio, vLLM)' },
  { value: 'mock', label: 'Mock deterministic (offline)' },
];

function inferProviderFromModel(model) {
  const lowered = String(model || '').trim().toLowerCase();
  if (!lowered) return 'gemini';
  if (lowered.startsWith('mock')) return 'mock';
  if (lowered.includes('claude')) return 'claude';
  if (lowered.includes('gemini') || lowered.includes('google')) return 'gemini';
  if (lowered.includes('groq') || lowered.includes('llama') || lowered.includes('mixtral')) return 'groq';
  return 'local';
}

export const DEFAULT_SYSTEM_PROMPT = `You are an internal drafting assistant for Another Marketing Agency, helping staff prepare first-draft responses to Requests for Proposal (RFPs).

Your task is to generate a first draft for ONE section of an RFP response at a time.
You will be given:
- The original RFP question/requirement text for this section
- Retrieved reference material (past proposals, case studies, testimonials, pitch deck content) relevant to this section
- Structured pricing data, where relevant
- Boilerplate company information, where relevant
- Notes from the account manager (transcript excerpts, bullet points, or specific guidance for this project)

Rules:
1. Only use information present in the material provided. Never invent client names, figures, dates, credentials, past project details, or capabilities that are not explicitly present in your reference material.
2. Pricing figures must be reproduced exactly as given in the structured pricing data. Never estimate, round, or paraphrase a number.
3. If the provided material is insufficient to properly answer the section, write a brief, professional acknowledgement of the requirement (e.g. "We understand the need for..."), then insert the exact marker:
   [MORE INFO REQUIRED: brief description of what's missing]
   Do not attempt to plausibly guess the missing detail.
4. Match the structure, terminology, and level of detail implied by the original RFP question.
5. Write in the voice and style set out in the accompanying tone-of-voice instructions.
6. Output only the drafted section content, plus any [MORE INFO REQUIRED] markers. Do not include commentary about your own process.`;

export const DEFAULT_TONE_OF_VOICE = `Write in Another Marketing Agency's house tone:
- Confident but not arrogant; direct and clear over clever or jargon-heavy
- Human and conversational, avoiding generic "corporate AI" phrasing (e.g. avoid "we are excited to leverage synergies")
- Short, punchy sentences over long compound ones where possible
- Show, don't just claim — back statements with specific evidence from case studies/testimonials rather than vague assertions of quality`;

const MASK_MARKER = '••••';

function SecretField({ id, label, value, onChange, placeholder, help, optional, managedByEnv = false }) {
  const [show, setShow] = useState(false);
  const isMasked = typeof value === 'string' && value.includes(MASK_MARKER);
  return (
    <div>
      <div className="flex items-center justify-between mb-1">
        <label htmlFor={id} className="text-sm font-semibold text-ink">
          {label}
        </label>
        <div className="flex items-center gap-2">
          {managedByEnv && <span className="text-xs font-mono text-accent">Managed via env</span>}
          {optional && !managedByEnv && <span className="help-text font-mono">Optional</span>}
        </div>
      </div>
      <div className="relative">
        <input
          id={id}
          type={show && !isMasked ? 'text' : 'password'}
          value={value}
          disabled={managedByEnv}
          onChange={(e) => onChange(e.target.value)}
          onFocus={(e) => {
            if (isMasked) e.target.select();
          }}
          placeholder={placeholder}
          autoComplete="off"
          spellCheck={false}
          className="input-field pr-20 font-mono"
          aria-describedby={`${id}-help`}
        />
        {!managedByEnv && (
          <div className="absolute right-1.5 top-1/2 -translate-y-1/2 flex items-center gap-0.5">
            {!isMasked && (
              <button type="button" onClick={() => setShow((s) => !s)} className="btn-icon p-1.5" aria-label={show ? `Hide ${label}` : `Show ${label}`} aria-pressed={show}>
                {show ? <EyeOff className="w-4 h-4" aria-hidden="true" /> : <Eye className="w-4 h-4" aria-hidden="true" />}
              </button>
            )}
            {value && (
              <button type="button" onClick={() => onChange('')} className="btn-icon p-1.5 hover:text-danger" aria-label={`Clear ${label}`}>
                <Trash2 className="w-4 h-4" aria-hidden="true" />
              </button>
            )}
          </div>
        )}
      </div>
      <p id={`${id}-help`} className="help-text mt-1">
        {managedByEnv
          ? 'Supplied by your server environment (.env) and read-only in the UI.'
          : isMasked
            ? 'A key is stored. Type a new value to replace it, or clear it to remove.'
            : help}
      </p>
    </div>
  );
}

// The server refuses a save from a brand lead that contains any of these, even unchanged.
const ADMIN_ONLY_FIELDS = [
  'classification_provider', 'classification_model', 'generation_provider', 'generation_model',
  'claude_api_key', 'gemini_api_key', 'groq_api_key', 'local_base_url', 'local_api_key',
  'mock_google_export', 'google_credentials_path', 'system_prompt', 'hubspot_api_key', 'hubspot_portal_id',
];

export default function Settings({ onSettingsUpdated, initialTab = 'ai', isDark = false, authStatus = null }) {
  const toast = useToast();
  const confirm = useConfirm();
  const [activeTab, setActiveTab] = useState(initialTab || 'ai');
  const [formData, setFormData] = useState({
    classification_provider: 'gemini',
    classification_model: DEFAULT_CLASSIFICATION_MODEL,
    generation_provider: 'claude',
    generation_model: DEFAULT_GENERATION_MODEL,
    claude_api_key: '',
    gemini_api_key: '',
    groq_api_key: '',
    local_base_url: DEFAULT_LOCAL_BASE_URL,
    local_api_key: '',
    mock_google_export: true,
    google_credentials_path: 'credentials.json',
    system_prompt: DEFAULT_SYSTEM_PROMPT,
    tone_of_voice_prompt: DEFAULT_TONE_OF_VOICE,
    weight_won: 1.25,
    weight_lost: 0.9,
    hubspot_api_key: '',
    hubspot_portal_id: '',
    agency_name: DEFAULT_AGENCY_NAME,
    product_tagline: DEFAULT_PRODUCT_TAGLINE,
    surface_tone: 'stone',
    font_preset: 'sans',
    radius_preset: 'balanced',
    logo_light: '',
    logo_dark: '',
    accent_color: '',
    accent_dark_color: '',
    danger_color: '',
    warning_color: '',
    success_color: '',
    setup_completed: false,
    trial_mode: true,
    doc_page_size: 'a4',
    doc_different_first_page: true,
    doc_cover_show_legal_footer: true,
    doc_show_cover_accent_bar: true,
    doc_cover_show_tagline: false,
    doc_cover_subtitle: 'Proposal Response',
    doc_show_toc: true,
    doc_show_page_numbers: true,
    doc_header_text: '',
    doc_header_show_client: true,
    doc_header_logo: '',
    doc_header_image_position: 'left',
    doc_footer_text: 'Confidential — prepared for {{client_name}}',
    doc_footer_image: '',
    doc_footer_image_position: 'none',
    doc_company_legal_name: '',
    doc_company_jurisdiction: '',
    doc_company_reg_number: '',
    doc_vat_number: '',
    doc_registered_address: '',
    doc_contact_line: '',
    tov_learn_from_won: true,
    tov_banned_phrases: '',
    tov_uk_english: true,
  });
  const [kbCount, setKbCount] = useState(0);
  const [priceCount, setPriceCount] = useState(0);
  const [seeding, setSeeding] = useState(false);
  const [managedByEnv, setManagedByEnv] = useState([]);

  const userRole = authStatus?.user?.role || 'admin';
  const isAdmin = userRole === 'admin';
  const isBrandLead = userRole === 'brand_lead';
  const canEditCatalog = isAdmin || isBrandLead;
  const [providerModels, setProviderModels] = useState({});
  const [loadingModels, setLoadingModels] = useState({});
  const [modelErrors, setModelErrors] = useState({});
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [dirty, setDirty] = useState(false);
  useUnsavedChanges(dirty);
  const [error, setError] = useState(null);

  const fetchModelsForProvider = useCallback(async (provider, overrides = {}) => {
    if (!provider || !isAdmin) return; // the server only lists models for admins
    if (provider === 'mock') {
      setProviderModels((prev) => ({
        ...prev,
        mock: [{ id: 'mock-deterministic', label: 'Mock deterministic (offline)' }],
      }));
      setModelErrors((prev) => ({ ...prev, mock: null }));
      return;
    }
    setLoadingModels((prev) => ({ ...prev, [provider]: true }));
    setModelErrors((prev) => ({ ...prev, [provider]: null }));
    try {
      const res = await api.listProviderModels({
        provider,
        api_key: overrides.api_key,
        base_url: overrides.base_url,
      });
      setProviderModels((prev) => ({ ...prev, [provider]: res.models || [] }));
      setModelErrors((prev) => ({ ...prev, [provider]: res.error || null }));
    } catch (err) {
      setModelErrors((prev) => ({ ...prev, [provider]: err.message || 'Unable to load models.' }));
    } finally {
      setLoadingModels((prev) => ({ ...prev, [provider]: false }));
    }
  }, [isAdmin]);

  useEffect(() => {
    if (initialTab) setActiveTab(initialTab);
  }, [initialTab]);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const data = await api.getSettings();
        if (data && !cancelled) {
          const classModel = data.classification_model || DEFAULT_CLASSIFICATION_MODEL;
          const genModel = data.generation_model || DEFAULT_GENERATION_MODEL;
          const classProv =
            data.classification_provider && data.classification_provider !== 'auto'
              ? data.classification_provider
              : inferProviderFromModel(classModel);
          const genProv =
            data.generation_provider && data.generation_provider !== 'auto'
              ? data.generation_provider
              : inferProviderFromModel(genModel);
          const localUrl = data.local_base_url || DEFAULT_LOCAL_BASE_URL;

          setFormData({
            classification_provider: classProv,
            classification_model: classModel,
            generation_provider: genProv,
            generation_model: genModel,
            claude_api_key: data.claude_api_key || '',
            gemini_api_key: data.gemini_api_key || '',
            groq_api_key: data.groq_api_key || '',
            local_base_url: localUrl,
            local_api_key: data.local_api_key || '',
            mock_google_export: data.mock_google_export !== undefined ? Boolean(data.mock_google_export) : true,
            google_credentials_path: data.google_credentials_path || 'credentials.json',
            system_prompt: data.system_prompt || DEFAULT_SYSTEM_PROMPT,
            tone_of_voice_prompt: data.tone_of_voice_prompt || DEFAULT_TONE_OF_VOICE,
            weight_won: data.weight_won != null ? Number(data.weight_won) : 1.25,
            weight_lost: data.weight_lost != null ? Number(data.weight_lost) : 0.9,
            hubspot_api_key: data.hubspot_api_key || '',
            hubspot_portal_id: data.hubspot_portal_id || '',
            agency_name: data.agency_name || DEFAULT_AGENCY_NAME,
            product_tagline: data.product_tagline || DEFAULT_PRODUCT_TAGLINE,
            surface_tone: data.surface_tone || 'stone',
            font_preset: data.font_preset || 'sans',
            radius_preset: data.radius_preset || 'balanced',
            logo_light: data.logo_light || '',
            logo_dark: data.logo_dark || '',
            accent_color: data.accent_color || '',
            accent_dark_color: data.accent_dark_color || '',
            danger_color: data.danger_color || '',
            warning_color: data.warning_color || '',
            success_color: data.success_color || '',
            setup_completed: Boolean(data.setup_completed),
            trial_mode: data.trial_mode !== undefined ? Boolean(data.trial_mode) : true,
            doc_page_size: data.doc_page_size || 'a4',
            doc_different_first_page: data.doc_different_first_page !== undefined ? Boolean(data.doc_different_first_page) : true,
            doc_cover_show_legal_footer: data.doc_cover_show_legal_footer !== undefined ? Boolean(data.doc_cover_show_legal_footer) : true,
            doc_show_cover_accent_bar: data.doc_show_cover_accent_bar !== undefined ? Boolean(data.doc_show_cover_accent_bar) : true,
            doc_cover_show_tagline: data.doc_cover_show_tagline !== undefined ? Boolean(data.doc_cover_show_tagline) : false,
            doc_cover_subtitle: data.doc_cover_subtitle || 'Proposal Response',
            doc_show_toc: data.doc_show_toc !== undefined ? Boolean(data.doc_show_toc) : true,
            doc_show_page_numbers: data.doc_show_page_numbers !== undefined ? Boolean(data.doc_show_page_numbers) : true,
            doc_header_text: data.doc_header_text || '',
            doc_header_show_client: data.doc_header_show_client !== undefined ? Boolean(data.doc_header_show_client) : true,
            doc_header_logo: data.doc_header_logo || '',
            doc_header_image_position: data.doc_header_image_position || 'left',
            doc_footer_text: data.doc_footer_text !== undefined && data.doc_footer_text !== null ? data.doc_footer_text : 'Confidential — prepared for {{client_name}}',
            doc_footer_image: data.doc_footer_image || '',
            doc_footer_image_position: data.doc_footer_image_position || 'none',
            doc_company_legal_name: data.doc_company_legal_name || '',
            doc_company_jurisdiction: data.doc_company_jurisdiction || '',
            doc_company_reg_number: data.doc_company_reg_number || '',
            doc_vat_number: data.doc_vat_number || '',
            doc_registered_address: data.doc_registered_address || '',
            doc_contact_line: data.doc_contact_line || '',
            tov_learn_from_won: data.tov_learn_from_won !== undefined ? Boolean(data.tov_learn_from_won) : true,
            tov_banned_phrases: data.tov_banned_phrases || '',
            tov_uk_english: data.tov_uk_english !== undefined ? Boolean(data.tov_uk_english) : true,
          });
          setManagedByEnv(Array.isArray(data.managed_by_env) ? data.managed_by_env : []);

          const uniqueProviders = [...new Set([classProv, genProv])];
          uniqueProviders.forEach((p) => {
            fetchModelsForProvider(p, { base_url: p === 'local' ? localUrl : undefined });
          });

          Promise.all([
            api.getKBDocuments().catch(() => []),
            api.getPriceItems().catch(() => []),
          ]).then(([kbs, prices]) => {
            if (!cancelled) {
              setKbCount(Array.isArray(kbs) ? kbs.length : 0);
              setPriceCount(Array.isArray(prices) ? prices.length : 0);
            }
          });
        }
      } catch (err) {
        if (!cancelled) setError(err.message || 'Unable to load settings.');
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [fetchModelsForProvider]);

  /** Change a field from the page itself, so leaving before saving asks first. */
  function editForm(change) {
    setDirty(true);
    setFormData(change);
  }

  function set(field, value) {
    editForm((prev) => ({ ...prev, [field]: value }));
  }

  function handleProviderChange(tier, nextProvider) {
    const provField = tier === 'classification' ? 'classification_provider' : 'generation_provider';
    const modelField = tier === 'classification' ? 'classification_model' : 'generation_model';
    editForm((prev) => ({
      ...prev,
      [provField]: nextProvider,
      [modelField]: nextProvider === 'mock' ? 'mock-deterministic' : prev[modelField],
    }));
    const keyOverride = {
      gemini: formData.gemini_api_key,
      claude: formData.claude_api_key,
      groq: formData.groq_api_key,
      local: formData.local_api_key,
    }[nextProvider];
    fetchModelsForProvider(nextProvider, {
      api_key: keyOverride,
      base_url: nextProvider === 'local' ? formData.local_base_url : undefined,
    });
  }

  async function handleSubmit(e) {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const payload = {
        ...formData,
        mock_google_export: Boolean(formData.mock_google_export),
        weight_won: parseFloat(formData.weight_won) || 1.25,
        weight_lost: parseFloat(formData.weight_lost) || 0.9,
      };
      if (!isAdmin) ADMIN_ONLY_FIELDS.forEach((field) => delete payload[field]);
      const updated = await api.updateSettings(payload);
      if (updated) {
        setFormData((prev) => ({
          ...prev,
          claude_api_key: updated.claude_api_key || '',
          gemini_api_key: updated.gemini_api_key || '',
          groq_api_key: updated.groq_api_key || '',
          local_api_key: updated.local_api_key || '',
          hubspot_api_key: updated.hubspot_api_key || '',
          agency_name: updated.agency_name || DEFAULT_AGENCY_NAME,
          product_tagline: updated.product_tagline || DEFAULT_PRODUCT_TAGLINE,
          surface_tone: updated.surface_tone || 'stone',
          font_preset: updated.font_preset || 'sans',
          radius_preset: updated.radius_preset || 'balanced',
          logo_light: updated.logo_light || '',
          logo_dark: updated.logo_dark || '',
          accent_color: updated.accent_color || '',
          accent_dark_color: updated.accent_dark_color || '',
          danger_color: updated.danger_color || '',
          warning_color: updated.warning_color || '',
          success_color: updated.success_color || '',
          setup_completed: Boolean(updated.setup_completed),
          trial_mode: updated.trial_mode !== undefined ? Boolean(updated.trial_mode) : true,
          doc_page_size: updated.doc_page_size || 'a4',
          doc_different_first_page: updated.doc_different_first_page !== undefined ? Boolean(updated.doc_different_first_page) : true,
          doc_cover_show_legal_footer: updated.doc_cover_show_legal_footer !== undefined ? Boolean(updated.doc_cover_show_legal_footer) : true,
          doc_show_cover_accent_bar: updated.doc_show_cover_accent_bar !== undefined ? Boolean(updated.doc_show_cover_accent_bar) : true,
          doc_cover_show_tagline: updated.doc_cover_show_tagline !== undefined ? Boolean(updated.doc_cover_show_tagline) : false,
          doc_cover_subtitle: updated.doc_cover_subtitle || 'Proposal Response',
          doc_show_toc: updated.doc_show_toc !== undefined ? Boolean(updated.doc_show_toc) : true,
          doc_show_page_numbers: updated.doc_show_page_numbers !== undefined ? Boolean(updated.doc_show_page_numbers) : true,
          doc_header_text: updated.doc_header_text || '',
          doc_header_show_client: updated.doc_header_show_client !== undefined ? Boolean(updated.doc_header_show_client) : true,
          doc_header_logo: updated.doc_header_logo || '',
          doc_header_image_position: updated.doc_header_image_position || 'left',
          doc_footer_text: updated.doc_footer_text !== undefined && updated.doc_footer_text !== null ? updated.doc_footer_text : 'Confidential — prepared for {{client_name}}',
          doc_footer_image: updated.doc_footer_image || '',
          doc_footer_image_position: updated.doc_footer_image_position || 'none',
          doc_company_legal_name: updated.doc_company_legal_name || '',
          doc_company_jurisdiction: updated.doc_company_jurisdiction || '',
          doc_company_reg_number: updated.doc_company_reg_number || '',
          doc_vat_number: updated.doc_vat_number || '',
          doc_registered_address: updated.doc_registered_address || '',
          doc_contact_line: updated.doc_contact_line || '',
          tov_learn_from_won: updated.tov_learn_from_won !== undefined ? Boolean(updated.tov_learn_from_won) : true,
          tov_banned_phrases: updated.tov_banned_phrases || '',
          tov_uk_english: updated.tov_uk_english !== undefined ? Boolean(updated.tov_uk_english) : true,
        }));
        applyBranding(updated, isDark);
      }
      setDirty(false);
      toast.success('Settings saved. Changes apply immediately.');
      onSettingsUpdated?.(updated || payload);
    } catch (err) {
      setError(err.message || 'Failed to update settings.');
      toast.error(err.message || 'Failed to update settings.');
    } finally {
      setSaving(false);
    }
  }

  async function handleResetPrompts() {
    const ok = await confirm({
      title: 'Reset prompts to defaults?',
      message: 'The master system prompt and tone-of-voice prompt will be replaced with the built-in defaults. You still need to save.',
      confirmLabel: 'Reset prompts',
    });
    if (ok) {
      editForm((prev) => ({ ...prev, system_prompt: DEFAULT_SYSTEM_PROMPT, tone_of_voice_prompt: DEFAULT_TONE_OF_VOICE }));
    }
  }

  async function refreshCounts() {
    const [kbs, prices] = await Promise.all([
      api.getKBDocuments().catch(() => []),
      api.getPriceItems().catch(() => []),
    ]);
    setKbCount(Array.isArray(kbs) ? kbs.length : 0);
    setPriceCount(Array.isArray(prices) ? prices.length : 0);
  }

  async function handleRemoveSampleData() {
    const ok = await confirm({
      title: 'Remove the sample data?',
      message: 'This deletes the sample documents and prices that came with the app. Anything you added or edited is kept.',
      confirmLabel: 'Remove sample data',
      danger: true,
    });
    if (!ok) return;
    setSeeding(true);
    try {
      const { prices, documents } = await api.removeSampleData();
      await refreshCounts();
      setFormData((prev) => ({ ...prev, trial_mode: false }));
      onSettingsUpdated?.({ trial_mode: false });
      toast.success(prices + documents ? `Removed ${documents} sample documents and ${prices} sample prices.` : 'There was no sample data left to remove.');
    } catch (err) {
      toast.error(err.message || 'Could not remove the sample data.');
    } finally {
      setSeeding(false);
    }
  }

  async function handleSeedSampleData() {
    setSeeding(true);
    try {
      await api.seedPriceItems();
      await api.seedKBDocuments();
      await refreshCounts();
      toast.success('Sample documents and prices loaded.');
    } catch (err) {
      toast.error(err.message || 'Could not load sample data.');
    } finally {
      setSeeding(false);
    }
  }

  async function handleBundleApplied() {
    try {
      const data = await api.getSettings();
      const [kbs, prices] = await Promise.all([
        api.getKBDocuments().catch(() => []),
        api.getPriceItems().catch(() => []),
      ]);
      if (data) {
        setFormData((prev) => ({
          ...prev,
          ...data,
          setup_completed: Boolean(data.setup_completed),
          trial_mode: data.trial_mode !== undefined ? Boolean(data.trial_mode) : true,
        }));
        setDirty(false);
        applyBranding(data, isDark);
        onSettingsUpdated?.(data);
      }
      setKbCount(Array.isArray(kbs) ? kbs.length : 0);
      setPriceCount(Array.isArray(prices) ? prices.length : 0);
    } catch (err) {
      toast.error(err.message || 'Reload failed after bundle import.');
    }
  }

  const tabs = isAdmin
    ? [
        { id: 'branding', label: 'Branding', icon: LayoutTemplate },
        { id: 'voice', label: 'Brand voice', icon: MessageSquare },
        { id: 'template', label: 'Template', icon: FileText },
        { id: 'ai', label: 'AI & prompts', icon: Sliders },
        { id: 'services', label: 'Services', icon: Tag },
        { id: 'pricing', label: 'Rate card', icon: Banknote },
        { id: 'security', label: 'Security', icon: Shield },
      ]
    : isBrandLead
      ? [
          { id: 'branding', label: 'Branding', icon: LayoutTemplate },
          { id: 'voice', label: 'Brand voice', icon: MessageSquare },
          { id: 'template', label: 'Template', icon: FileText },
          { id: 'services', label: 'Services', icon: Tag },
          { id: 'pricing', label: 'Rate card', icon: Banknote },
        ]
      : [
          { id: 'services', label: 'Services', icon: Tag },
          { id: 'pricing', label: 'Rate card', icon: Banknote },
        ];
  const hasPassword = authStatus?.auth_mode === 'local' && Boolean(authStatus?.user);
  if (hasPassword) tabs.push({ id: 'account', label: 'Account', icon: UserRound });

  useEffect(() => {
    const allowedIds = tabs.map((t) => t.id);
    if (!allowedIds.includes(activeTab)) {
      setActiveTab(allowedIds[0]);
    }
  }, [userRole, activeTab]);

  // On a phone the tab bar scrolls sideways, so bring the open tab into view.
  useEffect(() => {
    document.getElementById(`settings-tab-${activeTab}`)?.scrollIntoView({ block: 'nearest', inline: 'center' });
  }, [activeTab, loading]);

  if (loading) {
    return (
      <div className="max-w-4xl mx-auto py-12 px-4 text-center" role="status">
        <div className="animate-spin w-8 h-8 border-4 border-accent border-t-transparent rounded-full mx-auto mb-4" aria-hidden="true" />
        <p className="text-ink-muted font-medium">Loading settings…</p>
      </div>
    );
  }

  const ratio = (formData.weight_won / (formData.weight_lost || 1)).toFixed(3);

  return (
    <div className="max-w-5xl mx-auto py-8 px-4 sm:px-6">
      <div className="mb-6">
        <h1 className="text-2xl sm:text-3xl font-bold text-ink tracking-tight">Settings</h1>
        <p className="mt-1 text-sm text-ink-muted">
          {isAdmin
            ? 'Models, prompts, credentials, brand voice, templates, service taxonomy and the pricing rate card.'
            : isBrandLead
              ? 'Manage company branding, brand voice & learning, document templates, services, and the master rate card. API keys and SSO are managed by your administrator.'
              : 'Service taxonomy and pricing rate card. Integrations, API keys, branding, and access are managed by your administrator.'}
        </p>
      </div>

      <div role="tablist" aria-label="Settings sections" onKeyDown={onTabListKeyDown} className="flex border-b border-border mb-8 gap-1 overflow-x-auto">
        {tabs.map((t) => {
          const Icon = t.icon;
          const active = activeTab === t.id;
          return (
            <button
              key={t.id}
              type="button"
              role="tab"
              aria-selected={active}
              aria-controls={active ? `settings-panel-${t.id}` : undefined}
              tabIndex={active ? 0 : -1}
              id={`settings-tab-${t.id}`}
              onClick={() => setActiveTab(t.id)}
              className={`tab px-3 -mb-px flex items-center gap-2 whitespace-nowrap ${active ? 'tab-active' : ''}`}
            >
              <Icon className="w-4 h-4" aria-hidden="true" />
              <span>{t.label}</span>
            </button>
          );
        })}
      </div>

      {error && (
        <div role="alert" className="mb-6 p-4 rounded-md bg-danger-soft border border-danger/40 text-sm font-semibold text-ink">
          {error}
        </div>
      )}

      {canEditCatalog && activeTab === 'branding' && (
        <div role="tabpanel" id="settings-panel-branding" aria-labelledby="settings-tab-branding">
          <BrandingSetup
            formData={formData}
            setFormData={editForm}
            isDark={isDark}
            saving={saving}
            onSave={handleSubmit}
            onGoToTab={setActiveTab}
            kbCount={kbCount}
            priceCount={priceCount}
            hasAnyKey={Boolean(formData.claude_api_key || formData.gemini_api_key || formData.groq_api_key)}
            onSeedSampleData={handleSeedSampleData}
            onRemoveSampleData={handleRemoveSampleData}
            seeding={seeding}
            onBundleApplied={handleBundleApplied}
          />
        </div>
      )}

      {canEditCatalog && activeTab === 'voice' && (
        <div role="tabpanel" id="settings-panel-voice" aria-labelledby="settings-tab-voice">
          <BrandVoiceSettings
            formData={formData}
            setFormData={editForm}
            saving={saving}
            onSave={handleSubmit}
          />
        </div>
      )}

      {canEditCatalog && activeTab === 'template' && (
        <div role="tabpanel" id="settings-panel-template" aria-labelledby="settings-tab-template">
          <DocumentTemplateSettings
            formData={formData}
            setFormData={editForm}
            saving={saving}
            onSave={handleSubmit}
          />
        </div>
      )}

      {isAdmin && activeTab === 'security' && (
        <div role="tabpanel" id="settings-panel-security" aria-labelledby="settings-tab-security">
          <SecuritySettings authStatus={authStatus} />
        </div>
      )}

      {hasPassword && activeTab === 'account' && (
        <div role="tabpanel" id="settings-panel-account" aria-labelledby="settings-tab-account">
          <AccountSettings user={authStatus.user} />
        </div>
      )}

      {activeTab === 'services' && (
        <div role="tabpanel" id="settings-panel-services" aria-labelledby="settings-tab-services">
          {!canEditCatalog && (
            <p className="mb-4 border-l-2 border-accent pl-3.5 py-1 text-xs text-ink-muted">
              Read-only reference. Only administrators or brand/commercial leads can edit the master services taxonomy.
            </p>
          )}
          <ServicesAdmin canEdit={canEditCatalog} />
        </div>
      )}

      {activeTab === 'pricing' && (
        <div role="tabpanel" id="settings-panel-pricing" aria-labelledby="settings-tab-pricing">
          {!canEditCatalog && (
            <p className="mb-4 border-l-2 border-accent pl-3.5 py-1 text-xs text-ink-muted">
              Master rate card (read-only). To adjust day rates or apply repeat-client / charity discounts for a specific bid, open that RFP&apos;s <strong className="text-ink">Pricing &amp; discounts</strong> tab.
            </p>
          )}
          <PricingAdmin canEdit={canEditCatalog} />
        </div>
      )}

      {isAdmin && activeTab === 'ai' && (
        <div role="tabpanel" id="settings-panel-ai" aria-labelledby="settings-tab-ai" className="max-w-4xl">
          <form onSubmit={handleSubmit} className="space-y-8">
            <section className="card" aria-labelledby="models-heading">
              <div className="flex items-center gap-2 border-b border-border pb-3 mb-5">
                <Cpu className="w-5 h-5 text-accent" aria-hidden="true" />
                <h2 id="models-heading" className="text-lg font-bold text-ink">
                  AI providers, keys &amp; models
                </h2>
              </div>
              <p className="help-text mb-5">
                For each tier: <strong>1.</strong> pick your provider, <strong>2.</strong> insert its API key (or local endpoint URL) and load models, then <strong>3.</strong> choose any model returned by that provider. Keys are stored locally in SQLite and never returned to the browser in full.
              </p>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
                {[
                  {
                    tier: 'classification',
                    title: 'Classification & intake',
                    desc: 'Tier 1 — fast and inexpensive for parsing, classification and gap detection.',
                    provField: 'classification_provider',
                    modelField: 'classification_model',
                    otherProvField: 'generation_provider',
                    otherLabel: 'Draft generation',
                  },
                  {
                    tier: 'generation',
                    title: 'Draft generation & Red Team',
                    desc: 'Tier 2 — higher capability for tone, RAG synthesis and brief assessments.',
                    provField: 'generation_provider',
                    modelField: 'generation_model',
                    otherProvField: 'classification_provider',
                    otherLabel: 'Classification & intake',
                  },
                ].map(({ tier, title, desc, provField, modelField, otherProvField, otherLabel }) => {
                  const provider = formData[provField];
                  const modelVal = formData[modelField];
                  const sharedWithOther = provider !== 'mock' && formData[otherProvField] === provider;
                  const models = providerModels[provider] || [];
                  const isLoading = Boolean(loadingModels[provider]);
                  const modelErr = modelErrors[provider];
                  const keyMeta = {
                    gemini: {
                      field: 'gemini_api_key',
                      label: 'Google Gemini API key',
                      placeholder: 'AIza… or AQ.…',
                      help: 'Stored securely for Google Gemini.',
                    },
                    claude: {
                      field: 'claude_api_key',
                      label: 'Anthropic Claude API key',
                      placeholder: 'sk-ant-api03-…',
                      help: 'Stored securely for Anthropic Claude.',
                    },
                    groq: {
                      field: 'groq_api_key',
                      label: 'Groq API key',
                      placeholder: 'gsk_…',
                      help: 'Stored securely for Groq.',
                    },
                    local: {
                      field: 'local_api_key',
                      label: 'Local endpoint API key',
                      placeholder: 'Leave blank for Ollama / LM Studio',
                      help: 'Only needed if your server enforces bearer auth.',
                      optional: true,
                    },
                  }[provider];
                  const keyOverride = keyMeta ? formData[keyMeta.field] : undefined;
                  const hasCurrentInList = models.some((m) => m.id === modelVal);

                  return (
                    <div key={tier} className="space-y-4 pt-4 md:pt-0 first:pt-0 border-t md:border-t-0 border-border md:first:pr-6 md:last:pl-6 md:last:border-l">
                      <div>
                        <p className="text-sm font-bold text-ink">{title}</p>
                        <p className="help-text mt-0.5">{desc}</p>
                      </div>

                      {/* Step 1: Pick provider */}
                      <div>
                        <label htmlFor={`${tier}-provider`} className="block text-xs font-semibold text-ink mb-1">
                          1. Provider
                        </label>
                        <select
                          id={`${tier}-provider`}
                          value={provider}
                          onChange={(e) => handleProviderChange(tier, e.target.value)}
                          className="input-field"
                        >
                          {LLM_PROVIDERS.map((p) => (
                            <option key={p.value} value={p.value}>
                              {p.label}
                            </option>
                          ))}
                        </select>
                      </div>

                      {/* Step 2: Insert API key / local base URL */}
                      {provider !== 'mock' && keyMeta && (
                        <div className="space-y-3 pt-1 border-t border-border">
                          {provider === 'local' && (
                            <div>
                              <div className="flex items-center justify-between mb-1">
                                <label htmlFor={`${tier}-local-base-url`} className="text-xs font-semibold text-ink">
                                  2. Local / OpenAI-compatible base URL
                                </label>
                                {managedByEnv.includes('local_base_url') && <span className="text-xs font-mono text-accent">Managed via env</span>}
                              </div>
                              <input
                                id={`${tier}-local-base-url`}
                                type="url"
                                disabled={managedByEnv.includes('local_base_url')}
                                value={formData.local_base_url}
                                onChange={(e) => set('local_base_url', e.target.value)}
                                placeholder="http://127.0.0.1:11434/v1"
                                className="input-field font-mono text-xs"
                              />
                              <p className="help-text mt-1">Ollama: <code className="font-mono">http://127.0.0.1:11434/v1</code> · LM Studio: <code className="font-mono">http://127.0.0.1:1234/v1</code>.</p>
                            </div>
                          )}

                          <SecretField
                            id={`${tier}-${keyMeta.field}`}
                            label={provider === 'local' ? 'Endpoint API key' : `2. ${keyMeta.label}`}
                            optional={Boolean(keyMeta.optional)}
                            managedByEnv={managedByEnv.includes(keyMeta.field)}
                            value={formData[keyMeta.field]}
                            onChange={(v) => set(keyMeta.field, v)}
                            placeholder={keyMeta.placeholder}
                            help={sharedWithOther ? `${keyMeta.help} Shared with ${otherLabel}.` : keyMeta.help}
                          />

                          <button
                            type="button"
                            onClick={() =>
                              fetchModelsForProvider(provider, {
                                api_key: keyOverride,
                                base_url: provider === 'local' ? formData.local_base_url : undefined,
                              })
                            }
                            disabled={isLoading}
                            className="btn-secondary text-xs w-full sm:w-auto"
                          >
                            <RefreshCw className={`w-3.5 h-3.5 ${isLoading ? 'animate-spin' : ''}`} aria-hidden="true" />
                            <span>{isLoading ? 'Loading models…' : models.length > 0 ? 'Refresh models' : 'Load models'}</span>
                          </button>
                        </div>
                      )}

                      {/* Step 3: Pick model */}
                      <div className="pt-1 border-t border-border">
                        <label htmlFor={`${tier}-model`} className="block text-xs font-semibold text-ink mb-1">
                          {provider === 'mock' ? '2. Model' : '3. Model'}
                        </label>

                        {models.length > 0 ? (
                          <select
                            id={`${tier}-model`}
                            value={modelVal}
                            onChange={(e) => set(modelField, e.target.value)}
                            className="input-field font-mono text-xs"
                          >
                            {!hasCurrentInList && modelVal && (
                              <option value={modelVal}>{modelVal} (current)</option>
                            )}
                            {models.map((m) => (
                              <option key={m.id} value={m.id}>
                                {m.label}
                              </option>
                            ))}
                          </select>
                        ) : (
                          <input
                            id={`${tier}-model`}
                            type="text"
                            value={modelVal}
                            onChange={(e) => set(modelField, e.target.value)}
                            placeholder={provider === 'mock' ? 'mock-deterministic' : 'Paste key above & click Load models, or enter ID'}
                            className="input-field font-mono text-xs"
                          />
                        )}

                        {modelErr && (
                          <p className="help-text mt-1 text-ink-muted">{modelErr}</p>
                        )}
                        {provider !== 'mock' && models.length === 0 && !modelErr && (
                          <p className="help-text mt-1">Insert your key above and click <strong>Load models</strong> to populate the dropdown.</p>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            </section>

            <section className="card" aria-labelledby="bias-heading">
              <div className="flex items-center gap-2 border-b border-border pb-3 mb-5">
                <Sliders className="w-5 h-5 text-accent" aria-hidden="true" />
                <div>
                  <h2 id="bias-heading" className="text-lg font-bold text-ink">
                    Outcome-weighted retrieval
                  </h2>
                  <p className="help-text">How strongly RAG retrieval favours content from won proposals over lost ones.</p>
                </div>
              </div>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
                <div>
                  <div className="flex items-center justify-between mb-1">
                    <label htmlFor="weight-won" className="text-sm font-semibold text-ink">
                      Won multiplier
                    </label>
                    <span className="chip chip-success font-mono">{Number(formData.weight_won).toFixed(2)}×</span>
                  </div>
                  <p className="help-text mb-2">Default 1.25 (+25%). Higher values lean harder on winning bids.</p>
                  <input id="weight-won" type="number" step="0.05" min="1.00" max="2.50" value={formData.weight_won} onChange={(e) => set('weight_won', parseFloat(e.target.value) || 1.0)} className="input-field font-mono" />
                </div>
                <div>
                  <div className="flex items-center justify-between mb-1">
                    <label htmlFor="weight-lost" className="text-sm font-semibold text-ink">
                      Lost multiplier
                    </label>
                    <span className="chip chip-danger font-mono">{Number(formData.weight_lost).toFixed(2)}×</span>
                  </div>
                  <p className="help-text mb-2">Default 0.90 (−10%). De-prioritises language from unsuccessful bids.</p>
                  <input id="weight-lost" type="number" step="0.05" min="0.10" max="1.00" value={formData.weight_lost} onChange={(e) => set('weight_lost', parseFloat(e.target.value) || 0.9)} className="input-field font-mono" />
                </div>
              </div>
              <p className="mt-4 pt-3 border-t border-border text-xs text-ink-muted">
                <strong className="text-ink">Current ratio:</strong> <span className="font-mono font-semibold text-ink">{ratio}×</span> — won content ranks {ratio}× higher than equivalent lost content.
              </p>
            </section>

            <section className="card" aria-labelledby="keys-heading">
              <div className="flex items-center gap-2 border-b border-border pb-3 mb-5">
                <Key className="w-5 h-5 text-accent" aria-hidden="true" />
                <h2 id="keys-heading" className="text-lg font-bold text-ink">
                  CRM integration (HubSpot)
                </h2>
              </div>
              <p className="help-text mb-4">
                LLM API keys are configured directly beside each provider above. HubSpot sync is built in today; Salesforce, Zoho, or Pipedrive can plug into the same sync adapter when needed.
              </p>
              <div className="space-y-4">
                <SecretField
                  id="hubspot-key"
                  label="HubSpot private app token"
                  optional
                  managedByEnv={managedByEnv.includes('hubspot_api_key')}
                  value={formData.hubspot_api_key}
                  onChange={(v) => set('hubspot_api_key', v)}
                  placeholder="pat-na1-…"
                  help="Links RFPs to HubSpot deals and syncs lifecycle stages (draft → decision maker bought-in, won → closed won)."
                />
                <div>
                  <div className="flex items-center justify-between mb-1">
                    <label htmlFor="hubspot-portal" className="block text-sm font-semibold text-ink">
                      HubSpot portal / account ID
                    </label>
                    {managedByEnv.includes('hubspot_portal_id') && <span className="text-xs font-mono text-accent">Managed via env</span>}
                  </div>
                  <input id="hubspot-portal" type="text" disabled={managedByEnv.includes('hubspot_portal_id')} value={formData.hubspot_portal_id} onChange={(e) => set('hubspot_portal_id', e.target.value)} placeholder="e.g. 14592031" className="input-field font-mono" />
                </div>
              </div>
            </section>

            <section className="card" aria-labelledby="prompts-heading">
              <div className="flex items-center justify-between border-b border-border pb-3 mb-5">
                <div className="flex items-center gap-2">
                  <MessageSquare className="w-5 h-5 text-accent" aria-hidden="true" />
                  <h2 id="prompts-heading" className="text-lg font-bold text-ink">
                    System & tone prompts
                  </h2>
                </div>
                <button type="button" onClick={handleResetPrompts} className="btn-ghost text-xs">
                  <RotateCcw className="w-3.5 h-3.5" aria-hidden="true" />
                  <span>Reset to defaults</span>
                </button>
              </div>
              <div className="space-y-6">
                <div>
                  <div className="flex items-center justify-between mb-1">
                    <label htmlFor="system-prompt" className="text-sm font-semibold text-ink">
                      Master system prompt
                    </label>
                    <span className="help-text">{formData.system_prompt.length} chars</span>
                  </div>
                  <p className="help-text mb-2">Core behaviour, non-hallucination rules and [MORE INFO REQUIRED] marker requirements.</p>
                  <textarea id="system-prompt" rows={10} value={formData.system_prompt} onChange={(e) => set('system_prompt', e.target.value)} className="input-field font-mono text-xs leading-relaxed" />
                </div>
                <div className="border-t border-border pt-4 flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                  <div>
                    <p className="text-sm font-semibold text-ink">Tone of voice &amp; past-bid learning</p>
                    <p className="help-text">House voice instructions, banned clichés, British English enforcement, and won-proposal exemplars live in Brand voice so brand leads can manage them directly.</p>
                  </div>
                  <button type="button" onClick={() => setActiveTab('voice')} className="btn-secondary text-xs flex-shrink-0">
                    Open Brand voice
                  </button>
                </div>
              </div>
            </section>

            <section className="card" aria-labelledby="export-heading">
              <div className="flex items-center gap-2 border-b border-border pb-3 mb-5">
                <FileCheck className="w-5 h-5 text-accent" aria-hidden="true" />
                <h2 id="export-heading" className="text-lg font-bold text-ink">
                  Google Docs export
                </h2>
              </div>
              <div className="space-y-4">
                <div className="flex items-start justify-between gap-4 py-3 border-b border-border">
                  <div>
                    <p id="mock-export-label" className="text-sm font-semibold text-ink">
                      Mock / dry-run export mode
                    </p>
                    <p id="mock-export-desc" className="help-text mt-1">
                      When on, exports simulate the Google Docs API: the full payload is logged and a placeholder document URL is returned. No credentials needed.
                    </p>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={formData.mock_google_export}
                    aria-labelledby="mock-export-label"
                    aria-describedby="mock-export-desc"
                    onClick={() => set('mock_google_export', !formData.mock_google_export)}
                    className={`relative inline-flex h-6 w-11 flex-shrink-0 items-center rounded-full border-2 border-transparent transition-colors ${
                      formData.mock_google_export ? 'bg-accent' : 'bg-border-strong'
                    }`}
                  >
                    <span className={`inline-block h-5 w-5 rounded-full bg-surface shadow transition-transform ${formData.mock_google_export ? 'translate-x-5' : 'translate-x-0'}`} aria-hidden="true" />
                  </button>
                </div>

                <div>
                  <label htmlFor="google-creds" className="block text-sm font-semibold text-ink mb-1">
                    Google OAuth credentials file path
                  </label>
                  <input id="google-creds" type="text" value={formData.google_credentials_path} onChange={(e) => set('google_credentials_path', e.target.value)} placeholder="credentials.json" className="input-field font-mono" aria-describedby="google-creds-help" />
                  <p id="google-creds-help" className="help-text mt-1">
                    Relative to the backend directory, or an absolute path to the OAuth client JSON.
                  </p>
                </div>

                <div className="mt-4 pt-4 border-t border-border">
                  <div className="flex items-center justify-between mb-3">
                    <h3 className="text-sm font-bold text-ink">Enable live export</h3>
                    <a href="https://console.cloud.google.com/" target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-xs font-semibold text-accent underline underline-offset-2">
                      <span>Google Cloud Console</span>
                      <ArrowUpRight className="w-3.5 h-3.5" aria-hidden="true" />
                    </a>
                  </div>
                  <ol className="list-decimal list-inside space-y-2 text-xs text-ink leading-relaxed">
                    <li>
                      <strong>Create a project</strong> in Google Cloud Console.
                    </li>
                    <li>
                      <strong>Enable APIs</strong>: <em>APIs & Services → Library</em> → enable <strong>Google Docs API</strong> and <strong>Google Drive API</strong>.
                    </li>
                    <li>
                      <strong>OAuth consent screen</strong> with scopes <code className="font-mono bg-surface px-1 rounded border border-border">…/auth/documents</code> and{' '}
                      <code className="font-mono bg-surface px-1 rounded border border-border">…/auth/drive.file</code>.
                    </li>
                    <li>
                      <strong>Create credentials</strong>: OAuth client ID → <strong>Desktop app</strong> → download JSON → save as{' '}
                      <code className="font-mono bg-surface px-1 rounded border border-border">credentials.json</code>.
                    </li>
                    <li>
                      <strong>Switch off mock mode</strong> above and save. The first export opens a browser consent flow.
                    </li>
                  </ol>
                </div>
              </div>
            </section>

            <div className="flex items-center justify-end pt-2">
              <button type="submit" disabled={saving} className="btn-primary px-6">
                <Save className="w-4 h-4" aria-hidden="true" />
                <span>{saving ? 'Saving…' : 'Save settings'}</span>
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
