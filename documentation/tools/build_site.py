"""Render the Milestone 1 Markdown sources as a portable static site."""

import html
import json
import re
import shutil
from pathlib import Path
from urllib.parse import quote

from markdown_it import MarkdownIt


ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"
REPO = "https://github.com/MakomaneTau/AIVA"
SHA = "6357385b391507375a3059e5302d58823ab5afd4"

PAGES = (
    ("Overview", "index", "Milestone 1", "The first documented snapshot of AIVA, a local-first voice assistant for Windows."),
    ("Use AIVA", "setup", "Setup and first run", "Install the local stack, send a text request, and start the voice assistant."),
    ("Use AIVA", "voice", "Voice and conversation", "Speak a turn, control playback, and return to saved conversations."),
    ("Use AIVA", "tools", "Tools and approvals", "What AIVA can do on the computer and how a protected action gets permission."),
    ("Under the hood", "architecture", "Architecture", "Follow a request through the voice CLI, backend, model, and speaker."),
    ("Under the hood", "data", "Data and memory", "How AIVA stores chats and approvals, recalls relevant facts, and fits model context."),
    ("Under the hood", "api", "API reference", "HTTP routes, request shapes, and the stream events used by the voice client."),
    ("Project record", "testing", "Testing and validation", "Run the automated suite and verify the Windows hardware and approval workflows."),
    ("Project record", "history", "Development history", "The 51 commits leading from the first repository setup to this snapshot."),
    ("Project record", "reference", "Repository guide", "Find the purpose of every tracked source, test, configuration, and voice asset."),
    ("Project record", "roadmap", "Roadmap", "Carry the design forward from the local prototype to desktop, mobile, and optional integrations."),
)

MARKDOWN = MarkdownIt("commonmark", {"html": True}).enable("table")


def expand_references(source):
    def replace(match):
        kind, _, value = match[1].partition(":")
        if kind == "sha":
            return SHA
        if kind == "commit":
            return f"[`{SHA[:8]}`]({REPO}/commit/{SHA})"
        if kind == "history":
            return f"{REPO}/commits/{SHA}/"
        if kind == "rev":
            return f"[`{value}`]({REPO}/commit/{value})"
        if kind == "tree":
            return f"{REPO}/tree/{SHA}/{quote(value)}"
        url = f"{REPO}/blob/{SHA}/{quote(value)}"
        if kind == "src":
            return url
        if kind == "file":
            return f"[`{value}`]({url})"
        raise ValueError(f"Unknown reference: {match[0]}")

    return re.sub(r"\{\{([^{}]+)\}\}", replace, source)


def page_body(source, slug, title):
    tokens = MARKDOWN.parse(expand_references(source))
    sections = []
    entry = {"url": f"{slug}.html", "page": title, "heading": title, "text": ""}
    entries = [entry]
    for index, token in enumerate(tokens):
        if token.type == "heading_open" and token.tag == "h2":
            heading = tokens[index + 1].content
            anchor = re.sub(r"[^a-z0-9]+", "-", heading.lower()).strip("-")
            if anchor in {item[0] for item in sections}:
                raise ValueError(f"Duplicate heading ID on {slug}: {anchor}")
            token.attrSet("id", anchor)
            sections.append((anchor, heading))
            entry = {"url": f"{slug}.html#{anchor}", "page": title, "heading": heading, "text": ""}
            entries.append(entry)
        if token.type in {"inline", "fence", "html_block"}:
            if token.children:
                searchable = " ".join(child.content for child in token.children if child.type in {"text", "code_inline"})
            elif token.type == "html_block":
                searchable = re.sub(r"<[^>]+>", " ", token.content)
            else:
                searchable = token.content
            entry["text"] += " " + searchable
    return MARKDOWN.renderer.render(tokens, MARKDOWN.options, {}), sections, entries


def navigation(active):
    groups = {}
    for group, slug, title, _ in PAGES:
        current = ' aria-current="page"' if slug == active else ""
        label = "Milestone overview" if slug == "index" else title
        groups.setdefault(group, []).append(f'<li><a href="{slug}.html"{current}>{html.escape(label)}</a></li>')
    return "".join(f'<section><h2>{group}</h2><ul>{"".join(links)}</ul></section>' for group, links in groups.items())


def pager(index):
    links = []
    for offset, label in ((-1, "Previous"), (1, "Next")):
        if 0 <= index + offset < len(PAGES):
            _, slug, title, _ = PAGES[index + offset]
            links.append(f'<a rel="{label.lower()}" href="{slug}.html"><span>{label}</span>{html.escape(title)}</a>')
    return '<nav class="pager" aria-label="Previous and next pages">' + "".join(links) + "</nav>"


def render_page(index, slug, title, description, body, sections):
    contents = "".join(f'<li><a href="#{anchor}">{html.escape(heading)}</a></li>' for anchor, heading in sections)
    brand = '<span class="brand-mark" aria-hidden="true"><i></i><i></i><i></i><i></i></span>'
    waveform = ""
    actions = ""
    if slug == "index":
        heights = (8, 12, 16, 11, 22, 30, 18, 40, 57, 81, 60, 31, 64, 88, 108, 72, 45, 78, 53, 32, 46, 22, 28, 16, 11, 19, 10, 7)
        waveform = '<div class="waveform" aria-hidden="true">' + "".join(f'<i style="--height:{value}px"></i>' for value in heights) + '</div>'
        actions = '<div class="hero-actions"><a class="primary-button" href="setup.html">Start setup <span aria-hidden="true">→</span></a><a href="architecture.html">Explore architecture</a></div>'
    badge = "AIVA DOCUMENTATION" if slug == "index" else "MILESTONE 1"
    return f'''<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="description" content="{html.escape(description, quote=True)}">
  <meta name="theme-color" content="#101d32">
  <title>{html.escape(title)} · AIVA Documentation</title>
  <link rel="icon" href="assets/aiva-icon.png">
  <link rel="stylesheet" href="assets/site.css">
  <script src="assets/search-index.js" defer></script>
  <script src="assets/site.js" defer></script>
</head>
<body>
  <a class="skip-link" href="#main">Skip to content</a>
  <header class="masthead">
    <a class="brand" href="index.html">{brand}<strong>AIVA</strong><span>Documentation</span></a>
    <div class="header-tools">
      <div class="search" hidden><button type="button" id="open-search" aria-haspopup="dialog">Search docs <kbd>/</kbd></button></div>
      <a class="source-link" href="{REPO}/tree/{SHA}">GitHub <span aria-hidden="true">↗</span></a>
    </div>
  </header>
  <div class="layout">
    <aside class="sidebar"><details id="navigation" open><summary>Browse documentation</summary>
      <nav aria-label="Documentation">{navigation(slug)}</nav>
    </details></aside>
    <main id="main" tabindex="-1">
      <section class="page-head {'hero' if slug == 'index' else ''}">
        {waveform}<div class="eyebrow">{badge}</div>
        <h1>{html.escape(title)}</h1><p>{html.escape(description)}</p>{actions}
      </section>
      <div class="body-layout">
        <article class="prose">{body}{pager(index)}
          <footer class="page-footer">AIVA Milestone 1 <span>·</span> <a href="{REPO}/commit/{SHA}"><code>{SHA[:8]}</code></a></footer>
        </article>
        <aside class="page-index"><nav aria-label="On this page"><h2>On this page</h2><ul>{contents}</ul></nav></aside>
      </div>
    </main>
  </div>
  <dialog id="search-dialog" aria-labelledby="search-title">
    <form method="dialog" class="search-top"><h2 id="search-title">Search documentation</h2><button type="submit" aria-label="Close search">×</button></form>
    <label class="visually-hidden" for="search-field">Search documentation</label>
    <input id="search-field" type="search" placeholder="Search setup, memory, approvals…" autocomplete="off">
    <p id="search-status" aria-live="polite"></p><ul id="search-results"></ul>
  </dialog>
</body>
</html>
'''


def main():
    SITE.mkdir(exist_ok=True)
    shutil.copytree(ROOT / "assets", SITE / "assets", dirs_exist_ok=True)
    (SITE / ".nojekyll").touch()
    index_entries = []
    for index, (_, slug, title, description) in enumerate(PAGES):
        source = (ROOT / "content" / f"{slug}.md").read_text(encoding="utf-8")
        body, sections, entries = page_body(source, slug, title)
        entries[0]["text"] = description
        index_entries.extend(entries)
        (SITE / f"{slug}.html").write_text(render_page(index, slug, title, description, body, sections), encoding="utf-8")
    (SITE / "assets" / "search-index.js").write_text(
        "window.AIVA_SEARCH_INDEX = " + json.dumps(index_entries, ensure_ascii=False, separators=(",", ":")) + ";\n",
        encoding="utf-8",
    )
    print(f"Built {len(PAGES)} pages in {SITE}")


if __name__ == "__main__":
    main()
