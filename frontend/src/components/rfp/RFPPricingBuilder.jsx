import React, { useState, useEffect, useCallback } from 'react';
import { FileCheck, Plus, RefreshCw, RotateCcw, Trash2 } from 'lucide-react';
import ScrollRegion from '../ScrollRegion';
import { api } from '../../services/api';
import { useToast } from '../Toast';

const DISCOUNT_REASONS = [
  '',
  'Repeat client',
  'Registered charity / NFP',
  'Strategic / showcase win',
  'Multi-service bundle',
  'Custom',
];

function money(val) {
  return `£${Number(val || 0).toLocaleString('en-GB', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

export default function RFPPricingBuilder({ rfpId, canEdit = true, rfpValue = null, onSyncBidValue, onApplied, onChanged }) {
  const toast = useToast();
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);

  const [newLine, setNewLine] = useState({
    description: '',
    unit: 'day rate',
    master_amount: '',
    quantity: '1',
    discount_reason: '',
  });

  const [bidSettings, setBidSettings] = useState({
    discount_type: 'none',
    discount_value: '0',
    discount_reason: '',
    discount_internal_note: '',
    vat_mode: 'ex_vat',
  });

  const marginRedacted = Boolean(data?.margin_redacted);

  const hydrate = useCallback((res) => {
    setData(res);
    setBidSettings({
      discount_type: res.discount_type || 'none',
      discount_value: String(res.discount_value ?? 0),
      discount_reason: res.discount_reason || '',
      discount_internal_note: res.discount_internal_note || '',
      vat_mode: res.vat_mode || 'ex_vat',
    });
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.getRFPPricing(rfpId);
      hydrate(res);
    } catch (err) {
      toast.error(err.message || 'Could not load RFP pricing builder.');
    } finally {
      setLoading(false);
    }
  }, [rfpId, hydrate]);

  useEffect(() => {
    load();
  }, [load]);

  async function handleUpdateLine(lineId, patch) {
    setBusy(true);
    try {
      const res = await api.updateRFPPriceLine(rfpId, lineId, patch);
      hydrate(res);
      await onChanged?.();
    } catch (err) {
      toast.error(err.message || 'Failed to update line item.');
    } finally {
      setBusy(false);
    }
  }

  async function handleDeleteLine(lineId) {
    setBusy(true);
    try {
      const res = await api.deleteRFPPriceLine(rfpId, lineId);
      hydrate(res);
      await onChanged?.();
    } catch (err) {
      toast.error(err.message || 'Failed to remove line item.');
    } finally {
      setBusy(false);
    }
  }

  async function handleAddLine(e) {
    e.preventDefault();
    if (!newLine.description.trim() || newLine.master_amount === '') return;
    setBusy(true);
    try {
      const res = await api.addRFPPriceLine(rfpId, {
        description: newLine.description.trim(),
        unit: newLine.unit,
        master_amount: parseFloat(newLine.master_amount) || 0,
        quantity: parseFloat(newLine.quantity) || 1,
        discount_reason: newLine.discount_reason,
      });
      hydrate(res);
      setNewLine({ description: '', unit: 'day rate', master_amount: '', quantity: '1', discount_reason: '' });
      await onChanged?.();
      toast.success('Custom line item added to this bid only.');
    } catch (err) {
      toast.error(err.message || 'Failed to add line item.');
    } finally {
      setBusy(false);
    }
  }

  async function handleSaveSettings(e) {
    e.preventDefault();
    setBusy(true);
    try {
      const settingsPayload = {
        discount_type: bidSettings.discount_type,
        discount_value: parseFloat(bidSettings.discount_value) || 0,
        discount_reason: bidSettings.discount_reason,
        vat_mode: bidSettings.vat_mode,
      };
      // A redacted note arrives blank; sending it back would overwrite the real one.
      if (!marginRedacted) settingsPayload.discount_internal_note = bidSettings.discount_internal_note;
      const res = await api.updateRFPPricingSettings(rfpId, settingsPayload);
      hydrate(res);
      await onChanged?.();
      toast.success('Bid discount and VAT settings saved.');
    } catch (err) {
      toast.error(err.message || 'Failed to save pricing settings.');
    } finally {
      setBusy(false);
    }
  }

  async function handleSyncMaster() {
    setBusy(true);
    try {
      const res = await api.syncRFPPricingMaster(rfpId);
      hydrate(res);
      if (res.inserted) await onChanged?.();
      toast.success(res.inserted ? `Added ${res.inserted} new item(s) from master rate card.` : 'Already synced with master rate card.');
    } catch (err) {
      toast.error(err.message || 'Sync failed.');
    } finally {
      setBusy(false);
    }
  }

  async function handleApplyToSection() {
    setBusy(true);
    try {
      const res = await api.applyRFPPricingToSection(rfpId);
      toast.success('Exact commercial table inserted into the Pricing section (internal notes excluded).');
      onApplied?.(res);
    } catch (err) {
      toast.error(err.message || 'Failed to apply pricing schedule.');
    } finally {
      setBusy(false);
    }
  }

  if (loading || !data) {
    return <p className="py-10 text-sm text-ink-muted" role="status">Loading commercial pricing builder…</p>;
  }

  const t = data.totals;

  return (
    <div className="space-y-8">
      {/* Deterministic summary strip */}
      <ul className={`grid grid-cols-2 ${t.has_cost_data ? 'lg:grid-cols-6' : 'lg:grid-cols-5'} border-y border-border sm:divide-x divide-border list-none p-0 m-0`} aria-label="Commercial quote totals">
        <li className="py-4 pr-4 sm:px-4 sm:first:pl-0">
          <p className="field-label mb-0">Master subtotal</p>
          <p className="text-lg font-bold font-mono text-ink mt-1 tabular-nums">{money(t.master_subtotal)}</p>
        </li>
        <li className="py-4 sm:px-4">
          <p className="field-label mb-0">Effective discount</p>
          <p className={`text-lg font-bold font-mono mt-1 tabular-nums ${t.needs_approval ? 'text-warning' : 'text-ink'}`}>
            {t.effective_discount_pct > 0 ? `−${t.effective_discount_pct.toFixed(1)}%` : '0%'}
          </p>
        </li>
        <li className="py-4 pr-4 sm:px-4">
          <p className="field-label mb-0">Net (ex-VAT)</p>
          <p className="text-lg font-bold font-mono text-ink mt-1 tabular-nums">{money(t.net_ex_vat)}</p>
        </li>
        <li className="py-4 sm:px-4">
          <p className="field-label mb-0">VAT</p>
          <p className="text-lg font-bold font-mono text-ink mt-1 tabular-nums">{money(t.vat_amount)}</p>
        </li>
        <li className="py-4 sm:px-4 sm:last:pr-0">
          <p className="field-label mb-0">Total</p>
          <p className="text-lg font-bold font-mono text-accent mt-1 tabular-nums">{money(t.total_inc_vat)}</p>
        </li>
        {t.has_cost_data && (
          <li className="py-4 sm:px-4 sm:last:pr-0">
            <p className="field-label mb-0">{t.margin_complete === false ? 'Partial margin' : 'Gross margin'}</p>
            <p className={`text-lg font-bold font-mono mt-1 tabular-nums ${(t.gross_margin_pct ?? 0) < 25 ? 'text-warning' : 'text-success'}`}>
              {t.gross_margin_pct != null ? `${t.gross_margin_pct}%` : '—'}
            </p>
            <p className="text-xs text-ink-muted font-mono">
              {t.margin_complete === false
                ? `${t.costed_lines_count}/${t.included_lines_count} lines costed`
                : `${money(t.gross_margin_gbp)} internal`}
            </p>
          </li>
        )}
      </ul>

      {t.has_mixed_units && (
        <p className="text-xs font-mono text-ink-muted -mt-5">
          Fee structure (pre-bid-discount):{' '}
          {t.one_off_net > 0 ? `One-off fixed ${money(t.one_off_net)}` : ''}
          {t.one_off_net > 0 && (t.day_rate_net > 0 || t.monthly_retainer_net > 0) ? ' · ' : ''}
          {t.day_rate_net > 0 ? `Day-rate estimate ${money(t.day_rate_net)}` : ''}
          {t.day_rate_net > 0 && t.monthly_retainer_net > 0 ? ' · ' : ''}
          {t.monthly_retainer_net > 0 ? `Monthly retainer ${money(t.monthly_retainer_net)}/mo` : ''}
        </p>
      )}

      {(t.needs_approval || t.below_margin_floor || t.high_value_approval) && (
        <div className="border-l-2 border-warning pl-3.5 py-1.5 text-sm text-ink space-y-1">
          {t.needs_approval && (
            <p>
              <strong>Discount approval recommended:</strong> this bid is {t.effective_discount_pct.toFixed(1)}% below the master rate card (threshold {t.approval_threshold_pct}%).
            </p>
          )}
          {t.below_margin_floor && (
            <p>
              <strong>Margin floor warning:</strong> gross margin ({t.gross_margin_pct}%) is below the 25% target floor.
            </p>
          )}
          {t.high_value_approval && (
            <p>
              <strong>High-value commercial sign-off:</strong> net quote ({money(t.net_ex_vat)}) is at or above £50,000.00.
            </p>
          )}
        </div>
      )}

      {canEdit && onSyncBidValue && t.net_ex_vat > 0 && Number(rfpValue || 0) !== Number(t.net_ex_vat) && (
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs border-l-2 border-accent pl-3.5 py-1">
          <span className="text-ink-muted">
            Tracker / CRM bid value ({money(rfpValue)}) differs from Pricing Builder net ({money(t.net_ex_vat)}).
          </span>
          <button type="button" onClick={() => onSyncBidValue(t.net_ex_vat)} className="font-semibold text-accent underline underline-offset-2">
            Update bid value to {money(t.net_ex_vat)}
          </button>
        </div>
      )}

      {/* Line items table */}
      <section className="space-y-4" aria-labelledby="bid-lines-heading">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pb-3 border-b border-border">
          <div>
            <h2 id="bid-lines-heading" className="text-lg font-bold text-ink">
              Case-by-case pricing adjustments
            </h2>
            <p className="help-text mt-0.5">
              Override day rates, quantities, or apply repeat-client / charity discounts for this proposal only. The master rate card is never modified.
            </p>
          </div>
          {canEdit && (
            <div className="flex items-center gap-2 flex-shrink-0">
              <button type="button" onClick={handleSyncMaster} disabled={busy} className="btn-secondary text-xs">
                <RefreshCw className="w-3.5 h-3.5" aria-hidden="true" />
                <span>Sync master</span>
              </button>
              <button type="button" onClick={handleApplyToSection} disabled={busy} className="btn-primary text-xs">
                <FileCheck className="w-3.5 h-3.5" aria-hidden="true" />
                <span>Insert into Pricing section</span>
              </button>
            </div>
          )}
        </div>

        {data.lines.length === 0 ? (
          <div className="py-6 flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-y border-border">
            <p className="text-sm text-ink-muted">
              No pricing lines loaded yet.
              {data.master_candidates_count > 0
                ? ` ${data.master_candidates_count} master rate item${data.master_candidates_count === 1 ? '' : 's'} available from linked services.`
                : ' Link services to this RFP or add a custom line below.'}
            </p>
            {canEdit && data.master_candidates_count > 0 && (
              <button type="button" onClick={handleSyncMaster} disabled={busy} className="btn-secondary text-xs flex-shrink-0">
                <RefreshCw className="w-3.5 h-3.5" aria-hidden="true" />
                <span>Load {data.master_candidates_count} master rate{data.master_candidates_count === 1 ? '' : 's'}</span>
              </button>
            )}
          </div>
        ) : (
          <ScrollRegion label="Bid pricing lines" className="bg-surface border border-border rounded-lg">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-border text-ink-muted uppercase tracking-wider">
                <tr>
                  <th scope="col" className="px-3 py-3">Use</th>
                  <th scope="col" className="px-3 py-3">Item</th>
                  <th scope="col" className="px-3 py-3">Master</th>
                  <th scope="col" className="px-3 py-3">Override rate (£)</th>
                  <th scope="col" className="px-3 py-3">Cost (£)</th>
                  <th scope="col" className="px-3 py-3">Qty</th>
                  <th scope="col" className="px-3 py-3">Disc %</th>
                  <th scope="col" className="px-3 py-3">VAT</th>
                  <th scope="col" className="px-3 py-3 text-right">Line total</th>
                  {canEdit && <th scope="col" className="px-3 py-3"><span className="sr-only">Actions</span></th>}
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {data.lines.map((ln) => {
                  const hasOverride = ln.override_amount !== null && ln.override_amount !== undefined;
                  return (
                    <tr key={ln.id} className={ln.included ? '' : 'opacity-50'}>
                      <td className="px-3 py-3">
                        <input
                          type="checkbox"
                          aria-label={`Include ${ln.description}`}
                          disabled={!canEdit || busy}
                          checked={ln.included}
                          onChange={(e) => handleUpdateLine(ln.id, { included: e.target.checked })}
                          className="rounded border-border-strong text-accent focus:ring-accent"
                        />
                      </td>
                      <td className="px-3 py-3 min-w-[200px]">
                        <p className="font-semibold text-ink">{ln.description}</p>
                        <p className="text-ink-muted font-mono">{ln.unit}</p>
                      </td>
                      <td className="px-3 py-3 font-mono text-ink-muted whitespace-nowrap">
                        {money(ln.master_amount)}
                      </td>
                      <td className="px-3 py-3">
                        <div className="flex items-center gap-1.5">
                          <input
                            type="number"
                            min="0"
                            step="0.01"
                            disabled={!canEdit}
                            aria-label={`Override rate for ${ln.description}`}
                            defaultValue={hasOverride ? ln.override_amount : ''}
                            key={`ov-${ln.id}-${ln.override_amount}`}
                            placeholder={String(ln.master_amount)}
                            onBlur={(e) => {
                              const raw = e.target.value.trim();
                              if (raw === '' && hasOverride) handleUpdateLine(ln.id, { clear_override: true });
                              else if (raw !== '' && parseFloat(raw) !== ln.override_amount) handleUpdateLine(ln.id, { override_amount: parseFloat(raw) });
                            }}
                            className="input-field font-mono text-xs py-1 w-24"
                          />
                          {canEdit && hasOverride && (
                            <button type="button" onClick={() => handleUpdateLine(ln.id, { clear_override: true })} className="btn-icon p-1" title="Revert to master rate" aria-label="Revert to master rate">
                              <RotateCcw className="w-3 h-3" aria-hidden="true" />
                            </button>
                          )}
                        </div>
                        {hasOverride && ln.delta_vs_master !== 0 && (
                          <p className={`text-xs font-mono mt-0.5 ${ln.delta_vs_master < 0 ? 'text-warning' : 'text-ink-muted'}`}>
                            {ln.delta_vs_master < 0 ? `−${money(Math.abs(ln.delta_vs_master))}` : `+${money(ln.delta_vs_master)}`} vs master
                          </p>
                        )}
                      </td>
                      <td className="px-3 py-3">
                        <input
                          type="number"
                          min="0"
                          step="0.01"
                          disabled={!canEdit || marginRedacted}
                          aria-label={`Internal cost rate for ${ln.description}`}
                          title={marginRedacted ? 'Internal cost rates are restricted by your administrator' : 'Internal unit cost — never exported'}
                          defaultValue={ln.cost_rate !== null && ln.cost_rate !== undefined ? ln.cost_rate : ''}
                          key={`cost-${ln.id}-${ln.cost_rate}`}
                          placeholder="—"
                          onBlur={(e) => {
                            const raw = e.target.value.trim();
                            if (raw === '' && ln.cost_rate != null) handleUpdateLine(ln.id, { clear_cost_rate: true });
                            else if (raw !== '' && parseFloat(raw) !== ln.cost_rate) handleUpdateLine(ln.id, { cost_rate: parseFloat(raw) });
                          }}
                          className="input-field font-mono text-xs py-1 w-20"
                        />
                      </td>
                      <td className="px-3 py-3">
                        <input
                          type="number"
                          min="0.25"
                          step="0.25"
                          disabled={!canEdit}
                          aria-label={`Quantity for ${ln.description}`}
                          defaultValue={ln.quantity}
                          key={`q-${ln.id}-${ln.quantity}`}
                          onBlur={(e) => {
                            const val = parseFloat(e.target.value);
                            if (val > 0 && val !== ln.quantity) handleUpdateLine(ln.id, { quantity: val });
                          }}
                          className="input-field font-mono text-xs py-1 w-20"
                        />
                      </td>
                      <td className="px-3 py-3">
                        <input
                          type="number"
                          min="0"
                          max="100"
                          step="1"
                          disabled={!canEdit}
                          aria-label={`Line discount percent for ${ln.description}`}
                          defaultValue={ln.line_discount_pct}
                          key={`d-${ln.id}-${ln.line_discount_pct}`}
                          onBlur={(e) => {
                            const val = parseFloat(e.target.value);
                            if (!isNaN(val) && val >= 0 && val <= 100 && val !== ln.line_discount_pct) handleUpdateLine(ln.id, { line_discount_pct: val });
                          }}
                          className="input-field font-mono text-xs py-1 w-16"
                        />
                      </td>
                      <td className="px-3 py-3">
                        <select
                          aria-label={`VAT rate for ${ln.description}`}
                          disabled={!canEdit || busy}
                          value={ln.vat_rate || ''}
                          onChange={(e) => handleUpdateLine(ln.id, { vat_rate: e.target.value })}
                          className="input-field text-xs py-1 w-24"
                        >
                          <option value="">Default</option>
                          <option value="standard_20">20%</option>
                          <option value="zero_0">0%</option>
                          <option value="exempt">Exempt</option>
                        </select>
                      </td>
                      <td className="px-3 py-3 text-right font-mono font-semibold text-ink whitespace-nowrap">
                        {money(ln.line_net)}
                      </td>
                      {canEdit && (
                        <td className="px-3 py-3 text-right">
                          <button type="button" onClick={() => handleDeleteLine(ln.id)} className="btn-icon p-1 hover:text-danger" aria-label={`Remove ${ln.description}`}>
                            <Trash2 className="w-3.5 h-3.5" aria-hidden="true" />
                          </button>
                        </td>
                      )}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </ScrollRegion>
        )}

        {canEdit && (
          <form onSubmit={handleAddLine} className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-6 gap-2 pt-2">
            <input type="text" aria-label="Custom line item description" placeholder="Custom line item description" value={newLine.description} onChange={(e) => setNewLine({ ...newLine, description: e.target.value })} className="input-field text-xs lg:col-span-2" />
            <select aria-label="Custom line item unit" value={newLine.unit} onChange={(e) => setNewLine({ ...newLine, unit: e.target.value })} className="input-field text-xs">
              <option value="day rate">day rate</option>
              <option value="fixed">fixed</option>
              <option value="monthly retainer">monthly retainer</option>
            </select>
            <input type="number" min="0" step="0.01" aria-label="Custom line item rate" placeholder="Rate (£)" value={newLine.master_amount} onChange={(e) => setNewLine({ ...newLine, master_amount: e.target.value })} className="input-field text-xs font-mono" />
            <input type="number" min="0.25" step="0.25" aria-label="Custom line item quantity" placeholder="Qty" value={newLine.quantity} onChange={(e) => setNewLine({ ...newLine, quantity: e.target.value })} className="input-field text-xs font-mono" />
            <button type="submit" disabled={busy || !newLine.description.trim()} className="btn-secondary text-xs">
              <Plus className="w-3.5 h-3.5" aria-hidden="true" />
              <span>Add line</span>
            </button>
          </form>
        )}
      </section>

      {/* Whole-bid discount & VAT */}
      <form onSubmit={handleSaveSettings} className="card space-y-4">
        <div className="pb-3 border-b border-border">
          <h3 className="text-base font-bold text-ink">Whole-bid discount &amp; VAT</h3>
          <p className="help-text mt-0.5">Apply a repeat-client, charity, or bundle discount with an internal note (internal notes are never exported).</p>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          <div>
            <label htmlFor="bid-disc-type" className="field-label">Discount type</label>
            <select id="bid-disc-type" disabled={!canEdit} value={bidSettings.discount_type} onChange={(e) => setBidSettings({ ...bidSettings, discount_type: e.target.value })} className="input-field">
              <option value="none">No whole-bid discount</option>
              <option value="percent">Percentage (%)</option>
              <option value="fixed">Fixed amount (£)</option>
            </select>
          </div>
          <div>
            <label htmlFor="bid-disc-val" className="field-label">Discount value</label>
            <input id="bid-disc-val" type="number" min="0" step="0.01" disabled={!canEdit || bidSettings.discount_type === 'none'} value={bidSettings.discount_value} onChange={(e) => setBidSettings({ ...bidSettings, discount_value: e.target.value })} className="input-field font-mono" />
          </div>
          <div>
            <label htmlFor="bid-disc-reason" className="field-label">Reason (shown on quote)</label>
            <select id="bid-disc-reason" disabled={!canEdit} value={bidSettings.discount_reason} onChange={(e) => setBidSettings({ ...bidSettings, discount_reason: e.target.value })} className="input-field">
              {DISCOUNT_REASONS.map((r) => (
                <option key={r} value={r}>{r || '— Select reason —'}</option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="bid-vat-mode" className="field-label">VAT treatment</label>
            <select id="bid-vat-mode" disabled={!canEdit} value={bidSettings.vat_mode} onChange={(e) => setBidSettings({ ...bidSettings, vat_mode: e.target.value })} className="input-field">
              <option value="ex_vat">Quoted ex-VAT</option>
              <option value="uk_20">Add 20% UK VAT</option>
              <option value="exempt">VAT exempt</option>
            </select>
          </div>
        </div>

        {!marginRedacted && (
        <div>
          <label htmlFor="bid-disc-note" className="field-label">Internal justification note (never exported)</label>
          <textarea
            id="bid-disc-note"
            rows={2}
            disabled={!canEdit}
            value={bidSettings.discount_internal_note}
            onChange={(e) => setBidSettings({ ...bidSettings, discount_internal_note: e.target.value })}
            placeholder="e.g. Repeat client from 2024 build — MD agreed 12% discount to retain relationship."
            className="input-field"
          />
        </div>
        )}

        {canEdit && (
          <div className="flex justify-end">
            <button type="submit" disabled={busy} className="btn-primary text-xs">
              Save discount &amp; VAT
            </button>
          </div>
        )}
      </form>
    </div>
  );
}
