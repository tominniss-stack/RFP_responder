import React, { useState, useEffect, useCallback, useRef } from 'react';
import Navbar from './components/Navbar';
import MockExportBanner from './components/MockExportBanner';
import AuthGate from './components/AuthGate';
import PasswordReset from './components/PasswordReset';
import ErrorBoundary from './components/ErrorBoundary';
import { ToastProvider } from './components/Toast';
import { ConfirmProvider, useConfirm } from './components/ConfirmDialog';
import Settings from './pages/Settings';
import RFPTracker from './pages/RFPTracker';
import NewRFP from './pages/NewRFP';
import RFPDetail from './pages/RFPDetail';
import KnowledgeBase from './pages/KnowledgeBase';
import { api, SIGNED_OUT_EVENT } from './services/api';
import { DEFAULT_AGENCY_NAME, DEFAULT_PRODUCT_TAGLINE, applyBranding } from './utils/branding';
import { hasUnsavedChanges } from './utils/unsaved';

const THEME_KEY = 'rfp_theme';

const PAGE_TITLES = {
  tracker: 'RFP Tracker',
  'new-rfp': 'New RFP',
  'rfp-detail': 'RFP',
  kb: 'Knowledge base',
  settings: 'Settings',
  setup: 'Branding settings',
  voice: 'Brand voice settings',
  template: 'Template settings',
  services: 'Services',
  pricing: 'Rate card',
  security: 'Security settings',
  account: 'Your account',
  reset: 'Choose a new password',
};

function parseHash(hash) {
  const clean = hash.replace(/^#\/?/, '').trim();
  if (!clean || clean === 'tracker') {
    return { route: 'tracker', params: {} };
  }
  if (clean === 'new-rfp') {
    return { route: 'new-rfp', params: {} };
  }
  const rfpMatch = clean.match(/^rfp\/([^/?#]+)/);
  if (rfpMatch) {
    return { route: 'rfp-detail', params: { id: rfpMatch[1] } };
  }
  const resetMatch = clean.match(/^reset\/([\w-]+)$/);
  if (resetMatch) {
    return { route: 'reset', params: { token: resetMatch[1] } };
  }
  if (['kb', 'pricing', 'services', 'settings', 'setup', 'voice', 'template', 'security', 'account'].includes(clean)) {
    return { route: clean, params: {} };
  }
  return { route: 'tracker', params: {} };
}

export default function App() {
  return (
    <ToastProvider>
      <ConfirmProvider>
        <Workspace />
      </ConfirmProvider>
    </ToastProvider>
  );
}

function Workspace() {
  const confirm = useConfirm();
  const [currentView, setCurrentView] = useState(() => parseHash(window.location.hash));
  const [apiConnected, setApiConnected] = useState(false);
  const [mockExportActive, setMockExportActive] = useState(true);
  const [authStatus, setAuthStatus] = useState(null);
  const [authChecked, setAuthChecked] = useState(false);
  // Set when a session ends mid-visit. The page stays mounted underneath, so typed text survives signing in again.
  const [expiredStatus, setExpiredStatus] = useState(null);
  const [pageLoads, setPageLoads] = useState(0);
  const [bidTitle, setBidTitle] = useState('');
  const [branding, setBranding] = useState({
    agency_name: DEFAULT_AGENCY_NAME,
    product_tagline: DEFAULT_PRODUCT_TAGLINE,
    trial_mode: true,
    setup_completed: false,
  });
  const [isDark, setIsDark] = useState(() => {
    const saved = localStorage.getItem(THEME_KEY);
    if (saved) return saved === 'dark';
    return window.matchMedia('(prefers-color-scheme: dark)').matches;
  });

  useEffect(() => {
    // The only place the theme is applied: a single class on <html>.
    document.documentElement.classList.toggle('dark', isDark);
    applyBranding(branding, isDark);
  }, [isDark, branding]);

  // Follow OS preference changes until the user has made an explicit choice
  useEffect(() => {
    const mq = window.matchMedia('(prefers-color-scheme: dark)');
    function onChange(e) {
      if (!localStorage.getItem(THEME_KEY)) setIsDark(e.matches);
    }
    mq.addEventListener?.('change', onChange);
    return () => mq.removeEventListener?.('change', onChange);
  }, []);

  function handleToggleDark() {
    const next = !isDark;
    localStorage.setItem(THEME_KEY, next ? 'dark' : 'light');
    setIsDark(next);
  }

  const shownHash = useRef(window.location.hash);

  const showHash = useCallback((hash) => {
    shownHash.current = hash;
    if (window.location.hash !== hash) window.location.hash = hash;
    setCurrentView(parseHash(hash));
  }, []);

  const mayLeavePage = useCallback(
    async () =>
      !hasUnsavedChanges() ||
      confirm({
        title: 'Leave with unsaved changes?',
        message: 'Text on this page has not been saved. If you leave now, it will be lost.',
        confirmLabel: 'Leave without saving',
        cancelLabel: 'Stay on this page',
        danger: true,
      }),
    [confirm]
  );

  // Links and the browser's back button change the address first, so put it back while asking.
  useEffect(() => {
    async function handleHashChange() {
      const target = window.location.hash;
      if (target === shownHash.current) return;
      if (hasUnsavedChanges()) {
        window.history.pushState(null, '', shownHash.current || '#/');
        if (!(await mayLeavePage())) return;
      }
      showHash(target);
    }
    window.addEventListener('hashchange', handleHashChange);
    return () => window.removeEventListener('hashchange', handleHashChange);
  }, [mayLeavePage, showHash]);

  // Screen readers start reading the new page, not wherever the old link was.
  const firstView = useRef(true);
  useEffect(() => {
    if (firstView.current) {
      firstView.current = false;
      return;
    }
    document.getElementById('main-content')?.focus({ preventScroll: true });
  }, [currentView.route, currentView.params.id]);

  const signInStatus =
    expiredStatus || (authStatus && authStatus.auth_mode !== 'disabled' && !authStatus.authenticated ? authStatus : null);

  useEffect(() => {
    const page = signInStatus && currentView.route !== 'reset' ? 'Sign in' : (currentView.route === 'rfp-detail' && bidTitle) || PAGE_TITLES[currentView.route];
    document.title = `${page} — ${(branding.agency_name || DEFAULT_AGENCY_NAME).trim()}`;
  }, [signInStatus, currentView, bidTitle, branding.agency_name]);

  const checkHealth = useCallback(async () => {
    try {
      const res = await api.getHealth();
      setApiConnected(Boolean(res && res.status === 'ok'));
    } catch {
      setApiConnected(false);
    }
  }, []);

  useEffect(() => {
    checkHealth();
    const interval = setInterval(checkHealth, 15000);
    return () => clearInterval(interval);
  }, [checkHealth]);

  const loadAppContext = useCallback(async () => {
    try {
      const a = await api.getAuthStatus();
      setAuthStatus(a);
      if (a && a.auth_mode !== 'disabled' && !a.authenticated) {
        setExpiredStatus((prev) => prev && a);
        return;
      }
      setExpiredStatus(null);
    } catch {
      // Allow graceful fallback if backend is still starting
    } finally {
      setAuthChecked(true);
    }
    try {
      const s = await api.getSettings();
      if (s) {
        if (s.mock_google_export !== undefined) setMockExportActive(Boolean(s.mock_google_export));
        setBranding(s);
        applyBranding(s, isDark);
      }
    } catch {
      // Handled by page-level error banners
    }
  }, [isDark]);

  useEffect(() => {
    loadAppContext();
  }, []);

  useEffect(() => {
    let checking = false;
    async function handleSignedOut() {
      if (checking) return;
      checking = true;
      try {
        const a = await api.getAuthStatus();
        if (a && a.auth_mode !== 'disabled' && !a.authenticated) setExpiredStatus(a);
      } catch {
        // The page shows its own error
      } finally {
        checking = false;
      }
    }
    window.addEventListener(SIGNED_OUT_EVENT, handleSignedOut);
    return () => window.removeEventListener(SIGNED_OUT_EVENT, handleSignedOut);
  }, []);

  function handleAuthenticated() {
    // Reload the page behind the form, unless that would throw away typed text.
    if (!hasUnsavedChanges() && !document.querySelector('[role="dialog"]')) setPageLoads((n) => n + 1);
    loadAppContext();
  }

  async function handleSignOut() {
    if (!(await mayLeavePage())) return;
    try {
      await api.logout();
    } catch {
      // Proceed to refresh auth state
    }
    loadAppContext();
  }

  async function navigate(route, params = {}, { saved = false } = {}) {
    if (!saved && !(await mayLeavePage())) return;
    showHash(route === 'rfp-detail' ? `#/rfp/${params.id}` : route === 'tracker' ? '#/' : `#/${route}`);
    window.scrollTo({ top: 0 });
  }

  function handleSettingsUpdated(newSettings) {
    if (newSettings) {
      if (newSettings.mock_google_export !== undefined) {
        setMockExportActive(Boolean(newSettings.mock_google_export));
      }
      setBranding((prev) => ({ ...prev, ...newSettings }));
    }
  }

  async function handleDismissTrial() {
    setBranding((prev) => ({ ...prev, trial_mode: false }));
    try {
      await api.updateSettings({ trial_mode: false });
    } catch {
      // Keep UI dismissal even if offline
    }
  }

  const activeNavTab =
    currentView.route === 'rfp-detail'
      ? 'tracker'
      : ['services', 'pricing', 'setup', 'voice', 'template', 'security', 'account'].includes(currentView.route)
        ? 'settings'
        : currentView.route;

  if (!authChecked) {
    return (
      <main className="min-h-screen bg-canvas text-ink-muted flex items-center justify-center text-sm">
        <p role="status">Loading…</p>
      </main>
    );
  }

  if (currentView.route === 'reset') {
    // Replace the address, so the used link does not stay in the browser's history.
    const leave = () => {
      window.history.replaceState(null, '', '#/');
      showHash('#/');
      loadAppContext();
    };
    return <PasswordReset token={currentView.params.token} branding={branding} isDark={isDark} onDone={leave} onCancel={leave} />;
  }

  const signIn = signInStatus && (
    <AuthGate
      authStatus={signInStatus}
      sessionExpired={Boolean(expiredStatus)}
      branding={branding}
      isDark={isDark}
      onAuthenticated={handleAuthenticated}
    />
  );
  if (signIn && !expiredStatus) return signIn;

  const role = authStatus?.user?.role || 'admin';
  const canEdit = role !== 'viewer';
  const canManage = role === 'admin' || role === 'brand_lead';

  return (
    <>
        {signIn}
        {/* A different person signing in gets a fresh page, never the last person's text. */}
        <div
          key={`${authStatus?.user?.id ?? 'none'}-${pageLoads}`}
          hidden={Boolean(signIn)}
          className={`min-h-screen bg-canvas text-ink flex-col font-sans transition-colors ${signIn ? 'hidden' : 'flex'}`}
        >
          <a
            href="#main-content"
            onClick={(e) => {
              // The address after # is the route, so move focus here instead of following the link.
              e.preventDefault();
              document.getElementById('main-content')?.focus();
            }}
            className="sr-only-focusable fixed top-2 left-2 z-[70] btn-primary"
          >
            Skip to main content
          </a>

          {mockExportActive && <MockExportBanner isAdmin={!authStatus || !authStatus.user || authStatus.user.role === 'admin'} onGoToSettings={() => navigate('settings')} />}

          <Navbar
            activeTab={activeNavTab}
            onSelectTab={(tab) => navigate(tab)}
            apiConnected={apiConnected}
            mockExportActive={mockExportActive}
            isDark={isDark}
            onToggleDark={handleToggleDark}
            branding={branding}
            authUser={authStatus?.auth_mode === 'local' ? authStatus?.user : null}
            canEdit={canEdit}
            onSignOut={handleSignOut}
          />

          <main id="main-content" tabIndex={-1} className="flex-1 pb-16 outline-none">
            <ErrorBoundary onReset={() => navigate('tracker')}>
              {currentView.route === 'tracker' && (
                <RFPTracker
                  onSelectRFP={(id) => navigate('rfp-detail', { id })}
                  onNewRFP={() => navigate('new-rfp')}
                  trialMode={Boolean(branding.trial_mode)}
                  canEdit={canEdit}
                  onOpenSetup={canManage ? () => navigate('setup') : null}
                  onDismissTrial={canManage ? handleDismissTrial : null}
                />
              )}
              {currentView.route === 'new-rfp' && canEdit && (
                <NewRFP onSuccess={(id) => navigate('rfp-detail', { id }, { saved: true })} onCancel={() => navigate('tracker')} />
              )}
              {currentView.route === 'new-rfp' && !canEdit && (
                <div className="max-w-3xl mx-auto py-8 px-4 sm:px-6">
                  <h1 className="text-2xl font-bold text-ink tracking-tight">New RFP response</h1>
                  <p className="mt-2 text-sm text-ink-muted">Your role can comment on and approve bids, but not create them. Ask an administrator if you need to add one.</p>
                </div>
              )}
              {currentView.route === 'rfp-detail' && <RFPDetail key={currentView.params.id} rfpId={currentView.params.id} onBack={() => navigate('tracker')} onTitle={setBidTitle} branding={branding} isDark={isDark} authStatus={authStatus} />}
              {currentView.route === 'settings' && <Settings onSettingsUpdated={handleSettingsUpdated} initialTab="ai" isDark={isDark} authStatus={authStatus} />}
              {currentView.route === 'setup' && <Settings onSettingsUpdated={handleSettingsUpdated} initialTab="branding" isDark={isDark} authStatus={authStatus} />}
              {currentView.route === 'voice' && <Settings onSettingsUpdated={handleSettingsUpdated} initialTab="voice" isDark={isDark} authStatus={authStatus} />}
              {currentView.route === 'template' && <Settings onSettingsUpdated={handleSettingsUpdated} initialTab="template" isDark={isDark} authStatus={authStatus} />}
              {currentView.route === 'security' && <Settings onSettingsUpdated={handleSettingsUpdated} initialTab="security" isDark={isDark} authStatus={authStatus} />}
              {currentView.route === 'account' && <Settings onSettingsUpdated={handleSettingsUpdated} initialTab="account" isDark={isDark} authStatus={authStatus} />}
              {currentView.route === 'services' && <Settings onSettingsUpdated={handleSettingsUpdated} initialTab="services" isDark={isDark} authStatus={authStatus} />}
              {currentView.route === 'pricing' && <Settings onSettingsUpdated={handleSettingsUpdated} initialTab="pricing" isDark={isDark} authStatus={authStatus} />}
              {currentView.route === 'kb' && <KnowledgeBase authStatus={authStatus} />}
            </ErrorBoundary>
          </main>

          <footer className="bg-surface border-t border-border py-4 text-center text-xs text-ink-muted transition-colors">
            <p>© {new Date().getFullYear()} {branding.agency_name || DEFAULT_AGENCY_NAME} — {branding.product_tagline || DEFAULT_PRODUCT_TAGLINE}</p>
          </footer>
        </div>
    </>
  );
}
