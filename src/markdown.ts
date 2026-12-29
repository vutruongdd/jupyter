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

function formatTextBlock(raw: string): string {
  const lines = raw.split('\n');
  const rendered: string[] = [];
  for (const line of lines) {
    const headingMatch = line.match(/^(#{1,4})\s+(.+)$/);
    if (headingMatch) {
      rendered.push(
        `<div class="jain-md-heading">${formatInlineText(headingMatch[2])}</div>`
      );
    } else {
      rendered.push(formatInlineText(line));
    }
  }
  return rendered.join('<br/>').replace(/<\/div><br\/>/g, '</div>');
}

function formatInlineText(raw: string): string {
  let s = escapeHtml(raw);
  // Safe markdown links: allow only relative (/...) or http(s) URLs
  s = s.replace(
    /\[([^\]]+)\]\(((\/|https?:\/\/)[^)\s]+)\)/g,
    '<a href="$2" class="jain-md-link">$1</a>'
  );
  // Inline code
  s = s.replace(/`([^`\n]+)`/g, '<code>$1</code>');
  // Bold
  s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  // Italic
  s = s.replace(/\*([^*\n]+)\*/g, '<em>$1</em>');
  return s;
}

export function renderMarkdownSafe(markdown: string): string {
  const parts: string[] = [];
  const fence = /```([a-zA-Z0-9_+-]*)\s*\n([\s\S]*?)```/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;

  while ((match = fence.exec(markdown)) !== null) {
    const before = markdown.slice(lastIndex, match.index);
    if (before) {
      parts.push(formatTextBlock(before));
    }
    const lang = escapeHtml((match[1] || 'code').toLowerCase());
    const code = escapeHtml(match[2].replace(/\n$/, ''));
    parts.push(
      `<div class="jain-code-block">` +
        `<div class="jain-code-bar">` +
        `<span class="jain-code-lang">${lang}</span>` +
        `<div class="jain-code-bar-actions">` +
        `<button type="button" class="jain-mini-btn jain-mini-insert" title="Chèn vào cell mới bên dưới">+ Chèn cell</button>` +
        `<button type="button" class="jain-mini-btn jain-mini-copy" title="Sao chép đoạn code này">Sao chép</button>` +
        `</div>` +
        `</div>` +
        `<pre><code>${code}</code></pre>` +
        `</div>`
    );
    lastIndex = fence.lastIndex;
  }

  const tail = markdown.slice(lastIndex);
  if (tail) {
    parts.push(formatTextBlock(tail));
  }
  return parts.join('');
}
