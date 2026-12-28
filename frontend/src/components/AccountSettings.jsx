import React, { useState } from 'react';
import { KeyRound } from 'lucide-react';
import NewPasswordFields from './NewPasswordFields';
import { useToast } from './Toast';
import { api } from '../services/api';

/** Your own account: change your password. */
export default function AccountSettings({ user }) {
  const toast = useToast();
  const [currentPassword, setCurrentPassword] = useState('');
  const [password, setPassword] = useState('');
  const [repeated, setRepeated] = useState('');
  const [mismatch, setMismatch] = useState(false);
  const [error, setError] = useState(null);
  const [saving, setSaving] = useState(false);

  async function handleSubmit(e) {
    e.preventDefault();
    setError(null);
    if (password !== repeated) {
      setMismatch(true);
      return;
    }
    setSaving(true);
    try {
      await api.changePassword({ current_password: currentPassword, new_password: password });
      setCurrentPassword('');
      setPassword('');
      setRepeated('');
      toast.success('Password changed. You were signed out on your other devices.');
    } catch (err) {
      setError(err.message || 'Could not change your password.');
    } finally {
      setSaving(false);
    }
  }

  return (
    <section aria-labelledby="password-heading" className="max-w-md">
      <div className="pb-3 border-b border-border mb-4">
        <h2 id="password-heading" className="text-lg font-bold text-ink">Change your password</h2>
        <p className="help-text mt-0.5 break-words">Signed in as {user.email}. Changing it signs you out on your other devices.</p>
      </div>
      <form onSubmit={handleSubmit} className="space-y-4">
        {error && <p role="alert" className="border-l-2 border-danger pl-3 py-1 text-xs font-semibold text-danger">{error}</p>}
        <input type="email" autoComplete="username" value={user.email} readOnly hidden />
        <div>
          <label htmlFor="account-current" className="field-label">Current password</label>
          <input
            id="account-current"
            type="password"
            required
            maxLength={200}
            autoComplete="current-password"
            value={currentPassword}
            onChange={(e) => setCurrentPassword(e.target.value)}
            className="input-field"
          />
        </div>
        <NewPasswordFields
          idPrefix="account"
          password={password}
          repeated={repeated}
          onPassword={(v) => { setPassword(v); setMismatch(false); }}
          onRepeated={(v) => { setRepeated(v); setMismatch(false); }}
          mismatch={mismatch}
        />
        <button type="submit" disabled={saving} className="btn-primary">
          <KeyRound className="w-4 h-4" aria-hidden="true" />
          <span>{saving ? 'Saving…' : 'Change password'}</span>
        </button>
      </form>
    </section>
  );
}
