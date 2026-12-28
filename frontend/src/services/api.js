/**
 * RFP Response Assistant — API client.
 * All requests go to the relative `/api` base, which the Vite dev server proxies
 * to the FastAPI backend (default port 4010). In production the static build is
 * expected to be served behind the same origin as the API.
 */

const API_BASE = (import.meta.env?.VITE_API_BASE_URL || '/api').replace(/\/$/, '');

/** Fired when the server says nobody is signed in any more, so the app can show the sign-in form. */
export const SIGNED_OUT_EVENT = 'rfp:signed-out';

function reportIfSignedOut(status, endpoint) {
  if (status === 401 && !endpoint.startsWith('/auth/')) window.dispatchEvent(new Event(SIGNED_OUT_EVENT));
}

// The API sends either a sentence or a list of { loc, msg } field problems.
function describeDetail(detail) {
  if (typeof detail === 'string') return detail;
  if (!Array.isArray(detail)) return JSON.stringify(detail);
  return detail
    .map((d) => {
      const field = Array.isArray(d.loc) ? d.loc.filter((p) => p !== 'body').join(' ').replace(/_/g, ' ') : '';
      const msg = String(d.msg || 'is not valid').replace(/^Value error, /, '');
      return field ? `${field}: ${msg}` : msg;
    })
    .join(' ');
}

async function request(endpoint, options = {}) {
  const url = `${API_BASE}${endpoint}`;
  
  const headers = {
    'Accept': 'application/json',
    ...options.headers,
  };

  if (options.body && !(options.body instanceof FormData)) {
    headers['Content-Type'] = 'application/json';
  }

  const config = {
    credentials: 'include',
    ...options,
    headers,
  };

  if (options.body && typeof options.body === 'object' && !(options.body instanceof FormData)) {
    config.body = JSON.stringify(options.body);
  }

  try {
    const response = await fetch(url, config);

    if (response.status === 204) {
      return null;
    }

    const contentType = response.headers.get('content-type');
    let data;
    if (contentType && contentType.includes('application/json')) {
      data = await response.json();
    } else {
      data = await response.text();
    }

    if (!response.ok) {
      reportIfSignedOut(response.status, endpoint);
      const errorMsg = (data && data.detail) 
        ? describeDetail(data.detail)
        : (data && data.message ? data.message : `HTTP error ${response.status}: ${response.statusText}`);
      const error = new Error(errorMsg);
      error.status = response.status;
      error.data = data;
      throw error;
    }

    return data;
  } catch (err) {
    console.error(`[API Error] ${options.method || 'GET'} ${url}:`, err);
    throw err;
  }
}

export const api = {
  // --- Health ---
  getHealth: () => request('/health'),

  // --- Settings (F03) ---
  getSettings: () => request('/settings'),
  updateSettings: (settingsData) => request('/settings', {
    method: 'PUT',
    body: settingsData,
  }),
  listProviderModels: (payload) => request('/settings/models', {
    method: 'POST',
    body: payload,
  }),
  exportConfigBundle: (params = {}) => {
    const qs = new URLSearchParams();
    if (params.include_pricing === false) qs.append('include_pricing', 'false');
    if (params.include_boilerplate === false) qs.append('include_boilerplate', 'false');
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return request(`/settings/bundle${suffix}`);
  },
  importConfigBundle: (bundle, preview = true) => request('/settings/bundle', {
    method: 'POST',
    body: { bundle, preview },
  }),

  // --- Auth, SSO, RBAC & Audit ---
  getAuthStatus: () => request('/auth/status'),
  bootstrapAdmin: (payload) => request('/auth/bootstrap', {
    method: 'POST',
    body: payload,
  }),
  login: (payload) => request('/auth/login', {
    method: 'POST',
    body: payload,
  }),
  logout: () => request('/auth/logout', { method: 'POST' }),
  getUsers: () => request('/auth/users'),
  createUser: (payload) => request('/auth/users', {
    method: 'POST',
    body: payload,
  }),
  deleteUser: (id) => request(`/auth/users/${id}`, { method: 'DELETE' }),
  changePassword: (payload) => request('/auth/password', { method: 'POST', body: payload }),
  createPasswordResetLink: (userId) => request(`/auth/users/${userId}/password-reset`, { method: 'POST' }),
  checkPasswordReset: (token) => request('/auth/password-reset/check', { method: 'POST', body: { token } }),
  resetPassword: (payload) => request('/auth/password-reset', { method: 'POST', body: payload }),
  getAuditLog: (limit = 100) => request(`/auth/audit-log?limit=${limit}`),

  // --- Services Management (F04) ---
  getServices: () => request('/services'),
  createService: (serviceData) => request('/services', {
    method: 'POST',
    body: serviceData,
  }),
  deleteService: (id) => request(`/services/${id}`, {
    method: 'DELETE',
  }),

  // --- RFP Core (F01, F06, F07, F26) ---
  getRFPs: (filters = {}) => {
    const params = new URLSearchParams();
    if (filters.client) params.append('client', filters.client);
    if (filters.status) params.append('status', filters.status);
    if (filters.outcome) params.append('outcome', filters.outcome);
    if (filters.service_id) params.append('service_id', filters.service_id);
    const query = params.toString() ? `?${params.toString()}` : '';
    return request(`/rfps${query}`);
  },
  getRFP: (id) => request(`/rfps/${id}`),
  createRFP: (rfpData) => request('/rfps', {
    method: 'POST',
    body: rfpData,
  }),
  updateRFP: (id, rfpData) => request(`/rfps/${id}`, {
    method: 'PUT',
    body: rfpData,
  }),
  uploadRFP: (formData) => request('/rfps/upload', {
    method: 'POST',
    body: formData,
  }),

  // --- Sections & Classification (F09, F10, F18) ---
  classifyRFP: (rfpId) => request(`/rfps/${rfpId}/classify`, {
    method: 'POST',
  }),
  classifySections: (rfpId) => request(`/rfps/${rfpId}/classify`, {
    method: 'POST',
  }),
  updateSection: (rfpId, sectionId, sectionData) => request(`/rfps/${rfpId}/sections/${sectionId}`, {
    method: 'PUT',
    body: sectionData,
  }),
  addSection: (rfpId, sectionData) => request(`/rfps/${rfpId}/sections`, {
    method: 'POST',
    body: sectionData,
  }),
  deleteSection: (rfpId, sectionId) => request(`/rfps/${rfpId}/sections/${sectionId}`, {
    method: 'DELETE',
  }),
  reorderSections: (rfpId, sectionIds) => request(`/rfps/${rfpId}/sections/reorder`, {
    method: 'PUT',
    body: { section_ids: sectionIds },
  }),
  generateSectionDraft: (rfpId, sectionId) => request(`/rfps/${rfpId}/sections/${sectionId}/generate`, {
    method: 'POST',
  }),

  // --- Account Manager Notes (F17) ---
  getNotes: (rfpId) => request(`/rfps/${rfpId}/notes`),
  createNote: (rfpId, noteData) => request(`/rfps/${rfpId}/notes`, {
    method: 'POST',
    body: noteData,
  }),
  deleteNote: (rfpId, noteId) => request(`/rfps/${rfpId}/notes/${noteId}`, {
    method: 'DELETE',
  }),

  // --- Open Questions (F20) ---
  getOpenQuestions: (rfpId) => request(`/rfps/${rfpId}/open-questions`),
  resolveOpenQuestion: (rfpId, questionId, resolutionData) => request(`/rfps/${rfpId}/open-questions/${questionId}`, {
    method: 'PUT',
    body: resolutionData,
  }),

  // --- Batch draft generation ---
  generateAllDrafts: (rfpId, options = {}) => request(`/rfps/${rfpId}/generate-all`, {
    method: 'POST',
    body: options,
  }),

  // --- Google Docs & Word Export (F23, F24) ---
  exportToGoogleDocs: (rfpId, options = {}) => request(`/rfps/${rfpId}/export`, {
    method: 'POST',
    body: options,
  }),
  getDocxExportUrl: (rfpId) => `${API_BASE}/rfps/${rfpId}/export/docx`,
  getPdfExportUrl: (rfpId) => `${API_BASE}/rfps/${rfpId}/export/pdf`,
  getExportReadiness: (rfpId) => request(`/rfps/${rfpId}/export/readiness`),
  downloadExportFile: async (rfpId, format, options = {}) => {
    const ext = format === 'pdf' ? 'pdf' : 'docx';
    const qs = new URLSearchParams();
    if (ext === 'pdf' && options.draftWatermark) qs.append('draft_watermark', 'true');
    if (ext === 'pdf' && options.stripMarkers) qs.append('strip_markers', 'true');
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    const response = await fetch(`${API_BASE}/rfps/${rfpId}/export/${ext}${suffix}`, {
      method: 'GET',
      credentials: 'include',
    });
    if (!response.ok) {
      reportIfSignedOut(response.status, '/rfps');
      let msg = `Download failed (HTTP ${response.status})`;
      try {
        const data = await response.json();
        if (data?.detail) msg = data.detail;
      } catch {
        // leave default
      }
      throw new Error(msg);
    }
    const cd = response.headers.get('content-disposition') || '';
    const match = cd.match(/filename="([^"]+)"/i);
    const filename = match ? match[1] : `proposal-${rfpId}.${ext}`;
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    return filename;
  },
  getCRMProviders: () => request('/crm/providers'),
  fetchCRMDeal: (provider, externalId, { dryRun = false } = {}) =>
    request(`/crm/deals/${encodeURIComponent(provider)}/${encodeURIComponent(externalId)}${dryRun ? '?dry_run=true' : ''}`),

  // --- Self-Improving Learning & TOV ---
  getRFPLearnings: (rfpId) => request(`/rfps/${rfpId}/learnings`),
  getLearningOverview: () => request('/learning/overview'),

  // --- Brief Compliance Assessment ---
  getAssessment: (rfpId) => request(`/rfps/${rfpId}/assessment`),
  runAssessment: (rfpId) => request(`/rfps/${rfpId}/assess`, { method: 'POST' }),

  // --- Review Comments & Approval Workflow ---
  getComments: (rfpId) => request(`/rfps/${rfpId}/comments`),
  createComment: (rfpId, payload) => request(`/rfps/${rfpId}/comments`, {
    method: 'POST',
    body: payload,
  }),
  updateCommentStatus: (rfpId, commentId, status) => request(`/rfps/${rfpId}/comments/${commentId}`, {
    method: 'PATCH',
    body: { status },
  }),
  deleteComment: (rfpId, commentId) => request(`/rfps/${rfpId}/comments/${commentId}`, {
    method: 'DELETE',
  }),
  setApproval: (rfpId, payload) => request(`/rfps/${rfpId}/approval`, {
    method: 'POST',
    body: payload,
  }),

  // --- Case-by-Case RFP Pricing & Discount Builder ---
  getRFPPricing: (rfpId) => request(`/rfps/${rfpId}/pricing`),
  syncRFPPricingMaster: (rfpId) => request(`/rfps/${rfpId}/pricing/sync-master`, { method: 'POST' }),
  addRFPPriceLine: (rfpId, payload) => request(`/rfps/${rfpId}/pricing/lines`, {
    method: 'POST',
    body: payload,
  }),
  updateRFPPriceLine: (rfpId, lineId, payload) => request(`/rfps/${rfpId}/pricing/lines/${lineId}`, {
    method: 'PUT',
    body: payload,
  }),
  deleteRFPPriceLine: (rfpId, lineId) => request(`/rfps/${rfpId}/pricing/lines/${lineId}`, {
    method: 'DELETE',
  }),
  updateRFPPricingSettings: (rfpId, payload) => request(`/rfps/${rfpId}/pricing/settings`, {
    method: 'PUT',
    body: payload,
  }),
  applyRFPPricingToSection: (rfpId) => request(`/rfps/${rfpId}/pricing/apply-to-section`, {
    method: 'POST',
  }),
  archiveRFPToKB: (rfpId) => request(`/rfps/${rfpId}/archive-to-kb`, { method: 'POST' }),

  // --- Knowledge Base & RAG (F11, F12, F13, F16) ---
  getKBDocuments: (filters = {}) => {
    const params = new URLSearchParams();
    if (filters.query) params.append('query', filters.query);
    if (filters.type) params.append('type', filters.type);
    if (filters.outcome) params.append('outcome', filters.outcome);
    if (filters.service_id) params.append('service_id', filters.service_id);
    const query = params.toString() ? `?${params.toString()}` : '';
    return request(`/kb${query}`);
  },
  getKBDocument: (id) => request(`/kb/${id}`),
  createKBDocument: (docData) => request('/kb', {
    method: 'POST',
    body: docData,
  }),
  updateKBDocument: (id, docData) => request(`/kb/${id}`, {
    method: 'PUT',
    body: docData,
  }),
  deleteKBDocument: (id) => request(`/kb/${id}`, {
    method: 'DELETE',
  }),
  uploadKBDocument: (formData) => request('/kb/upload', {
    method: 'POST',
    body: formData,
  }),
  seedKBDocuments: () => request('/kb/seed', { method: 'POST' }),

  // --- Structured Pricing (F14, F15) ---
  getPriceItems: (filters = {}) => {
    const params = new URLSearchParams();
    if (filters.service_id) params.append('service_id', filters.service_id);
    const query = params.toString() ? `?${params.toString()}` : '';
    return request(`/pricing${query}`);
  },
  createPriceItem: (priceData) => request('/pricing', {
    method: 'POST',
    body: priceData,
  }),
  updatePriceItem: (id, priceData) => request(`/pricing/${id}`, {
    method: 'PUT',
    body: priceData,
  }),
  deletePriceItem: (id) => request(`/pricing/${id}`, {
    method: 'DELETE',
  }),
  seedPriceItems: () => request('/pricing/seed', { method: 'POST' }),
  removeSampleData: () => request('/settings/sample-data', { method: 'DELETE' }),
};

