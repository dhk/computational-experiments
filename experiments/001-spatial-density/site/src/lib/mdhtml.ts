// A small Markdown-to-HTML step for the fixed pages (For agents, Access), so each page and its
// Markdown twin come from one text. It handles only what those texts use: headings, paragraphs,
// lists, fenced code, inline code and bare https links. Everything is escaped first.
const esc = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

function inline(s: string): string {
  return esc(s)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/(^|[\s(])(https:\/\/[^\s)<]+[^\s)<.,:;])/g, (_, pre, url) => `${pre}<a href="${url}">${url}</a>`);
}

/** HTML for the body of a fixed page: the first heading and the "Answer:" line are left to the page. */
export function mdToHtml(md: string): string {
  const out: string[] = [];
  const lines = md.split("\n");
  let list = false;
  const close = () => { if (list) { out.push("</ul>"); list = false; } };
  for (let i = 0; i < lines.length; i++) {
    const l = lines[i];
    if (l.startsWith("```")) {
      close();
      const code: string[] = [];
      for (i++; i < lines.length && !lines[i].startsWith("```"); i++) code.push(lines[i]);
      out.push(`<pre class="code-block"><code>${esc(code.join("\n"))}</code></pre>`);
    } else if (l.startsWith("# ") || l.startsWith("Answer: ")) {
      close();
    } else if (l.startsWith("## ")) {
      close();
      out.push(`<h2>${inline(l.slice(3))}</h2>`);
    } else if (l.startsWith("- ")) {
      if (!list) { out.push("<ul>"); list = true; }
      out.push(`<li>${inline(l.slice(2))}</li>`);
    } else if (l.trim() === "") {
      close();
    } else {
      close();
      out.push(`<p>${inline(l)}</p>`);
    }
  }
  close();
  return out.join("\n");
}

export const answerOf = (md: string) => md.split("\n").find((l) => l.startsWith("Answer: "))?.slice(8) ?? "";
