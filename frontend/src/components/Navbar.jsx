import React, { useState } from 'react';
import { FileText, BookOpen, PlusCircle, Settings as SettingsIcon, Sun, Moon, Menu, X } from 'lucide-react';
import Logo from './Logo';
import { DEFAULT_AGENCY_NAME, DEFAULT_PRODUCT_TAGLINE } from '../utils/branding';

export default function Navbar({
  activeTab,
  onSelectTab,
  apiConnected,
  mockExportActive,
  isDark,
  onToggleDark,
  branding = {},
  authUser = null,
  canEdit = true,
  onSignOut,
}) {
  const [mobileOpen, setMobileOpen] = useState(false);

  const navItems = [
    { id: 'tracker', label: 'RFP Tracker', icon: FileText, href: '#/' },
    { id: 'new-rfp', label: 'New RFP', icon: PlusCircle, href: '#/new-rfp' },
    { id: 'kb', label: 'Knowledge Base', icon: BookOpen, href: '#/kb' },
    { id: 'settings', label: 'Settings', icon: SettingsIcon, href: '#/settings' },
  ].filter((item) => canEdit || item.id !== 'new-rfp');

  const agencyName = branding.agency_name || DEFAULT_AGENCY_NAME;
  const tagline = branding.product_tagline || DEFAULT_PRODUCT_TAGLINE;
  const logoSrc = isDark ? branding.logo_dark || branding.logo_light : branding.logo_light || branding.logo_dark;

  function go(id) {
    setMobileOpen(false);
    onSelectTab(id);
  }

  return (
    <header className="bg-surface border-b border-border sticky top-0 z-30 transition-colors">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
        <div className="flex items-center justify-between h-16 gap-4">
          {/* Brand */}
          <a
            href="#/"
            className="flex items-center gap-3 rounded-md min-w-0"
            onClick={(e) => {
              e.preventDefault();
              go('tracker');
            }}
          >
            <Logo className="h-8 w-8" title={agencyName} src={logoSrc} />
            <span className="leading-tight truncate">
              <span className="font-semibold text-sm tracking-tight text-ink block truncate">{agencyName}</span>
              <span className="text-xs text-ink-muted block truncate">{tagline}</span>
            </span>
          </a>

          {/* Desktop navigation */}
          <nav aria-label="Primary" className="hidden md:flex items-center gap-1">
            {navItems.map((item) => {
              const Icon = item.icon;
              const isActive = activeTab === item.id;
              return (
                <a
                  key={item.id}
                  href={item.href}
                  onClick={(e) => {
                    e.preventDefault();
                    go(item.id);
                  }}
                  aria-current={isActive ? 'page' : undefined}
                  className={`flex items-center gap-2 px-3 py-2 text-sm border-b-2 transition-colors whitespace-nowrap ${
                    isActive
                      ? 'border-accent text-ink font-semibold'
                      : 'border-transparent text-ink-muted hover:text-ink font-medium'
                  }`}
                >
                  <Icon className="w-4 h-4" aria-hidden="true" />
                  <span>{item.label}</span>
                </a>
              );
            })}
          </nav>

          {/* Status + theme + mobile menu toggle */}
          <div className="flex items-center gap-3 flex-shrink-0">
            {mockExportActive && (
              <span className="hidden lg:inline text-xs text-ink-muted">Dry-run export</span>
            )}

            <span className="hidden sm:inline-flex items-center gap-1.5 text-xs text-ink-muted" role="status">
              <span
                className={`w-1.5 h-1.5 rounded-sm ${apiConnected ? 'bg-success' : 'bg-warning'}`}
                aria-hidden="true"
              />
              <span>{apiConnected ? 'API ready' : 'Connecting…'}</span>
            </span>

            <button
              type="button"
              onClick={onToggleDark}
              className="btn-icon border border-border-strong"
              aria-pressed={isDark}
              aria-label={isDark ? 'Switch to light mode' : 'Switch to dark mode'}
              title={isDark ? 'Switch to light mode' : 'Switch to dark mode'}
            >
              {isDark ? <Sun className="w-4 h-4" aria-hidden="true" /> : <Moon className="w-4 h-4" aria-hidden="true" />}
            </button>

            {authUser && onSignOut && (
              <button
                type="button"
                onClick={onSignOut}
                className="hidden sm:inline text-xs font-medium text-ink-muted hover:text-ink underline underline-offset-2"
              >
                Sign out
              </button>
            )}

            <button
              type="button"
              onClick={() => setMobileOpen((o) => !o)}
              className="md:hidden btn-icon border border-border-strong"
              aria-expanded={mobileOpen}
              aria-controls="mobile-nav"
              aria-label={mobileOpen ? 'Close navigation menu' : 'Open navigation menu'}
            >
              {mobileOpen ? <X className="w-4 h-4" aria-hidden="true" /> : <Menu className="w-4 h-4" aria-hidden="true" />}
            </button>
          </div>
        </div>
      </div>

      {/* Responsive mobile drawer */}
      {mobileOpen && (
        <nav
          id="mobile-nav"
          aria-label="Mobile primary"
          className="md:hidden border-t border-border bg-surface px-4 py-2 space-y-1"
        >
          {navItems.map((item) => {
            const Icon = item.icon;
            const isActive = activeTab === item.id;
            return (
              <a
                key={item.id}
                href={item.href}
                onClick={(e) => {
                  e.preventDefault();
                  go(item.id);
                }}
                aria-current={isActive ? 'page' : undefined}
                className={`flex items-center gap-2.5 px-3 py-2.5 text-sm rounded-md ${
                  isActive
                    ? 'bg-surface-raised text-ink font-semibold border-l-2 border-accent'
                    : 'text-ink-muted hover:text-ink hover:bg-surface-raised/60 font-medium'
                }`}
              >
                <Icon className="w-4 h-4" aria-hidden="true" />
                <span>{item.label}</span>
              </a>
            );
          })}
          <div className="pt-2 mt-2 border-t border-border px-3 pb-1 flex items-center justify-between text-xs text-ink-muted">
            <span className="inline-flex items-center gap-1.5">
              <span className={`w-1.5 h-1.5 rounded-sm ${apiConnected ? 'bg-success' : 'bg-warning'}`} aria-hidden="true" />
              <span>{apiConnected ? 'API ready' : 'Connecting…'}</span>
            </span>
            {mockExportActive && <span>Dry-run export</span>}
          </div>
          {authUser && onSignOut && (
            <div className="sm:hidden border-t border-border px-3 pt-2 pb-1 flex items-center justify-between gap-3 text-xs text-ink-muted">
              <span className="truncate">{authUser.email}</span>
              <button
                type="button"
                onClick={() => {
                  setMobileOpen(false);
                  onSignOut();
                }}
                className="btn-ghost text-xs flex-shrink-0"
              >
                Sign out
              </button>
            </div>
          )}
        </nav>
      )}
    </header>
  );
}
