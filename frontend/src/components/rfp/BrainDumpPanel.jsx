import React from 'react';
import { ChevronDown, ChevronUp, Loader2, Plus, Trash2 } from 'lucide-react';

export default function BrainDumpPanel({ notes, expanded, onToggle, text, onTextChange, saving, onSave, onDeleteNote, canEdit = true }) {
  return (
    <section className="card mb-6" aria-labelledby="braindump-heading">
      <div className="flex items-center justify-between border-b border-border pb-3 mb-4">
        <div>
          <div className="flex items-baseline gap-2.5">
            <h2 id="braindump-heading" className="text-base font-bold text-ink">
              Account manager brain dump
            </h2>
            <span className="text-xs text-ink-muted font-mono">
              {notes.length} note{notes.length === 1 ? '' : 's'}
            </span>
          </div>
          <p className="help-text mt-0.5">Global priorities, call notes and commercial instructions used for every section unless a section has its own notes.</p>
        </div>
        <button type="button" onClick={onToggle} className="btn-icon" aria-expanded={expanded} aria-controls="braindump-body" aria-label={expanded ? 'Collapse brain dump' : 'Expand brain dump'}>
          {expanded ? <ChevronUp className="w-5 h-5" aria-hidden="true" /> : <ChevronDown className="w-5 h-5" aria-hidden="true" />}
        </button>
      </div>

      {expanded && (
        <div id="braindump-body" className="space-y-4">
          {notes.length > 0 && (
            <ul className="divide-y divide-border">
              {notes.map((note) => (
                <li key={note.id} className="py-3 first:pt-0 flex items-start justify-between gap-3 text-sm text-ink">
                  <p className="whitespace-pre-wrap leading-relaxed">{note.raw_content}</p>
                  <div className="flex items-center gap-2 flex-shrink-0">
                    <span className="text-xs text-ink-muted font-mono">{note.created_at ? new Date(note.created_at).toLocaleDateString('en-GB') : ''}</span>
                    {canEdit && <button type="button" onClick={() => onDeleteNote(note.id)} className="btn-icon p-1 hover:text-danger" aria-label={`Delete note: ${note.raw_content.slice(0, 60)}`}>
                      <Trash2 className="w-3.5 h-3.5" aria-hidden="true" />
                    </button>}
                  </div>
                </li>
              ))}
            </ul>
          )}

          {!canEdit && notes.length === 0 && <p className="help-text">No notes yet.</p>}
          {canEdit && <form onSubmit={onSave} className="space-y-3">
            <label htmlFor="brain-dump-input" className="field-label">
              Add a note or transcript excerpt
            </label>
            <textarea
              id="brain-dump-input"
              rows={3}
              value={text}
              onChange={(e) => onTextChange(e.target.value)}
              placeholder="e.g. Emphasise accessibility compliance, strict 12-week launch, and a 10% discount on the discovery sprint…"
              className="input-field"
            />
            <div className="flex justify-end">
              <button type="submit" disabled={saving || !text.trim()} className="btn-dark text-xs">
                {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" aria-hidden="true" /> : <Plus className="w-3.5 h-3.5" aria-hidden="true" />}
                <span>{saving ? 'Saving…' : 'Save note'}</span>
              </button>
            </div>
          </form>}
        </div>
      )}
    </section>
  );
}
