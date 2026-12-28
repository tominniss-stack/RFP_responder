import React from 'react';

/** New password typed twice. The browser checks the length; `mismatch` comes from the form around it. */
export default function NewPasswordFields({ idPrefix, password, repeated, onPassword, onRepeated, mismatch }) {
  return (
    <>
      <div>
        <label htmlFor={`${idPrefix}-new`} className="field-label">New password</label>
        <input
          id={`${idPrefix}-new`}
          type="password"
          required
          minLength={8}
          maxLength={200}
          autoComplete="new-password"
          aria-describedby={`${idPrefix}-new-help`}
          value={password}
          onChange={(e) => onPassword(e.target.value)}
          className="input-field"
        />
        <p id={`${idPrefix}-new-help`} className="help-text mt-1">8 or more characters. Three or four unrelated words work well.</p>
      </div>
      <div>
        <label htmlFor={`${idPrefix}-repeat`} className="field-label">Repeat new password</label>
        <input
          id={`${idPrefix}-repeat`}
          type="password"
          required
          autoComplete="new-password"
          aria-invalid={mismatch || undefined}
          aria-describedby={mismatch ? `${idPrefix}-mismatch` : undefined}
          value={repeated}
          onChange={(e) => onRepeated(e.target.value)}
          className="input-field"
        />
        {mismatch && (
          <p id={`${idPrefix}-mismatch`} role="alert" className="mt-1 text-xs font-semibold text-danger">
            The two passwords are different.
          </p>
        )}
      </div>
    </>
  );
}
