/**
 * Safe, XSS-proof markdown renderer for AI chat responses.
 * Always HTML-escapes all raw text before formatting.
 */
function escapeHtml(text: string): string {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function formatInline(raw: string): string {
  let s = escapeHtml(raw);
  // Inline code
  s = s.replace(/`([^`\n]+)`/g, '<code>$1</code>');
  // Bold
  s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  // Italic
  s = s.replace(/\*([^*\n]+)\*/g, '<em>$1</em>');
  // Line breaks
  return s.replace(/\n/g, '<br/>');
}

export function renderMarkdownSafe(markdown: string): string {
  const parts: string[] = [];
  const fence = /```([a-zA-Z0-9_+-]*)\s*\n([\s\S]*?)```/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;

  while ((match = fence.exec(markdown)) !== null) {
    const before = markdown.slice(lastIndex, match.index);
    if (before) {
      parts.push(formatInline(before));
    }
    const code = escapeHtml(match[2].replace(/\n$/, ''));
    parts.push(`<pre><code>${code}</code></pre>`);
    lastIndex = fence.lastIndex;
  }

  const tail = markdown.slice(lastIndex);
  if (tail) {
    parts.push(formatInline(tail));
  }
  return parts.join('');
}
