import React from 'react';

/**
 * A wide table that scrolls sideways inside its own box.
 * `relative` keeps hidden labels inside the box (without it they widen the whole page),
 * and the tab stop lets keyboard users scroll.
 */
export default function ScrollRegion({ label, className = '', children }) {
  return (
    <div role="region" aria-label={label} tabIndex={0} className={`relative overflow-x-auto ${className}`}>
      {children}
    </div>
  );
}
