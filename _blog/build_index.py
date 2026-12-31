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
  more         whether the post has more than the listing shows, so that the
               listing adds "Read more": true if the description was
               shortened, if the body has text beyond it, more than one image,
               or a code block, table, video or embedded frame. Setting
               `read-more: true` or `read-more: false` in the front matter
               overrides this; with false the description is never shortened.

Draft posts are left out: every post in posts/drafts/ (posts/drafts/
_metadata.yml gives them `draft: true`), and any other post with `draft: true`.
With `draft-mode: unlinked` in _quarto.yml Quarto renders them in full, so they
can be viewed at their URL; this script then adds
<meta name="robots" content="noindex"> to them so that search engines do not
index them. A post in posts/drafts/<name>/ is published at posts/<name>/, the
URL it keeps when moved to posts/<name>/, so moving a post out of the drafts
folder only adds it to the listing. Two posts of the same name in posts/ and
posts/drafts/ stop the render. Link to other posts with project-root paths
such as [walls](/posts/walls/index.qmd): they resolve from either folder,
whereas ../walls/index.qmd does not resolve from the drafts folder.

The redirect page Quarto writes to index.html when a site has no index page
is not published, so that the Jekyll listing page (blog.md, permalink
/blog/) is what is served at /blog/.

3. Makes each post's listing thumbnail: a 3:2 JPEG, at most 640 px wide,
   cropped from the post's image and written next to the published post as
   listing-thumb.jpg. The listing and the post's link preview (og:image) both
   use it. The image may be a file of the post or an http(s) URL; downloaded
   images are cached in _blog/.thumb-cache/. Two optional front-matter fields
   control the crop:

     thumbnail-focus: "50% 0%"   the point kept in the middle of the crop, as
                                 "x% y%" from the top left, or keywords (top,
                                 bottom, left, right, center, e.g. "top left").
                                 The crop is kept inside the image, so "50% 0%"
                                 takes the top of the image. Default: center.
     thumbnail-zoom: 1.5         1 is the largest 3:2 crop that fits in the
                                 image; 2 shows half its width. Default: 1.

   If a thumbnail cannot be made, the listing falls back to the image itself.
"""

import hashlib
import json
import posixpath
import re
import shutil
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlparse

import yaml
from PIL import Image, ImageOps

HERE = Path(__file__).resolve().parent
SITE_ROOT = HERE.parent
QUARTO_OUT = HERE / "_site"              # Quarto output-dir
PUBLISH_DIR = SITE_ROOT / "blog"         # what GitHub Pages serves ...
URL_PREFIX = "/blog/"                    # ... at this URL
DATA_FILE = SITE_ROOT / "_data" / "blog_posts.json"
EXCERPT_CHARS = 280

SOURCE_NAMES = ("index.qmd", "index.md", "index.ipynb")

# posts/drafts/<name>/ holds draft posts; they are published at posts/<name>/.
DRAFTS = "drafts"

# Body elements that mean a post has more to see than the listing's snippet.
RICH_TAGS = ("pre", "table", "iframe", "video", "audio", "embed", "object")

# Listing thumbnails. The name must not start with "_": Jekyll skips such files.
THUMB_NAME = "listing-thumb.jpg"
THUMB_RATIO = 3 / 2                      # width / height
THUMB_MAX_WIDTH = 640
THUMB_CACHE = HERE / ".thumb-cache"      # downloaded remote images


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
        self.body_text = []       # all text of the post body
        self.body_images = 0
        self.body_rich = False    # code block, table, video, embedded frame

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
        if self._in_body_text():
            if tag == "img":
                self.body_images += 1
            elif tag in RICH_TAGS:
                self.body_rich = True
        if tag in ("img", "br", "hr", "link", "input", "source", "col", "wbr",
                   "embed"):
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
        if (self._in_body_text() and not self._inside("script")
                and not self._inside("style")):
            self.body_text.append(data)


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


def compact(text):
    return "".join(text.split())


def has_more(parser, description):
    """True if the post body holds more than the description shows."""
    if parser.body_images > 1 or parser.body_rich:
        return True
    body = compact("".join(parser.body_text))
    return bool(body) and body != compact(description)


NOINDEX = '<meta name="robots" content="noindex">'


def mark_noindex(html_file):
    """Ask search engines not to index a (draft) page."""
    html = html_file.read_text(encoding="utf-8")
    if NOINDEX in html:
        return
    html, n = re.subn(r"<head[^>]*>", lambda m: m.group(0) + "\n" + NOINDEX,
                      html, count=1)
    if n:
        html_file.write_text(html, encoding="utf-8")


def read_post(html_file, meta):
    parser = PostParser()
    parser.feed(html_file.read_text(encoding="utf-8"))
    if parser.draft:
        if parser.has_main:       # rendered in full (draft-mode: unlinked)
            mark_noindex(html_file)
        return None
    if not parser.has_main:
        return None
    rel = html_file.parent.relative_to(PUBLISH_DIR).as_posix()
    url = f"{URL_PREFIX}{rel}/"
    description = parser.meta.get("description") or parser.first_paragraph
    shown = excerpt(description)
    more = shown != description or has_more(parser, description)
    override = meta.get("read-more")
    if isinstance(override, bool):
        more = override
    elif override is not None:
        warn(html_file.parent.name, f"bad read-more {override!r} (must be "
                                    "true or false); deciding automatically")
    if not more:
        shown = description       # nothing more to read: show all of it
    return {
        "title": parser.title or html_file.parent.name,
        "date": parser.meta.get("dcterms.date", ""),
        "author": ", ".join(a for a in parser.authors if a),
        "categories": parser.categories,
        "description": shown,
        "more": more,
        "image": image_url(parser, url),
        "url": url,
    }


# -- listing thumbnails -----------------------------------------------------

def warn(post_name, message):
    print(f"build_index.py: {post_name}: {message}")


def front_matter(src_dir):
    """The YAML front matter of a post's source file, as a dict."""
    for name in SOURCE_NAMES:
        path = src_dir / name
        if not path.exists():
            continue
        if name.endswith(".ipynb"):   # front matter is the first, raw, cell
            cells = json.loads(path.read_text(encoding="utf-8")).get("cells")
            if not cells or cells[0].get("cell_type") != "raw":
                return {}
            source = cells[0].get("source", "")
            text = "".join(source) if isinstance(source, list) else source
        else:
            text = path.read_text(encoding="utf-8")
        m = re.match(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(\r?\n|\Z)", text, re.S)
        if not m:
            return {}
        data = yaml.safe_load(m.group(1))
        return data if isinstance(data, dict) else {}
    return {}


def parse_focus(value):
    """`thumbnail-focus` as fractions (fx, fy) of the image width and height."""
    if value is None:
        return 0.5, 0.5
    tokens = str(value).lower().split()
    if not 1 <= len(tokens) <= 2:
        raise ValueError
    if all(t.endswith("%") for t in tokens):
        values = [float(t[:-1]) / 100 for t in tokens]
        fx, fy = values if len(values) == 2 else (values[0], 0.5)
    else:
        fx = fy = 0.5
        for t in tokens:
            if t in ("left", "right"):
                fx = 0.0 if t == "left" else 1.0
            elif t in ("top", "bottom"):
                fy = 0.0 if t == "top" else 1.0
            elif t != "center":
                raise ValueError
    if not (0 <= fx <= 1 and 0 <= fy <= 1):
        raise ValueError
    return fx, fy


def parse_zoom(value):
    """`thumbnail-zoom` as a number >= 1."""
    if value is None:
        return 1.0
    zoom = float(value)
    if not zoom >= 1:
        raise ValueError
    return zoom


def crop_box(width, height, fx, fy, zoom):
    """The 3:2 box to crop: centred on the focus point, kept inside the image."""
    crop_w = min(width, height * THUMB_RATIO) / zoom
    crop_h = crop_w / THUMB_RATIO
    left = min(max(fx * width - crop_w / 2, 0), width - crop_w)
    top = min(max(fy * height - crop_h / 2, 0), height - crop_h)
    return (round(left), round(top), round(left + crop_w), round(top + crop_h))


def fetch(url):
    """Path of a local copy of a remote image, downloading it once."""
    THUMB_CACHE.mkdir(exist_ok=True)
    path = THUMB_CACHE / hashlib.sha256(url.encode("utf-8")).hexdigest()[:32]
    if not path.exists():
        request = urllib.request.Request(
            url, headers={"User-Agent": "blog-thumbnail-builder"})
        with urllib.request.urlopen(request, timeout=30) as response:
            data = response.read()
        partial = path.with_suffix(".part")
        partial.write_bytes(data)
        partial.replace(path)
    return path


def source_image(image):
    """Local file for a listing image URL (site-root path or http(s) URL)."""
    if image.startswith(URL_PREFIX):
        path = PUBLISH_DIR / unquote(image[len(URL_PREFIX):])
        if not path.is_file():
            raise FileNotFoundError(f"{path} not found")
        return path
    if urlparse(image).scheme in ("http", "https"):
        return fetch(image)
    raise ValueError(f"cannot locate image {image!r}")


def make_thumbnail(src, dest, fx, fy, zoom):
    """Write the cropped JPEG thumbnail; return its (width, height)."""
    with Image.open(src) as opened:
        im = ImageOps.exif_transpose(opened)
        if im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info:
            rgba = im.convert("RGBA")             # flatten onto white
            im = Image.new("RGB", rgba.size, "white")
            im.paste(rgba, mask=rgba.getchannel("A"))
        else:
            im = im.convert("RGB")
        im = im.crop(crop_box(im.width, im.height, fx, fy, zoom))
        if im.width > THUMB_MAX_WIDTH:
            im = im.resize((THUMB_MAX_WIDTH, round(THUMB_MAX_WIDTH / THUMB_RATIO)),
                           Image.Resampling.LANCZOS)
        im.save(dest, "JPEG", quality=85, optimize=True, progressive=True)
        return im.size


def site_url():
    config = yaml.safe_load((HERE / "_quarto.yml").read_text(encoding="utf-8"))
    return (config.get("website") or {}).get("site-url", "")


def set_preview_image(html_file, image_url, size):
    """Point the post's link-preview meta tags at the thumbnail."""
    values = {"og:image": image_url, "twitter:image": image_url,
              "og:image:width": str(size[0]), "og:image:height": str(size[1]),
              "twitter:image-width": str(size[0]),
              "twitter:image-height": str(size[1])}
    html = html_file.read_text(encoding="utf-8")
    for key, value in values.items():
        html = re.sub(
            r'(<meta (?:property|name)="' + re.escape(key) + r'" content=")[^"]*(")',
            lambda m: m.group(1) + value + m.group(2), html)
    html_file.write_text(html, encoding="utf-8")


def add_thumbnail(post, meta, src_dir, html_file, base_url):
    """Make the post's listing thumbnail and point post["image"] at it."""
    if not post["image"]:
        return
    name = src_dir.name
    try:
        fx, fy = parse_focus(meta.get("thumbnail-focus"))
    except ValueError:
        warn(name, f"bad thumbnail-focus {meta.get('thumbnail-focus')!r}; "
                   "using center")
        fx, fy = 0.5, 0.5
    try:
        zoom = parse_zoom(meta.get("thumbnail-zoom"))
    except (TypeError, ValueError):
        warn(name, f"bad thumbnail-zoom {meta.get('thumbnail-zoom')!r} "
                   "(must be a number >= 1); using 1")
        zoom = 1.0
    try:
        size = make_thumbnail(source_image(post["image"]),
                              html_file.parent / THUMB_NAME, fx, fy, zoom)
    except Exception as e:   # never fail the render over a thumbnail
        warn(name, f"no thumbnail made ({e}); listing uses the image as is")
        return
    post["image"] = post["url"] + THUMB_NAME
    set_preview_image(html_file, urljoin(base_url, post["image"]), size)


def is_redirect(path):
    return (path.name == "index.html" and path.parent == QUARTO_OUT
            and 'http-equiv="refresh"' in path.read_text(encoding="utf-8"))


# -- the drafts folder ------------------------------------------------------
#
# Quarto publishes posts/drafts/<name>/ at posts/drafts/<name>/. After copying
# the output, the pages are moved to posts/<name>/, where the post will also be
# once it leaves the drafts folder, and their relative links are rewritten for
# the new place. Links in other pages that point into posts/drafts/<name>/ are
# rewritten to posts/<name>/ as well.

LINK_ATTR = re.compile(r'(\s(?:href|src|poster)=")([^"]*)(")')


def post_dirs(folder):
    """Post folders (holding an index source file) directly in `folder`."""
    if not folder.is_dir():
        return []
    return [d for d in sorted(folder.iterdir())
            if d.is_dir() and not d.name.startswith(("_", "."))
            and any((d / n).exists() for n in SOURCE_NAMES)]


def check_drafts():
    """Stop before publishing if the drafts folder would clash with posts."""
    posts = HERE / "posts"
    if any((posts / DRAFTS / n).exists() for n in SOURCE_NAMES):
        raise SystemExit(f"build_index.py: posts/{DRAFTS}/ holds the draft "
                         "posts and cannot itself be a post.")
    published = {d.name for d in post_dirs(posts)}
    clashes = [d.name for d in post_dirs(posts / DRAFTS) if d.name in published]
    if clashes:
        raise SystemExit(
            "build_index.py: these posts are both in posts/ and in "
            f"posts/{DRAFTS}/, which would publish them at the same URL: "
            + ", ".join(clashes) + ". Remove one of each pair.")


def undraft_path(path):
    """Map posts/drafts/<name>/... to posts/<name>/... (site-relative).

    Every name is mapped, draft or not: nothing else is published under
    posts/drafts/, and a draft's old-style link ../walls/ means posts/walls/.
    """
    parts = path.split("/")
    if len(parts) >= 3 and parts[0] == "posts" and parts[1] == DRAFTS:
        return "/".join(["posts"] + parts[2:])
    return path


def relink(url, old_dir, new_dir):
    """A relative URL of a page moved from old_dir to new_dir, rewritten."""
    if (not url or url.startswith(("#", "?", "/")) or urlparse(url).scheme):
        return url
    path, tail = re.match(r"([^?#]*)(.*)", url, re.S).groups()
    if not path:
        return url
    target = posixpath.normpath(posixpath.join(old_dir, path))
    moved = undraft_path(target)
    if old_dir == new_dir and moved == target:
        return url                        # nothing about this link changes
    new_path = posixpath.relpath(moved, new_dir)
    if path.endswith("/") and not new_path.endswith("/"):
        new_path += "/"
    return new_path + tail


def relocate_drafts():
    """Move published drafts from posts/drafts/<name>/ to posts/<name>/."""
    drafts_out = PUBLISH_DIR / "posts" / DRAFTS
    names = {d.name for d in post_dirs(HERE / "posts" / DRAFTS)}
    if not names or not drafts_out.is_dir():
        return
    for page in PUBLISH_DIR.rglob("*.html"):
        old_dir = page.parent.relative_to(PUBLISH_DIR).as_posix()
        new_dir = undraft_path(old_dir)
        html = page.read_text(encoding="utf-8")
        new = LINK_ATTR.sub(lambda m: m.group(1) + relink(
            m.group(2), old_dir, new_dir) + m.group(3), html)
        for name in names:                 # absolute URLs (e.g. og:image)
            new = new.replace(f"{URL_PREFIX}posts/{DRAFTS}/{name}/",
                              f"{URL_PREFIX}posts/{name}/")
        if new != html:
            page.write_text(new, encoding="utf-8")
    for name in names:
        src = drafts_out / name
        if src.is_dir():
            src.rename(PUBLISH_DIR / "posts" / name)
    try:
        drafts_out.rmdir()                 # only if nothing else is left
    except OSError:
        pass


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
    relocate_drafts()


def main():
    check_drafts()
    publish()

    base_url = site_url()
    posts = []
    for src_dir in post_dirs(HERE / "posts"):
        html_file = PUBLISH_DIR / "posts" / src_dir.name / "index.html"
        if not html_file.exists():
            print(f"build_index.py: skipping {src_dir.name} (not rendered)")
            continue
        try:
            meta = front_matter(src_dir)
        except (OSError, ValueError, yaml.YAMLError) as e:
            warn(src_dir.name, f"could not read front matter ({e}); "
                               "using defaults")
            meta = {}
        post = read_post(html_file, meta)
        if post is not None:
            add_thumbnail(post, meta, src_dir, html_file, base_url)
            posts.append(post)

    # Posts in the drafts folder are never listed, whatever their metadata.
    for src_dir in post_dirs(HERE / "posts" / DRAFTS):
        html_file = PUBLISH_DIR / "posts" / src_dir.name / "index.html"
        if html_file.exists():
            mark_noindex(html_file)

    posts.sort(key=lambda p: (p["date"], p["title"]), reverse=True)

    DATA_FILE.parent.mkdir(exist_ok=True)
    DATA_FILE.write_text(json.dumps(posts, indent=2, ensure_ascii=False) + "\n",
                         encoding="utf-8")
    print(f"build_index.py: wrote {len(posts)} posts to "
          f"{DATA_FILE.relative_to(SITE_ROOT)}")


if __name__ == "__main__":
    main()
