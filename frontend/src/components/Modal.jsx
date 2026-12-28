import React, { useEffect, useRef, useId } from 'react';
import { X } from 'lucide-react';

// Open dialogs, newest last. Only the newest reacts to the keyboard.
const openDialogs = [];

const FOCUSABLE =
  'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

/**
 * Accessible modal dialog.
 * - role="dialog" + aria-modal + aria-labelledby
 * - Traps Tab focus inside, closes on Escape and scrim click
 * - Moves focus to the first field (or first control) on open and returns it to the opener on close
 * - Locks body scroll while open
 */
export default function Modal({
  open,
  onClose,
  title,
  description,
  children,
  footer,
  size = 'md',
  initialFocusRef,
  closeOnScrim = true,
  describedBy,
}) {
  const panelRef = useRef(null);
  const bodyRef = useRef(null);
  const openerRef = useRef(null);
  const titleId = useId();
  const descId = useId();

  // Callers pass a new function on every render. Reading it from a ref keeps the effect below
  // from running again, which would pull focus out of the field being typed in.
  const onCloseRef = useRef(onClose);
  useEffect(() => {
    onCloseRef.current = onClose;
  });

  useEffect(() => {
    if (!open) return undefined;
    openerRef.current = document.activeElement;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';

    const dialog = {};
    openDialogs.push(dialog);

    const target =
      initialFocusRef?.current ||
      bodyRef.current?.querySelector('input:not([disabled]):not([type="file"]), textarea:not([disabled]), select:not([disabled])') ||
      panelRef.current?.querySelector(FOCUSABLE) ||
      panelRef.current;
    target?.focus({ preventScroll: true });

    function onKey(e) {
      if (openDialogs[openDialogs.length - 1] !== dialog) return;
      // The sign-in form hides the page and its dialogs when a session ends, and needs the keyboard itself.
      if (!panelRef.current?.getClientRects().length) return;
      if (e.key === 'Escape') {
        e.stopImmediatePropagation();
        onCloseRef.current?.();
        return;
      }
      if (e.key !== 'Tab') return;
      const nodes = Array.from(panelRef.current.querySelectorAll(FOCUSABLE)).filter((n) => n.offsetParent !== null);
      if (nodes.length === 0) {
        e.preventDefault();
        return;
      }
      const first = nodes[0];
      const last = nodes[nodes.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    }
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('keydown', onKey);
      openDialogs.splice(openDialogs.indexOf(dialog), 1);
      document.body.style.overflow = prevOverflow;
      if (openerRef.current && typeof openerRef.current.focus === 'function') {
        openerRef.current.focus({ preventScroll: true });
      }
    };
  }, [open, initialFocusRef]);

  if (!open) return null;

  const sizes = {
    sm: 'max-w-md',
    md: 'max-w-lg',
    lg: 'max-w-2xl',
    xl: 'max-w-4xl',
  };

  return (
    <div
      // !m-0: a parent's space-y-* margin would push the backdrop down and leave a strip uncovered.
      className="fixed inset-0 !m-0 z-50 flex items-center justify-center p-4 bg-overlay/60 backdrop-blur-sm"
      onMouseDown={(e) => {
        if (closeOnScrim && e.target === e.currentTarget) onClose?.();
      }}
    >
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={title ? titleId : undefined}
        aria-describedby={describedBy || (description ? descId : undefined)}
        tabIndex={-1}
        className={`bg-surface text-ink border border-border-strong rounded-xl shadow-raised w-full ${sizes[size] || sizes.md} max-h-[90vh] flex flex-col outline-none`}
      >
        {(title || onClose) && (
          <div className="flex items-start justify-between gap-4 px-6 pt-5 pb-3 border-b border-border">
            <div className="min-w-0">
              {title && (
                <h2 id={titleId} className="text-lg font-bold tracking-tight">
                  {title}
                </h2>
              )}
              {description && (
                <p id={descId} className="help-text mt-0.5">
                  {description}
                </p>
              )}
            </div>
            {onClose && (
              <button type="button" onClick={onClose} className="btn-icon -mr-2 -mt-1" aria-label="Close dialog">
                <X className="w-5 h-5" aria-hidden="true" />
              </button>
            )}
          </div>
        )}
        <div ref={bodyRef} className="px-6 py-4 overflow-y-auto flex-1">{children}</div>
        {footer && <div className="px-6 py-4 border-t border-border flex flex-wrap items-center justify-end gap-2">{footer}</div>}
      </div>
    </div>
  );
}
