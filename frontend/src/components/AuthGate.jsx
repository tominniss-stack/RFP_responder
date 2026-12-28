import React, { useState } from 'react';
import { Lock } from 'lucide-react';
import Logo from './Logo';
import { api } from '../services/api';
import { DEFAULT_AGENCY_NAME, DEFAULT_PRODUCT_TAGLINE } from '../utils/branding';
import { startPkceLogin } from '../utils/pkce';

function isSafeSsoUrl(url) {
  if (!url) return false;
  try {
    const parsed = new URL(url, window.location.origin);
    const isLocalHttp = parsed.protocol === 'http:' && (parsed.hostname === 'localhost' || parsed.hostname === '127.0.0.1');
    return parsed.protocol === 'https:' || isLocalHttp;
  } catch {
    return false;
  }
}

/** The centred card behind the sign-in form and the "choose a new password" form. */
export function AuthCard({ branding = {}, isDark = false, children }) {
  const agencyName = branding.agency_name || DEFAULT_AGENCY_NAME;
  const logoSrc = isDark ? branding.logo_dark || branding.logo_light : branding.logo_light || branding.logo_dark;
  return (
    <main className="h-screen overflow-y-auto bg-canvas text-ink flex p-6">
      <div className="card w-full max-w-md space-y-6 m-auto">
        <div className="flex items-center gap-3 pb-4 border-b border-border">
          <Logo className="w-9 h-9" src={logoSrc} title={agencyName} />
          <div className="leading-tight min-w-0">
            <h1 className="text-lg font-bold text-ink truncate">{agencyName}</h1>
            <p className="text-xs text-ink-muted truncate">{branding.product_tagline || DEFAULT_PRODUCT_TAGLINE}</p>
          </div>
        </div>
        {children}
      </div>
    </main>
  );
}

export default function AuthGate({ sessionExpired = false, authStatus, branding = {}, isDark = false, onAuthenticated }) {
  const [email, setEmail] = useState('');
  const [fullName, setFullName] = useState('');
  const [password, setPassword] = useState('');
  const [setupToken, setSetupToken] = useState('');
  const [error, setError] = useState(null);
  const [submitting, setSubmitting] = useState(false);

  const isBootstrap = Boolean(authStatus?.needs_bootstrap);
  const needsSetupToken = isBootstrap && Boolean(authStatus?.bootstrap_token_required);
  const isLocal = authStatus?.auth_mode === 'local';

  async function handleSubmit(e) {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      const res = isBootstrap
        ? await api.bootstrapAdmin({ email, full_name: fullName, password, bootstrap_token: setupToken })
        : await api.login({ email, password });
      onAuthenticated?.(res.user);
    } catch (err) {
      setError(err.message || 'Authentication failed.');
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <AuthCard branding={branding} isDark={isDark}>
        {isLocal ? (
          <form onSubmit={handleSubmit} className="space-y-4">
            <div>
              <h2 className="text-base font-bold text-ink">
                {isBootstrap ? 'Create administrator account' : 'Sign in'}
              </h2>
              <p className="help-text mt-1">
                {isBootstrap
                  ? 'First-run local authentication setup. Passwords are stored using salted scrypt hashes.'
                  : sessionExpired
                    ? 'Your session has ended. Sign in again to carry on where you left off.'
                    : 'Enter your workspace credentials to continue.'}
              </p>
            </div>

            {error && (
              <p role="alert" className="border-l-2 border-danger pl-3 py-1 text-xs font-semibold text-danger">
                {error}
              </p>
            )}

            {isBootstrap && (
              <div>
                <label htmlFor="auth-name" className="block text-xs font-semibold text-ink mb-1">
                  Full name
                </label>
                <input
                  id="auth-name"
                  type="text"
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  placeholder="Alex Example"
                  className="input-field"
                />
              </div>
            )}

            <div>
              <label htmlFor="auth-email" className="block text-xs font-semibold text-ink mb-1">
                Email address
              </label>
              <input
                id="auth-email"
                type="email"
                required
                autoComplete="username"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@company.com"
                className="input-field"
              />
            </div>

            <div>
              <label htmlFor="auth-password" className="block text-xs font-semibold text-ink mb-1">
                Password
              </label>
              <input
                id="auth-password"
                type="password"
                required
                minLength={isBootstrap ? 8 : 1}
                autoComplete={isBootstrap ? 'new-password' : 'current-password'}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder={isBootstrap ? 'Minimum 8 characters' : '••••••••'}
                aria-describedby={isBootstrap ? 'auth-password-help' : undefined}
                className="input-field"
              />
              {isBootstrap && <p id="auth-password-help" className="help-text mt-1">Three or four unrelated words work well.</p>}
            </div>

            {needsSetupToken && (
              <div>
                <label htmlFor="auth-setup-token" className="block text-xs font-semibold text-ink mb-1">
                  Setup token
                </label>
                <input
                  id="auth-setup-token"
                  type="password"
                  required
                  autoComplete="off"
                  value={setupToken}
                  onChange={(e) => setSetupToken(e.target.value)}
                  className="input-field font-mono"
                />
                <p className="help-text mt-1">The BOOTSTRAP_TOKEN value set on the server. It is only needed once, for the first administrator.</p>
              </div>
            )}

            <button type="submit" disabled={submitting} className="btn-primary w-full">
              <Lock className="w-4 h-4" aria-hidden="true" />
              <span>{submitting ? 'Signing in…' : isBootstrap ? 'Create admin & sign in' : 'Sign in'}</span>
            </button>
            {!isBootstrap && <p className="help-text">Forgotten your password? Ask an administrator for a reset link.</p>}
          </form>
        ) : (
          <div className="space-y-4">
            <h2 className="text-base font-bold text-ink">Single Sign-On required</h2>
            <p className="text-sm text-ink-muted leading-relaxed">
              This workspace is configured for <strong className="text-ink">{authStatus?.provider_label}</strong>.
              Sign in via your identity provider or supply a valid bearer token through your SSO gateway.
            </p>
            {import.meta.env?.VITE_OIDC_AUTH_URL && import.meta.env?.VITE_OIDC_CLIENT_ID ? (
              <button
                type="button"
                onClick={() => startPkceLogin({
                  authUrl: import.meta.env.VITE_OIDC_AUTH_URL,
                  clientId: import.meta.env.VITE_OIDC_CLIENT_ID,
                })}
                className="btn-primary w-full inline-flex items-center justify-center gap-2"
              >
                <Lock className="w-4 h-4" aria-hidden="true" />
                <span>Sign in with {authStatus?.provider_label} (PKCE)</span>
              </button>
            ) : isSafeSsoUrl(import.meta.env?.VITE_SSO_LOGIN_URL || authStatus?.sso_login_url) && (
              <a
                href={import.meta.env?.VITE_SSO_LOGIN_URL || authStatus?.sso_login_url}
                className="btn-primary w-full inline-flex items-center justify-center gap-2"
              >
                <Lock className="w-4 h-4" aria-hidden="true" />
                <span>Continue with {authStatus?.provider_label}</span>
              </a>
            )}
            {authStatus?.sso_issuer && (
              <p className="help-text font-mono break-all">Issuer: {authStatus.sso_issuer}</p>
            )}
          </div>
        )}
    </AuthCard>
  );
}
