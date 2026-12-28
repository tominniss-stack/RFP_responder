/** Markdown snippets inserted by editor toolbars. */
const SNIPPETS = {
  h2: '\n\n## Section heading\n',
  h3: '\n\n### Sub-heading\n',
  h4: '\n\n#### Minor heading\n',
  bold: ' **bold text** ',
  italic: ' *italic text* ',
  quote: '\n\n> "Client requirement or key emphasis…"\n',
  table:
    '\n\n| Deliverable | Description | Owner | Timeline |\n| :--- | :--- | :--- | :--- |\n| Discovery | Technical scoping & design system | Lead architect | Weeks 1–2 |\n| Build | Core platform implementation | Senior engineer | Weeks 3–6 |\n',
};

export function appendMarkdown(current, syntaxType) {
  const insertion = SNIPPETS[syntaxType] || '';
  return (current || '').trimEnd() + insertion;
}

export function insertMarkdownAtCursor(current, syntaxType, selStart, selEnd) {
  const text = current || '';
  const start = typeof selStart === 'number' ? selStart : text.length;
  const end = typeof selEnd === 'number' ? selEnd : start;
  const selected = text.slice(start, end);
  let insertion = SNIPPETS[syntaxType] || '';
  let caretStart = start + insertion.length;
  let caretEnd = caretStart;

  if (syntaxType === 'bold') {
    const inner = selected || 'bold text';
    insertion = `**${inner}**`;
    caretStart = start + 2;
    caretEnd = caretStart + inner.length;
  } else if (syntaxType === 'italic') {
    const inner = selected || 'italic text';
    insertion = `*${inner}*`;
    caretStart = start + 1;
    caretEnd = caretStart + inner.length;
  } else if (syntaxType === 'quote' && selected) {
    insertion = selected.split('\n').map((ln) => `> ${ln}`).join('\n');
    caretStart = start;
    caretEnd = start + insertion.length;
  } else if ((syntaxType === 'h2' || syntaxType === 'h3' || syntaxType === 'h4') && selected) {
    const hashes = syntaxType === 'h2' ? '##' : syntaxType === 'h3' ? '###' : '####';
    insertion = `${hashes} ${selected}`;
    caretStart = start + hashes.length + 1;
    caretEnd = start + insertion.length;
  }

  return {
    value: text.slice(0, start) + insertion + text.slice(end),
    caretStart,
    caretEnd,
  };
}

export function sortSections(sections = []) {
  return [...sections].sort((a, b) => (a.sort_order || 0) - (b.sort_order || 0));
}

/** The built-in sample engine wrote this text (no AI model was connected) and nobody has replaced it. Prices come from the rate card, so they are real. */
export function isSampleText(section) {
  if (section.draft_engine !== 'mock' || section.classification === 'pricing') return false;
  return Boolean(section.draft_content) && (!section.final_content || section.final_content === section.draft_content);
}
