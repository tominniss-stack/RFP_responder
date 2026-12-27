import React from 'react';

/**
 * Brand mark component supporting white-label uploaded logos (light/dark variants).
 * Falls back to a clean inline SVG mark using semantic theme tokens.
 */
export default function Logo({ className = 'h-8 w-8', imgClassName = '', title = 'Another Marketing Agency', src = '' }) {
  if (src) {
    return (
      <img
        src={src}
        alt={title}
        className={`${imgClassName || 'h-8 w-auto max-w-[140px]'} object-contain rounded flex-shrink-0`}
      />
    );
  }

  return (
    <svg
      viewBox="0 0 40 40"
      role="img"
      aria-label={title}
      className={`${className} flex-shrink-0`}
      xmlns="http://www.w3.org/2000/svg"
    >
      <title>{title}</title>
      <rect x="2" y="2" width="36" height="36" rx="6" className="fill-accent" />
      <rect x="10" y="22" width="5" height="8" rx="1" className="fill-accent-ink" />
      <rect x="17.5" y="16" width="5" height="14" rx="1" className="fill-accent-ink" />
      <rect x="25" y="10" width="5" height="20" rx="1" className="fill-accent-ink" />
    </svg>
  );
}
