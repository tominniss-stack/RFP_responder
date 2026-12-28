/** Put on a role="tablist": arrow keys, Home and End move between its tabs. */
export function onTabListKeyDown(e) {
  const tabs = Array.from(e.currentTarget.querySelectorAll('[role="tab"]:not([disabled])'));
  const at = tabs.indexOf(document.activeElement);
  if (at === -1) return;
  const next = {
    ArrowRight: tabs[(at + 1) % tabs.length],
    ArrowLeft: tabs[(at - 1 + tabs.length) % tabs.length],
    Home: tabs[0],
    End: tabs[tabs.length - 1],
  }[e.key];
  if (!next) return;
  e.preventDefault();
  next.focus();
  next.click();
}

/** Copy text and say whether it worked. The clipboard API is missing on plain http pages, so fall back to a selection. */
export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const previous = document.activeElement;
    const area = document.createElement('textarea');
    area.value = text;
    area.setAttribute('readonly', '');
    area.style.position = 'fixed';
    area.style.opacity = '0';
    (previous?.closest?.('[role="dialog"]') || document.body).appendChild(area);
    area.select();
    let ok = false;
    try {
      ok = document.execCommand('copy');
    } catch {
      ok = false;
    }
    area.remove();
    previous?.focus?.({ preventScroll: true });
    return ok;
  }
}
