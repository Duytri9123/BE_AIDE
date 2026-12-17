"""Clean and simplify article HTML before storing or rendering it."""
from urllib.parse import urlparse

import bleach
from bs4 import BeautifulSoup, NavigableString


ALLOWED_TAGS = {"p", "br", "h2", "h3", "h4", "ul", "ol", "li", "strong", "b", "em", "i", "blockquote", "table", "thead", "tbody", "tr", "th", "td", "a", "img", "figure", "figcaption", "span", "div"}
ALLOWED_ATTRS = {
    "a": ["href", "title"],
    "img": ["src", "alt", "title", "width", "height"],
    "td": ["colspan", "rowspan"],
    "th": ["colspan", "rowspan"],
}


def _sanitize_html_common(value: str | None, *, allow_external_links: bool = False) -> str:
    if not value:
        return ""
    pre_soup = BeautifulSoup(value, "html.parser")
    for dangerous in pre_soup.find_all(["script", "style", "noscript"]):
        dangerous.decompose()
    clean = bleach.clean(
        str(pre_soup), tags=ALLOWED_TAGS, attributes=ALLOWED_ATTRS,
        protocols={"http", "https"}, strip=True,
    )
    soup = BeautifulSoup(clean, "html.parser")
    while wrappers := soup.find_all(["span", "div"]):
        for tag in wrappers:
            if tag.parent is not None:
                tag.unwrap()
    for tag in list(soup.find_all(["b", "i"])):
        tag.name = {"b": "strong", "i": "em"}[tag.name]
    for heading in soup.find_all(["h2", "h3", "h4"]):
        for child in list(heading.find_all(["strong", "em"])):
            child.unwrap()
    for img in list(soup.find_all("img")):
        src = img.get("src", "").strip()
        parsed_img = urlparse(src)
        if not (src.startswith("/") or parsed_img.scheme in {"http", "https"}):
            img.decompose()
    for a in soup.find_all("a"):
        href = a.get("href", "").strip()
        parsed = urlparse(href)
        if not href or "\\" in href:
            a.unwrap()
            continue
        if parsed.scheme or parsed.netloc:
            if allow_external_links and parsed.scheme in {"http", "https"}:
                a["target"] = "_blank"
                a["rel"] = "noopener noreferrer"
            else:
                a.unwrap()
    for tag in list(soup.find_all(["p", "li", "h2", "h3", "h4"])):
        if not tag.get_text(strip=True) and not tag.find("img"):
            tag.decompose()
    return "\n".join(str(node).strip() for node in soup.contents if not isinstance(node, NavigableString) or node.strip()).strip()


def normalize_article_html(value: str | None) -> str:
    return _sanitize_html_common(value, allow_external_links=False)


def normalize_notification_html(value: str | None) -> str:
    return _sanitize_html_common(value, allow_external_links=True)


def extract_plain_excerpt(html_or_text: str | None, max_len: int = 240) -> str:
    """Extract clean plain-text excerpt from rich HTML or text for compact previews."""
    if not html_or_text:
        return ""
    soup = BeautifulSoup(html_or_text, "html.parser")
    block_tags = ("h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "blockquote", "tr")
    lines: list[str] = []
    for el in soup.find_all(block_tags):
        if el.find(block_tags):
            continue
        line = " ".join(el.get_text(" ", strip=True).split())
        if not line:
            continue
        if el.name == "li" and not line.startswith(("•", "-", "*", "✨", "🔹", "✅", "🚀", "📌", "⚡")):
            line = f"• {line}"
        lines.append(line)
    if lines:
        text = "\n".join(lines)
    else:
        text = "\n".join(" ".join(part.split()) for part in soup.get_text("\n", strip=True).splitlines() if part.strip())
    if len(text) <= max_len:
        return text
    truncated = text[: max_len - 1].rstrip()
    if " " in truncated:
        last_space = truncated.rfind(" ")
        last_nl = truncated.rfind("\n")
        cut = max(last_space, last_nl)
        if cut > max_len // 2:
            truncated = truncated[:cut].rstrip()
    return truncated + "…"
