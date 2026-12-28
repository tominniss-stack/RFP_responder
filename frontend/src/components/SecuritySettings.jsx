import React, { useState, useEffect, useCallback } from 'react';
import { Shield, UserPlus, Trash2, RefreshCw, KeyRound, Copy } from 'lucide-react';
import { api } from '../services/api';
import { useToast } from './Toast';
import { useConfirm } from './ConfirmDialog';
import ScrollRegion from './ScrollRegion';
import Modal from './Modal';
import { copyText } from '../utils/ui';

const PROVIDER_SETUP_GUIDE = [
  {
    id: 'local',
    name: 'Local authentication',
    env: 'AUTH_MODE=local',
    notes: 'Built-in email/password with salted scrypt hashing, HttpOnly SameSite=Lax sessions, first-admin bootstrap, and brute-force rate limiting.',
  },
  {
    id: 'clerk',
    name: 'Clerk',
    env: 'AUTH_MODE=clerk · CLERK_ISSUER=https://…',
    notes: 'RS256 JWT verification via Clerk JWKS endpoint. Set CLERK_ORG_ID to admit only your organisation and honour its admin / member roles.',
  },
  {
    id: 'auth0',
    name: 'Auth0',
    env: 'AUTH_MODE=auth0 · AUTH0_DOMAIN=… · AUTH0_AUDIENCE=…',
    notes: 'Standard OIDC / OAuth 2.0 JWT verification against Auth0 JWKS with audience validation and role claim mapping.',
  },
  {
    id: 'okta',
    name: 'Okta (OIDC / SAML 2.0)',
    env: 'AUTH_MODE=okta · OKTA_ISSUER=https://…/oauth2/default',
    notes: 'OIDC JWKS verification with groups-to-RBAC mapping. Terminate SAML 2.0 via Okta OIDC bridge or ACS adapter.',
  },
];

export default function SecuritySettings({ authStatus }) {
  const toast = useToast();
  const confirm = useConfirm();
  const [users, setUsers] = useState([]);
  const [auditEntries, setAuditEntries] = useState([]);
  const [crmProviders, setCrmProviders] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const [newEmail, setNewEmail] = useState('');
  const [newName, setNewName] = useState('');
  const [newRole, setNewRole] = useState('editor');
  const [newPassword, setNewPassword] = useState('');
  const [creating, setCreating] = useState(false);
  const [resetLink, setResetLink] = useState(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [u, logs, crm] = await Promise.all([
        api.getUsers().catch(() => []),
        api.getAuditLog(50).catch(() => []),
        api.getCRMProviders().catch(() => ({ providers: [] })),
      ]);
      setUsers(Array.isArray(u) ? u : []);
      setAuditEntries(Array.isArray(logs) ? logs : []);
      setCrmProviders(Array.isArray(crm?.providers) ? crm.providers : []);
    } catch (err) {
      setError(err.message || 'Could not load security records.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadData();
  }, [loadData]);

  async function handleCreateUser(e) {
    e.preventDefault();
    setCreating(true);
    try {
      await api.createUser({
        email: newEmail,
        full_name: newName,
        role: newRole,
        password: newPassword || undefined,
      });
      setNewEmail('');
      setNewName('');
      setNewPassword('');
      toast.success('User account created.');
      loadData();
    } catch (err) {
      toast.error(err.message || 'Could not create user.');
    } finally {
      setCreating(false);
    }
  }

  async function handleDeleteUser(userId, email) {
    const ok = await confirm({
      title: `Remove ${email}?`,
      message: 'They will be signed out and can no longer open this workspace. Their past comments and changes stay in the records.',
      confirmLabel: 'Remove user',
      danger: true,
    });
    if (!ok) return;
    try {
      await api.deleteUser(userId);
      toast.success(`Removed ${email}.`);
      loadData();
    } catch (err) {
      toast.error(err.message || 'Could not remove user.');
    }
  }

  async function handleResetPassword(userId) {
    try {
      const { email, token } = await api.createPasswordResetLink(userId);
      setResetLink({ email, url: `${window.location.origin}${window.location.pathname}#/reset/${token}` });
    } catch (err) {
      toast.error(err.message || 'Could not create a reset link.');
    }
  }

  async function handleCopyLink() {
    if (await copyText(resetLink.url)) toast.success('Link copied.');
    else toast.error('Could not copy. Select the link and copy it yourself.');
  }

  const activeMode = authStatus?.auth_mode || 'disabled';
  const encOn = Boolean(authStatus?.encryption_enabled);

  return (
    <div className="max-w-4xl space-y-10">
      {/* Active Security Posture */}
      <section aria-labelledby="security-status-heading">
        <div className="flex items-center gap-2 pb-3 border-b border-border">
          <Shield className="w-5 h-5 text-accent" aria-hidden="true" />
          <h2 id="security-status-heading" className="text-lg font-bold text-ink">
            Security &amp; access control
          </h2>
        </div>

        <dl className="grid grid-cols-1 sm:grid-cols-3 border-b border-border divide-y sm:divide-y-0 sm:divide-x divide-border">
          <div className="py-4 sm:pr-4">
            <dt className="field-label">Active auth mode</dt>
            <dd className="text-sm font-semibold text-ink mt-1">{authStatus?.provider_label || 'Disabled (single-operator local)'}</dd>
          </div>
          <div className="py-4 sm:px-4">
            <dt className="field-label">Secret encryption at rest</dt>
            <dd className="text-sm font-semibold mt-1 inline-flex items-center gap-2 text-ink">
              <span className={`w-1.5 h-1.5 rounded-sm flex-shrink-0 ${encOn ? 'bg-success' : 'bg-warning'}`} aria-hidden="true" />
              <span>{encOn ? 'Enabled (Fernet AES/HMAC)' : 'Unset — set ENCRYPTION_KEY'}</span>
            </dd>
          </div>
          <div className="py-4 sm:pl-4">
            <dt className="field-label">RBAC enforcement</dt>
            <dd className="text-sm font-semibold text-ink mt-1">
              {activeMode === 'disabled' ? 'Bypassed (local demo)' : 'Active (admin / brand_lead / editor / viewer)'}
            </dd>
          </div>
        </dl>

        <div className="mt-5">
          <p className="field-label mb-2">Supported identity providers</p>
          <ul className="divide-y divide-border list-none p-0 m-0">
            {PROVIDER_SETUP_GUIDE.map((p) => {
              const isCurrent = p.id === activeMode;
              return (
                <li key={p.id} className="py-3 flex flex-col sm:flex-row sm:items-baseline justify-between gap-2">
                  <div className="min-w-0">
                    <p className="text-sm font-semibold text-ink">
                      {p.name}
                      {isCurrent && <span className="ml-2 text-xs font-mono text-accent">Active</span>}
                    </p>
                    <p className="help-text mt-0.5">{p.notes}</p>
                  </div>
                  <code className="text-xs font-mono text-ink-muted flex-shrink-0">{p.env}</code>
                </li>
              );
            })}
          </ul>
        </div>
      </section>

      {error && (
        <p role="alert" className="border-l-2 border-danger pl-3 py-1 text-xs font-semibold text-danger">
          {error}
        </p>
      )}

      {/* User & Role Management */}
      <section aria-labelledby="users-heading">
        <div className="pb-3 border-b border-border mb-4">
          <h2 id="users-heading" className="text-lg font-bold text-ink">
            Users &amp; roles
          </h2>
          <p className="help-text mt-0.5">
            4-tier RBAC: <code className="font-mono">admin</code> (keys/SSO), <code className="font-mono">brand_lead</code> (branding/KB/master rates), <code className="font-mono">editor</code> (bids &amp; discounts), <code className="font-mono">viewer</code> (review comments &amp; final approval).
          </p>
        </div>

        <form onSubmit={handleCreateUser} className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3 pb-5 border-b border-border items-end">
          <div>
            <label htmlFor="new-user-email" className="field-label">Email</label>
            <input id="new-user-email" type="email" required autoComplete="off" placeholder="colleague@company.com" value={newEmail} onChange={(e) => setNewEmail(e.target.value)} className="input-field" />
          </div>
          <div>
            <label htmlFor="new-user-name" className="field-label">Full name</label>
            <input id="new-user-name" type="text" autoComplete="off" value={newName} onChange={(e) => setNewName(e.target.value)} className="input-field" />
          </div>
          <div>
            <label htmlFor="new-user-role" className="field-label">Role</label>
            <select id="new-user-role" value={newRole} onChange={(e) => setNewRole(e.target.value)} className="input-field">
              <option value="admin">Admin (IT / Ops)</option>
              <option value="brand_lead">Brand / Commercial Lead</option>
              <option value="editor">Editor (Bid Writer)</option>
              <option value="viewer">Reviewer (Comment &amp; Approve)</option>
            </select>
          </div>
          <div>
            <label htmlFor="new-user-password" className="field-label">Initial password</label>
            <input id="new-user-password" type="password" minLength={8} required={activeMode === 'local'} autoComplete="new-password" placeholder="8 or more characters" value={newPassword} onChange={(e) => setNewPassword(e.target.value)} className="input-field" />
          </div>
          <button type="submit" disabled={creating} className="btn-primary text-xs">
            <UserPlus className="w-3.5 h-3.5" aria-hidden="true" />
            <span>{creating ? 'Adding…' : 'Add user'}</span>
          </button>
        </form>

        {loading ? (
          <p className="py-6 text-sm text-ink-muted" role="status">Loading users…</p>
        ) : users.length === 0 ? (
          <p className="py-6 text-sm text-ink-muted">No user accounts created yet. Add one above or switch <code className="font-mono">AUTH_MODE=local</code> to run first-admin bootstrap.</p>
        ) : (
          <ul className="divide-y divide-border list-none p-0 m-0">
            {users.map((u) => (
              <li key={u.id} className="py-3 flex items-center justify-between gap-4 text-sm">
                <div className="min-w-0">
                  <p className="font-semibold text-ink truncate">{u.full_name || u.email}</p>
                  <p className="text-xs text-ink-muted truncate">{u.email} · {u.provider}</p>
                </div>
                <div className="flex items-center gap-4 flex-shrink-0">
                  <span className="text-xs font-mono text-ink-muted capitalize">{u.role}</span>
                  {activeMode === 'local' && u.id !== authStatus?.user?.id && (
                    <button
                      type="button"
                      onClick={() => handleResetPassword(u.id)}
                      className="btn-icon"
                      aria-label={`Reset password for ${u.email}`}
                      title="Reset password"
                    >
                      <KeyRound className="w-4 h-4" aria-hidden="true" />
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => handleDeleteUser(u.id, u.email)}
                    className="btn-icon hover:text-danger"
                    aria-label={`Remove ${u.email}`}
                  >
                    <Trash2 className="w-4 h-4" aria-hidden="true" />
                  </button>
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>

      <Modal
        open={Boolean(resetLink)}
        onClose={() => setResetLink(null)}
        title="Password reset link"
        description={`Send this link privately to ${resetLink?.email}.`}
        footer={
          <>
            <button type="button" onClick={() => setResetLink(null)} className="btn-secondary">Done</button>
            <button type="button" onClick={handleCopyLink} className="btn-primary">
              <Copy className="w-4 h-4" aria-hidden="true" />
              <span>Copy link</span>
            </button>
          </>
        }
      >
        <label htmlFor="reset-link" className="field-label">Link</label>
        <input id="reset-link" type="text" readOnly value={resetLink?.url || ''} onFocus={(e) => e.target.select()} className="input-field font-mono text-xs" />
        <p className="help-text mt-3">
          Anyone who has it can choose a new password for this account. It works once, within 24 hours, and is not shown again.
          Their current password keeps working until then.
        </p>
      </Modal>

      {/* CRM Integrations Status (Read-Only) */}
      {crmProviders.length > 0 && (
        <section aria-labelledby="crm-providers-heading">
          <div className="pb-3 border-b border-border mb-2">
            <h2 id="crm-providers-heading" className="text-lg font-bold text-ink">
              CRM integrations
            </h2>
            <p className="help-text mt-0.5">
              Read-only CRM lookup (<code className="font-mono">GET</code> only) for HubSpot, Salesforce, Pipedrive, and Zoho CRM — never creates, edits, or deletes CRM data. Unconfigured adapters return dry-run previews.
            </p>
          </div>
          <ul className="divide-y divide-border list-none p-0 m-0">
            {crmProviders.map((p) => (
              <li key={p.id} className="py-3 flex flex-col sm:flex-row sm:items-baseline justify-between gap-2 text-xs">
                <div className="flex items-center gap-2">
                  <span className={`w-1.5 h-1.5 rounded-sm flex-shrink-0 ${p.configured ? 'bg-success' : 'bg-ink-muted'}`} aria-hidden="true" />
                  <span className="font-semibold text-ink text-sm">{p.label}</span>
                  <span className="font-mono text-ink-muted uppercase">{p.configured ? 'Live' : 'Dry-run'}</span>
                </div>
                <code className="font-mono text-ink-muted">{(p.env_vars || []).join(' · ')}</code>
              </li>
            ))}
          </ul>
        </section>
      )}

      {/* Append-Only Audit Log */}
      <section aria-labelledby="audit-heading">
        <div className="flex items-center justify-between pb-3 border-b border-border mb-2">
          <div>
            <h2 id="audit-heading" className="text-lg font-bold text-ink">
              Audit log
            </h2>
            <p className="help-text mt-0.5">Append-only trail of settings updates, bundle imports, logins, and user changes.</p>
          </div>
          <button type="button" onClick={loadData} className="btn-ghost text-xs">
            <RefreshCw className="w-3.5 h-3.5" aria-hidden="true" />
            <span>Refresh</span>
          </button>
        </div>

        {auditEntries.length === 0 ? (
          <p className="py-6 text-sm text-ink-muted">No audit events recorded yet.</p>
        ) : (
          <ScrollRegion label="Audit log entries">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-border text-ink-muted uppercase tracking-wider">
                <tr>
                  <th scope="col" className="py-2.5 pr-4">When</th>
                  <th scope="col" className="py-2.5 pr-4">Actor</th>
                  <th scope="col" className="py-2.5 pr-4">Action</th>
                  <th scope="col" className="py-2.5">Detail</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {auditEntries.map((entry) => (
                  <tr key={entry.id}>
                    <td className="py-2.5 pr-4 font-mono text-ink-muted whitespace-nowrap">
                      {entry.created_at ? new Date(entry.created_at + 'Z').toLocaleString('en-GB') : '—'}
                    </td>
                    <td className="py-2.5 pr-4 text-ink whitespace-nowrap">{entry.actor_email}</td>
                    <td className="py-2.5 pr-4 font-mono text-ink whitespace-nowrap">{entry.action}</td>
                    <td className="py-2.5 text-ink-muted">{entry.summary || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </ScrollRegion>
        )}
      </section>
    </div>
  );
}
