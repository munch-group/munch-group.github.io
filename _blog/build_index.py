"""Quarto post-render script: publish the blog and build its index for Jekyll.

1. Mirrors the Quarto output (_blog/_site/) to ../blog/, served at /blog/.
   ../blog/ is generated: it is replaced on every render.
2. Reads every rendered post (posts/<name>/index.html) and writes
   ../_data/blog_posts.json, which ../blog.md loops over to show the listing.

Metadata comes from the rendered HTML, so it works for .qmd, .md and .ipynb
posts alike and uses Quarto's own resolution of dates, authors and images:

  title        <h1 class="title">
  date         <meta name="dcterms.date">
  author(s)    <meta name="author">
  categories   <div class="quarto-category">
  description  `description:` from the front matter, else the first paragraph
  image        `image:` from the front matter (og:image), else the first image

Draft posts (`draft: true`, which Quarto renders as an empty page) are left
out. The redirect page Quarto writes to index.html when a site has no index
page is not published, so that the Jekyll listing page (blog.md, permalink
/blog/) is what is served at /blog/.
"""

import json
import posixpath
import shutil
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
SITE_ROOT = HERE.parent
QUARTO_OUT = HERE / "_site"              # Quarto output-dir
PUBLISH_DIR = SITE_ROOT / "blog"         # what GitHub Pages serves ...
URL_PREFIX = "/blog/"                    # ... at this URL
DATA_FILE = SITE_ROOT / "_data" / "blog_posts.json"
EXCERPT_CHARS = 280

SOURCE_NAMES = ("index.qmd", "index.md", "index.ipynb")


class PostParser(HTMLParser):
    """Collects the bits of a rendered Quarto post that the listing needs."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta = {}
        self.authors = []
        self.title = ""
        self.categories = []
        self.first_image = None
        self.first_paragraph = ""
        self.draft = False
        self.has_main = False

        self._stack = []          # open tags, to know where we are
        self._capture = None      # "title" | "category" | "paragraph"
        self._buffer = []

    # -- helpers ------------------------------------------------------------
    def _inside(self, tag, attr=None, value=None):
        for t, a in self._stack:
            if t != tag:
                continue
            if attr is None:
                return True
            if value in (a.get(attr) or "").split():
                return True
            if attr == "id" and a.get("id") == value:
                return True
        return False

    def _in_body_text(self):
        return (self._inside("main")
                and not self._inside("header", "id", "title-block-header"))

    # -- parser callbacks ---------------------------------------------------
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "meta":
            key = a.get("name") or a.get("property")
            if key == "author":
                self.authors.append(a.get("content", ""))
            elif key == "quarto:status" and a.get("content") == "draft":
                self.draft = True
            elif key:
                self.meta.setdefault(key, a.get("content", ""))
            return
        if tag in ("img", "br", "hr", "link", "input", "source", "col", "wbr"):
            if (tag == "img" and self.first_image is None
                    and self._in_body_text() and a.get("src")):
                self.first_image = a["src"]
            return

        self._stack.append((tag, a))
        if tag == "main":
            self.has_main = True
        classes = (a.get("class") or "").split()
        if self._capture is None:
            if tag == "h1" and "title" in classes:
                self._capture, self._buffer = "title", []
            elif tag == "div" and "quarto-category" in classes:
                self._capture, self._buffer = "category", []
            elif (tag == "p" and not self.first_paragraph
                  and self._in_body_text()):
                self._capture, self._buffer = "paragraph", []

    def handle_endtag(self, tag):
        # pop up to and including the matching tag (tolerates sloppy HTML)
        for i in range(len(self._stack) - 1, -1, -1):
            if self._stack[i][0] == tag:
                del self._stack[i:]
                break
        else:
            return
        if self._capture and tag in ("h1", "div", "p"):
            closing = {"title": "h1", "category": "div", "paragraph": "p"}
            if closing[self._capture] != tag:
                return
            text = " ".join("".join(self._buffer).split())
            if self._capture == "title":
                self.title = text
            elif self._capture == "category" and text:
                self.categories.append(text)
            elif self._capture == "paragraph":
                self.first_paragraph = text   # empty for image-only <p>
            self._capture = None

    def handle_data(self, data):
        if self._capture:
            self._buffer.append(data)


def excerpt(text, limit=EXCERPT_CHARS):
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].rstrip(",;:.-–— ")
    return cut + "…"


def image_url(parser, post_url):
    """Site-root-relative URL of the post's preview image, or None."""
    og = parser.meta.get("og:image")
    if og:
        path = urlparse(og).path
        return path if path.startswith(URL_PREFIX) else og
    src = parser.first_image
    if not src:
        return None
    if urlparse(src).scheme or src.startswith("/"):
        return src
    return posixpath.normpath(posixpath.join(post_url, src))


def read_post(html_file):
    parser = PostParser()
    parser.feed(html_file.read_text(encoding="utf-8"))
    if parser.draft or not parser.has_main:   # drafts render as empty pages
        return None
    rel = html_file.parent.relative_to(PUBLISH_DIR).as_posix()
    url = f"{URL_PREFIX}{rel}/"
    description = parser.meta.get("description") or parser.first_paragraph
    return {
        "title": parser.title or html_file.parent.name,
        "date": parser.meta.get("dcterms.date", ""),
        "author": ", ".join(a for a in parser.authors if a),
        "categories": parser.categories,
        "description": excerpt(description),
        "image": image_url(parser, url),
        "url": url,
    }


def is_redirect(path):
    return (path.name == "index.html" and path.parent == QUARTO_OUT
            and 'http-equiv="refresh"' in path.read_text(encoding="utf-8"))


def publish():
    """Replace ../blog/ with a copy of _site/ (minus Quarto's redirect page)."""
    if not QUARTO_OUT.is_dir():
        raise SystemExit(f"build_index.py: {QUARTO_OUT} not found")
    if PUBLISH_DIR.exists():
        # Safety: only ever replace a folder this script generated before.
        if not (PUBLISH_DIR / "site_libs").is_dir():
            raise SystemExit(
                f"build_index.py: refusing to replace {PUBLISH_DIR}: it does "
                "not look like rendered Quarto output (no site_libs/).")
        shutil.rmtree(PUBLISH_DIR)
    shutil.copytree(QUARTO_OUT, PUBLISH_DIR,
                    ignore=lambda d, names: [n for n in names
                                             if is_redirect(Path(d) / n)])


def main():
    publish()

    posts = []
    for src_dir in sorted((HERE / "posts").iterdir()):
        if not src_dir.is_dir() or src_dir.name.startswith(("_", ".")):
            continue
        if not any((src_dir / n).exists() for n in SOURCE_NAMES):
            continue
        html_file = PUBLISH_DIR / "posts" / src_dir.name / "index.html"
        if not html_file.exists():
            print(f"build_index.py: skipping {src_dir.name} (not rendered)")
            continue
        post = read_post(html_file)
        if post is not None:
            posts.append(post)

    posts.sort(key=lambda p: (p["date"], p["title"]), reverse=True)

    DATA_FILE.parent.mkdir(exist_ok=True)
    DATA_FILE.write_text(json.dumps(posts, indent=2, ensure_ascii=False) + "\n",
                         encoding="utf-8")
    print(f"build_index.py: wrote {len(posts)} posts to "
          f"{DATA_FILE.relative_to(SITE_ROOT)}")


if __name__ == "__main__":
    main()
