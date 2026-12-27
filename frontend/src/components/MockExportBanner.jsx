import React from 'react';
import { ArrowRight } from 'lucide-react';

export default function MockExportBanner({ onGoToSettings, isAdmin = true }) {
  return (
    <aside aria-label="Export mode notice" className="bg-surface-raised border-b border-border px-4 py-2 text-ink transition-colors">
      <div className="max-w-7xl mx-auto flex flex-col sm:flex-row items-center justify-between gap-2 text-xs">
        <div className="flex items-center gap-2">
          <span className="w-1.5 h-1.5 rounded-sm bg-warning flex-shrink-0" aria-hidden="true" />
          {isAdmin ? (
            <>
              <span className="font-semibold tracking-wide text-ink">NEEDS REAL GOOGLE CREDENTIALS TO TEST LIVE EXPORT</span>
              <span className="hidden md:inline text-ink-muted">— dry-run mode active.</span>
            </>
          ) : (
            <span className="text-ink-muted">
              <strong className="font-semibold text-ink">Preview export mode</strong> — ask your workspace administrator to enable live Google Docs export.
            </span>
          )}
        </div>
        {isAdmin && onGoToSettings && (
          <button
            type="button"
            onClick={onGoToSettings}
            className="inline-flex items-center gap-1 font-medium underline underline-offset-2 text-ink-muted hover:text-ink transition-colors"
          >
            <span>Configure in Settings</span>
            <ArrowRight className="w-3 h-3" aria-hidden="true" />
          </button>
        )}
      </div>
    </aside>
  );
}
