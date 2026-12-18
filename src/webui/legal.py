"""The Terms of Service and the Privacy Policy as public web pages.

``ToS.md`` and ``Privacy.md``, at the root of the repository, stay the only
copies of the text: ``/terms`` and ``/privacy`` render them
(``routes/frontend.py``), so a page can't drift from the file. They are plain
HTML, with no script and no sign-in, so that anyone (Discord's reviewers
included) can read them. ``.dockerignore`` lets both files into the image.
"""

from dataclasses import dataclass
from pathlib import Path

from markdown_it import MarkdownIt

ROOT = Path()


@dataclass(frozen=True)
class LegalDocument:
    path: str  # where the page is served
    filename: str  # its Markdown source, from the repository's root
    title: str

    @property
    def source(self) -> Path:
        return (ROOT / self.filename).resolve()


TERMS = LegalDocument("/terms", "ToS.md", "Terms of Service")
PRIVACY = LegalDocument("/privacy", "Privacy.md", "Privacy Policy")
DOCUMENTS = (TERMS, PRIVACY)

# Raw HTML in the source is shown as text, never as markup.
_markdown = MarkdownIt("commonmark", {"html": False}).enable("table")

_PAGE = """<!DOCTYPE html>
<html lang="en" data-theme="dark">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{title} — Michel Bot</title>
    <link rel="stylesheet" href="/static/app.css">
</head>
<body>
    <div class="legal-page">
        <nav class="legal-nav" aria-label="Michel Bot">{nav}</nav>
        <main class="legal-text">
{body}        </main>
    </div>
</body>
</html>
"""


def render_page(document: LegalDocument, text: str) -> str:
    """*document*'s page from its Markdown *text*; links between the documents become page links."""
    for other in DOCUMENTS:
        text = text.replace(f"]({other.filename})", f"]({other.path})")
    # A wide table scrolls in its own box on a phone, not the whole page.
    body = (
        _markdown.render(text)
        .replace("<table>", '<div class="legal-table"><table>')
        .replace("</table>", "</table></div>")
    )
    links = ['<a href="/">Michel Bot</a>']
    for other in DOCUMENTS:
        current = ' aria-current="page"' if other is document else ""
        links.append(f'<a href="{other.path}"{current}>{other.title}</a>')
    return _PAGE.format(title=document.title, nav=" ".join(links), body=body)


__all__ = ["DOCUMENTS", "PRIVACY", "TERMS", "LegalDocument", "render_page"]
