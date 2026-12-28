import React, { useEffect, useState } from 'react';
import { Lock } from 'lucide-react';
import { AuthCard } from './AuthGate';
import NewPasswordFields from './NewPasswordFields';
import { api } from '../services/api';

/** Opened from a one-time link: choose a new password and sign in. */
export default function PasswordReset({ token, branding, isDark, onDone, onCancel }) {
  const [email, setEmail] = useState('');
  const [linkError, setLinkError] = useState(null);
  const [password, setPassword] = useState('');
  const [repeated, setRepeated] = useState('');
  const [mismatch, setMismatch] = useState(false);
  const [error, setError] = useState(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let current = true;
    setEmail('');
    setLinkError(null);
    api
      .checkPasswordReset(token)
      .then((res) => current && setEmail(res.email))
      .catch((err) => current && setLinkError(err.message || 'Could not check this link.'));
    return () => {
      current = false;
    };
  }, [token]);

  async function handleSubmit(e) {
    e.preventDefault();
    setError(null);
    if (password !== repeated) {
      setMismatch(true);
      return;
    }
    setSaving(true);
    try {
      await api.resetPassword({ token, password });
      onDone();
    } catch (err) {
      setError(err.message || 'Could not save the new password.');
      setSaving(false);
    }
  }

  return (
    <AuthCard branding={branding} isDark={isDark}>
      <div className="space-y-4">
        <h2 className="text-base font-bold text-ink">Choose a new password</h2>
        {linkError ? (
          <>
            <p role="alert" className="border-l-2 border-danger pl-3 py-1 text-sm text-danger font-semibold">{linkError}</p>
            <button type="button" onClick={onCancel} className="btn-secondary w-full">Go to sign in</button>
          </>
        ) : !email ? (
          <p role="status" className="text-sm text-ink-muted">Checking your link…</p>
        ) : (
          <form onSubmit={handleSubmit} className="space-y-4">
            <p className="help-text">This signs you out on every other device.</p>
            {error && <p role="alert" className="border-l-2 border-danger pl-3 py-1 text-xs font-semibold text-danger">{error}</p>}
            <div>
              <label htmlFor="reset-email" className="field-label">Email address</label>
              <input id="reset-email" type="email" readOnly autoComplete="username" value={email} className="input-field" />
            </div>
            <NewPasswordFields
              idPrefix="reset"
              password={password}
              repeated={repeated}
              onPassword={(v) => { setPassword(v); setMismatch(false); }}
              onRepeated={(v) => { setRepeated(v); setMismatch(false); }}
              mismatch={mismatch}
            />
            <button type="submit" disabled={saving} className="btn-primary w-full">
              <Lock className="w-4 h-4" aria-hidden="true" />
              <span>{saving ? 'Saving…' : 'Save password & sign in'}</span>
            </button>
          </form>
        )}
      </div>
    </AuthCard>
  );
}
