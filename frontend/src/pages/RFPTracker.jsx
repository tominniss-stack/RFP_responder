import React, { useState, useEffect } from 'react';
import { Plus, Search, ArrowUpRight, FileText, Download } from 'lucide-react';
import { api } from '../services/api';
import ScrollRegion from '../components/ScrollRegion';
import { StatusBadge, OpenQuestionBadge, DeadlineBadge, BudgetTypeBadge, formatGBP } from '../components/Badge';

const OUTCOME_STATUSES = ['won', 'lost', 'no decision'];
const STAGE_WEIGHT = { draft: 0.25, submitted: 0.5, won: 1, lost: 0, 'no decision': 0 };

function csvSafeCell(val) {
  const s = String(val ?? '');
  const escaped = /^[=+\-@\t\r]/.test(s) ? `'${s}` : s;
  return `"${escaped.replace(/"/g, '""')}"`;
}

export default function RFPTracker({ onSelectRFP, onNewRFP, canEdit = true, trialMode = false, onOpenSetup, onDismissTrial }) {
  const [rfps, setRfps] = useState([]);
  const [services, setServices] = useState([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(null);

  const [searchTerm, setSearchTerm] = useState('');
  const [serviceFilter, setServiceFilter] = useState('all');
  const [valueFilter, setValueFilter] = useState('all');
  const [statusFilter, setStatusFilter] = useState('all');
  const [outcomeFilter, setOutcomeFilter] = useState('all');
  const [sortBy, setSortBy] = useState('newest');

  useEffect(() => {
    loadData();
  }, []);

  async function loadData() {
    setLoading(true);
    setLoadError(null);
    try {
      const [rfpsData, servicesData] = await Promise.all([api.getRFPs(), api.getServices().catch(() => [])]);
      setRfps(Array.isArray(rfpsData) ? rfpsData : []);
      setServices(Array.isArray(servicesData) ? servicesData : []);
    } catch (err) {
      setLoadError(err.message || 'Could not load RFPs.');
    } finally {
      setLoading(false);
    }
  }

  const filteredRFPs = rfps.filter((rfp) => {
    const matchesSearch = (rfp.client_name || '').toLowerCase().includes(searchTerm.toLowerCase());

    let matchesService = true;
    if (serviceFilter !== 'all') {
      matchesService = (rfp.services || []).some((s) => {
        if (typeof s === 'object' && s !== null) return String(s.id) === String(serviceFilter) || s.name === serviceFilter;
        const svc = services.find((x) => String(x.id) === String(serviceFilter));
        return String(s) === String(serviceFilter) || (svc && s === svc.name);
      });
    }

    let matchesValue = true;
    const val = Number(rfp.value) || 0;
    if (valueFilter === 'under_25k') matchesValue = val > 0 && val < 25000;
    else if (valueFilter === '25k_50k') matchesValue = val >= 25000 && val <= 50000;
    else if (valueFilter === '50k_100k') matchesValue = val >= 50000 && val <= 100000;
    else if (valueFilter === 'over_100k') matchesValue = val > 100000;

    const status = (rfp.status || '').toLowerCase();
    const matchesStatus = statusFilter === 'all' || status === statusFilter;

    let matchesOutcome = true;
    if (outcomeFilter === 'pending') matchesOutcome = !OUTCOME_STATUSES.includes(status);
    else if (outcomeFilter !== 'all') matchesOutcome = status === outcomeFilter;

    return matchesSearch && matchesService && matchesValue && matchesStatus && matchesOutcome;
  }).sort((a, b) => {
    if (sortBy === 'deadline') {
      const da = a.deadline ? new Date(a.deadline).getTime() : Number.MAX_SAFE_INTEGER;
      const db = b.deadline ? new Date(b.deadline).getTime() : Number.MAX_SAFE_INTEGER;
      return da - db;
    }
    if (sortBy === 'value') return (Number(b.value) || 0) - (Number(a.value) || 0);
    if (sortBy === 'client') return (a.client_name || '').localeCompare(b.client_name || '');
    return (Number(b.id) || 0) - (Number(a.id) || 0);
  });

  function exportPipelineCSV() {
    const header = ['Client', 'Owner', 'Services', 'Status', 'Estimated Value (GBP)', 'Deadline', 'Open Gaps', 'HubSpot Deal ID'];
    const rows = filteredRFPs.map((r) => [
      r.client_name,
      r.bid_owner || '',
      Array.isArray(r.services) ? r.services.map((s) => (typeof s === 'object' ? s.name : s)).join('; ') : '',
      r.status || 'draft',
      r.value != null ? Number(r.value).toFixed(2) : '',
      r.deadline || '',
      r.open_questions_count || 0,
      r.hubspot_deal_id || '',
    ]);
    const csv = [header, ...rows].map((row) => row.map(csvSafeCell).join(',')).join('\n');
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `rfp-pipeline-${new Date().toISOString().slice(0, 10)}.csv`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  }

  const activeRFPs = rfps.filter((r) => !OUTCOME_STATUSES.includes((r.status || '').toLowerCase()));
  const activeValue = activeRFPs.reduce((acc, r) => acc + (Number(r.value) || 0), 0);
  const weightedValue = activeRFPs.reduce((acc, r) => acc + (Number(r.value) || 0) * (STAGE_WEIGHT[(r.status || 'draft').toLowerCase()] ?? 0.25), 0);
  const wonRFPs = rfps.filter((r) => r.status === 'won');
  const wonValue = wonRFPs.reduce((acc, r) => acc + (Number(r.value) || 0), 0);
  const wonCount = wonRFPs.length;
  const decided = rfps.filter((r) => r.status === 'won' || r.status === 'lost').length;
  const winRate = decided ? Math.round((wonCount / decided) * 100) : null;
  const overdueCount = activeRFPs.filter((r) => r.deadline && new Date(r.deadline).getTime() < Date.now() - 86400000).length;
  const totalOpenGaps = rfps.reduce((acc, r) => acc + (r.open_questions_count || 0), 0);

  return (
    <div className="max-w-7xl mx-auto py-8 px-4 sm:px-6 lg:px-8">
      <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-4 mb-6">
        <div>
          <h1 className="text-2xl sm:text-3xl font-bold text-ink tracking-tight">RFP Tracker</h1>
          <p className="mt-1 text-sm text-ink-muted">Monitor, draft and track responses from document intake through to export.</p>
        </div>
        <div className="flex flex-wrap items-center gap-2 self-start sm:self-auto">
          <button type="button" onClick={exportPipelineCSV} disabled={filteredRFPs.length === 0} className="btn-secondary text-xs">
            <Download className="w-3.5 h-3.5" aria-hidden="true" />
            <span>Export CSV</span>
          </button>
          {canEdit && (
            <button type="button" onClick={onNewRFP} className="btn-primary">
              <Plus className="w-4 h-4" aria-hidden="true" />
              <span>New RFP response</span>
            </button>
          )}
        </div>
      </div>

      {trialMode && (
        <aside aria-label="Trial workspace" className="mb-6 border-l-2 border-accent pl-4 py-2 flex flex-col sm:flex-row sm:items-center justify-between gap-3 text-sm">
          <div>
            <p className="font-semibold text-ink">Trial workspace active — loaded with sample proposals and pricing</p>
            <p className="text-xs text-ink-muted mt-0.5">Configure your company brand, logo, colours, and LLM provider when you are ready to switch to live work.</p>
          </div>
          <div className="flex items-center gap-3 flex-shrink-0">
            {onOpenSetup && (
              <button type="button" onClick={onOpenSetup} className="text-xs font-semibold text-accent underline underline-offset-2 hover:text-accent-hover">
                Open branding &amp; setup
              </button>
            )}
            {onDismissTrial && (
              <button type="button" onClick={onDismissTrial} className="text-xs text-ink-muted hover:text-ink">
                Dismiss
              </button>
            )}
          </div>
        </aside>
      )}

      <ul
        className="grid grid-cols-2 sm:grid-cols-4 border-y border-border sm:divide-x divide-border mb-6 list-none p-0 m-0"
        aria-label="Pipeline summary"
      >
        <li className="py-4 pr-4 sm:px-4 sm:first:pl-0 border-b sm:border-b-0 border-border">
          <p className="field-label mb-0">Active pipeline</p>
          <p className="text-2xl font-bold text-ink mt-1 font-mono tabular-nums">{formatGBP(activeValue)}</p>
          <p className="text-xs text-ink-muted mt-0.5 font-mono">{activeRFPs.length} open bid{activeRFPs.length === 1 ? '' : 's'}</p>
        </li>
        <li className="py-4 pl-4 sm:px-4 border-b border-l sm:border-b-0 sm:border-l-0 border-border">
          <p className="field-label mb-0">Weighted value</p>
          <p className="text-2xl font-bold text-ink mt-1 font-mono tabular-nums">{formatGBP(weightedValue)}</p>
          <p className="text-xs text-ink-muted mt-0.5 font-mono">25% draft · 50% submitted</p>
        </li>
        <li className="py-4 pr-4 sm:px-4">
          <p className="field-label mb-0">Won revenue{winRate !== null ? ` · ${winRate}%` : ''}</p>
          <p className="text-2xl font-bold text-success mt-1 font-mono tabular-nums">{formatGBP(wonValue)}</p>
          <p className="text-xs text-ink-muted mt-0.5 font-mono">{wonCount} won of {decided} decided</p>
        </li>
        <li className="py-4 pl-4 sm:px-4 sm:last:pr-0 border-l sm:border-l-0 border-border">
          <p className="field-label mb-0">Attention needed</p>
          <p className={`text-2xl font-bold mt-1 font-mono tabular-nums ${totalOpenGaps > 0 || overdueCount > 0 ? 'text-warning' : 'text-ink'}`}>
            {totalOpenGaps}
          </p>
          <p className="text-xs text-ink-muted mt-0.5 font-mono">open gaps · {overdueCount} overdue</p>
        </li>
      </ul>

      <div className="mb-6 pb-4 border-b border-border">
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-6 gap-3">
          <div className="relative">
            <label htmlFor="tracker-search" className="sr-only">
              Search by client name
            </label>
            <Search className="w-4 h-4 text-ink-muted absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" aria-hidden="true" />
            <input
              id="tracker-search"
              type="search"
              placeholder="Search client name…"
              value={searchTerm}
              onChange={(e) => setSearchTerm(e.target.value)}
              className="input-field pl-9"
            />
          </div>

          <div>
            <label htmlFor="tracker-service" className="sr-only">
              Filter by service
            </label>
            <select id="tracker-service" value={serviceFilter} onChange={(e) => setServiceFilter(e.target.value)} className="input-field">
              <option value="all">All services</option>
              {services.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="tracker-value" className="sr-only">
              Filter by budget size
            </label>
            <select id="tracker-value" value={valueFilter} onChange={(e) => setValueFilter(e.target.value)} className="input-field">
              <option value="all">All budget sizes</option>
              <option value="under_25k">Under £25,000</option>
              <option value="25k_50k">£25,000 – £50,000</option>
              <option value="50k_100k">£50,000 – £100,000</option>
              <option value="over_100k">Over £100,000</option>
            </select>
          </div>

          <div>
            <label htmlFor="tracker-status" className="sr-only">
              Filter by status
            </label>
            <select id="tracker-status" value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)} className="input-field">
              <option value="all">All statuses</option>
              <option value="draft">Draft</option>
              <option value="submitted">Submitted</option>
              <option value="won">Won</option>
              <option value="lost">Lost</option>
              <option value="no decision">No decision</option>
            </select>
          </div>

          <div>
            <label htmlFor="tracker-outcome" className="sr-only">
              Filter by outcome
            </label>
            <select id="tracker-outcome" value={outcomeFilter} onChange={(e) => setOutcomeFilter(e.target.value)} className="input-field">
              <option value="all">All outcomes</option>
              <option value="pending">Outcome pending</option>
              <option value="won">Won</option>
              <option value="lost">Lost</option>
              <option value="no decision">No decision</option>
            </select>
          </div>

          <div>
            <label htmlFor="tracker-sort" className="sr-only">
              Sort proposals
            </label>
            <select id="tracker-sort" value={sortBy} onChange={(e) => setSortBy(e.target.value)} className="input-field">
              <option value="newest">Newest first</option>
              <option value="deadline">Soonest deadline</option>
              <option value="value">Highest value</option>
              <option value="client">Client A–Z</option>
            </select>
          </div>
        </div>
      </div>

      {loadError && (
        <div role="alert" className="mb-6 p-4 rounded-md bg-danger-soft border border-danger/40 text-sm font-semibold text-ink">
          {loadError}
        </div>
      )}

      <div className="bg-surface border border-border overflow-hidden" style={{ borderRadius: 'var(--radius-card)' }}>
        {/* Desktop table */}
        <ScrollRegion label="RFP responses" className="hidden md:block">
          <table className="w-full text-left text-sm">
            <caption className="sr-only">RFP responses</caption>
            <thead className="border-b border-border text-xs font-semibold text-ink-muted uppercase tracking-wider">
              <tr>
                <th scope="col" className="px-5 py-3">
                  Client & scope
                </th>
                <th scope="col" className="px-4 py-3">
                  Services
                </th>
                <th scope="col" className="px-4 py-3">
                  Budget
                </th>
                <th scope="col" className="px-4 py-3">
                  Deadline
                </th>
                <th scope="col" className="px-4 py-3">
                  Status
                </th>
                <th scope="col" className="px-4 py-3 text-left">
                  Gaps
                </th>
                <th scope="col" className="px-5 py-3 text-right">
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {loading ? (
                <tr>
                  <td colSpan={7} className="px-6 py-8 text-center text-ink-muted" role="status">
                    Loading RFPs…
                  </td>
                </tr>
              ) : filteredRFPs.length === 0 ? (
                <tr>
                  <td colSpan={7} className="px-6 py-12 text-center text-ink-muted">
                    <FileText className="w-7 h-7 mx-auto mb-2" aria-hidden="true" />
                    <p className="font-semibold text-ink">No RFPs found</p>
                    <p className="text-xs mt-1">Create a new RFP response or adjust your filters.</p>
                  </td>
                </tr>
              ) : (
                filteredRFPs.map((rfp) => (
                  <tr key={rfp.id} className="hover:bg-surface-raised/40 transition-colors">
                    <td className="px-5 py-3.5">
                      <a
                        href={`#/rfp/${rfp.id}`}
                        onClick={(e) => {
                          e.preventDefault();
                          onSelectRFP?.(rfp.id);
                        }}
                        className="font-semibold text-ink hover:text-accent block rounded"
                      >
                        {rfp.client_name}
                      </a>
                      <span className="text-xs text-ink-muted">
                        {rfp.sections_count || 0} section{(rfp.sections_count || 0) === 1 ? '' : 's'}
                        {rfp.bid_owner ? ` · ${rfp.bid_owner}` : ''}
                      </span>
                    </td>

                    <td className="px-4 py-3.5 max-w-xs">
                      <span className="text-xs text-ink-muted">
                        {Array.isArray(rfp.services) && rfp.services.length > 0
                          ? rfp.services.map((svc) => (typeof svc === 'object' ? svc.name : svc)).join(', ')
                          : '—'}
                      </span>
                    </td>

                    <td className="px-4 py-3.5">
                      <div className="flex flex-col items-start gap-0.5">
                        <span className="font-mono text-sm font-medium text-ink tabular-nums">{rfp.budget_type === 'unknown' ? 'TBD' : formatGBP(rfp.value)}</span>
                        {rfp.budget_type && rfp.budget_type !== 'fixed' && <BudgetTypeBadge type={rfp.budget_type} notes={rfp.budget_notes} />}
                      </div>
                    </td>

                    <td className="px-4 py-3.5">
                      <DeadlineBadge deadline={rfp.deadline} settled={OUTCOME_STATUSES.includes((rfp.status || '').toLowerCase())} />
                    </td>

                    <td className="px-4 py-3.5">
                      <StatusBadge status={rfp.status} />
                    </td>

                    <td className="px-4 py-3.5">
                      <OpenQuestionBadge count={rfp.open_questions_count || 0} />
                    </td>

                    <td className="px-5 py-3.5 text-right">
                      <button type="button" onClick={() => onSelectRFP?.(rfp.id)} className="inline-flex items-center gap-1 text-xs font-semibold text-ink-muted hover:text-accent transition-colors" aria-label={`Open ${rfp.client_name}`}>
                        <span>Open</span>
                        <ArrowUpRight className="w-3.5 h-3.5" aria-hidden="true" />
                      </button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </ScrollRegion>

        {/* Mobile stacked list */}
        <div className="md:hidden divide-y divide-border">
          {loading ? (
            <p className="px-4 py-8 text-center text-sm text-ink-muted" role="status">
              Loading RFPs…
            </p>
          ) : filteredRFPs.length === 0 ? (
            <div className="px-4 py-10 text-center text-ink-muted">
              <FileText className="w-7 h-7 mx-auto mb-2" aria-hidden="true" />
              <p className="font-semibold text-ink text-sm">No RFPs found</p>
              <p className="text-xs mt-1">Create a new RFP response or adjust your filters.</p>
            </div>
          ) : (
            filteredRFPs.map((rfp) => (
              <div key={rfp.id} className="p-4 space-y-2">
                <div className="flex items-start justify-between gap-3">
                  <a
                    href={`#/rfp/${rfp.id}`}
                    onClick={(e) => {
                      e.preventDefault();
                      onSelectRFP?.(rfp.id);
                    }}
                    className="font-semibold text-sm text-ink hover:text-accent"
                  >
                    {rfp.client_name}
                  </a>
                  <span className="font-mono text-sm font-medium text-ink tabular-nums flex-shrink-0">
                    {rfp.budget_type === 'unknown' ? 'TBD' : formatGBP(rfp.value)}
                  </span>
                </div>
                {Array.isArray(rfp.services) && rfp.services.length > 0 && (
                  <p className="text-xs text-ink-muted">
                    {rfp.services.map((svc) => (typeof svc === 'object' ? svc.name : svc)).join(', ')}
                  </p>
                )}
                <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                  <div className="flex flex-wrap items-center gap-3">
                    <StatusBadge status={rfp.status} />
                    <OpenQuestionBadge count={rfp.open_questions_count || 0} />
                    <DeadlineBadge deadline={rfp.deadline} settled={OUTCOME_STATUSES.includes((rfp.status || '').toLowerCase())} />
                  </div>
                  <button type="button" onClick={() => onSelectRFP?.(rfp.id)} className="inline-flex items-center gap-1 text-xs font-semibold text-accent" aria-label={`Open ${rfp.client_name}`}>
                    <span>Open</span>
                    <ArrowUpRight className="w-3.5 h-3.5" aria-hidden="true" />
                  </button>
                </div>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
