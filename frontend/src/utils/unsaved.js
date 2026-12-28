import { useEffect, useId } from 'react';

const unsaved = new Set();

/** True while any page on screen holds text that has not been saved. */
export const hasUnsavedChanges = () => unsaved.size > 0;

/** Report unsaved text, so leaving the page or closing the tab asks first. */
export function useUnsavedChanges(isDirty) {
  const id = useId();
  useEffect(() => {
    if (!isDirty) return undefined;
    const warn = (e) => {
      e.preventDefault();
      e.returnValue = '';
    };
    unsaved.add(id);
    window.addEventListener('beforeunload', warn);
    return () => {
      unsaved.delete(id);
      window.removeEventListener('beforeunload', warn);
    };
  }, [id, isDirty]);
}
