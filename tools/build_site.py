#!/usr/bin/env python3
"""Render the static kerthmfy Cydia repo catalog from data/packages.json and docs/Packages.

The generated HTML lives beside the apt metadata so GitHub Pages can serve the
catalog and Cydia can read the same directory as a source. No framework, no
build service: this script is the whole site generator.
"""

import argparse
import html
import json
import shutil
from pathlib import Path
from urllib.parse import quote


# ---------------------------------------------------------------------------
# Data helpers
# ---------------------------------------------------------------------------

def parse_packages(text):
    """Parse Debian Packages text into a list of dictionaries.

    Stanzas are separated by blank lines. A line that starts with a space or
    tab continues the previous field, which is how long Description values are
    encoded in a Packages file.
    """
    packages = []
    current = {}
    last_key = None

    for raw_line in text.splitlines():
        if not raw_line.strip():
            if current:
                packages.append(current)
                current = {}
                last_key = None
            continue

        if raw_line[0] in (" ", "\t"):
            if last_key is None:
                continue
            current[last_key] = current[last_key] + "\n" + raw_line.strip()
            continue

        key, separator, value = raw_line.partition(":")
        if not separator:
            continue
        key = key.strip()
        current[key] = value.strip()
        last_key = key

    if current:
        packages.append(current)

    return packages


def load_manifest(path):
    """Read the hand-curated site manifest."""
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def find_package(manifest, package_id):
    """Return the manifest entry for a package ID, or None."""
    for package in manifest.get("packages", []):
        if package.get("package") == package_id:
            return package
    return None


def format_size(raw_value):
    """Turn a byte count from Packages into a short human-readable size."""
    try:
        size = int(raw_value)
    except (TypeError, ValueError):
        return str(raw_value)

    if size >= 1024 * 1024:
        return "%.1f MB" % (size / (1024.0 * 1024.0))
    return "%d KB" % max(1, int(round(size / 1024.0)))


def escape(value):
    """Escape text for HTML text and attribute contexts."""
    return html.escape(str(value), quote=True)


# ---------------------------------------------------------------------------
# URL helpers
# ---------------------------------------------------------------------------

def site_url(repo, suffix=""):
    """Build an HTTPS site URL, keeping exactly one slash at the join."""
    base = repo.get("https_url", "").rstrip("/") + "/"
    return base + suffix


def install_link(repo):
    """Build the cydia:// share link that adds this source.

    Cydia's apt transport on iOS 6 can read the HTTPS GitHub Pages source even
    though the device's command-line curl only speaks TLS 1.0. The link uses
    the same HTTPS source so Cydia and the catalog stay in sync.
    """
    return (
        "cydia://url/https://cydia.saurik.com/api/share#?source="
        + quote(repo.get("url", ""), safe="")
    )


# ---------------------------------------------------------------------------
# Shared page chrome
# ---------------------------------------------------------------------------

# Cydia loads a package's Depiction URL inside its own navigation controller,
# with its own Install button. Its user agent ends in "Cydia/<version>", so the
# page marks itself before first paint and the stylesheet hides the web-only
# chrome (nav bar, tab bar, install buttons) in that mode.
CYDIA_DETECT = (
    "<script>if(/Cydia\\//.test(navigator.userAgent)){"
    "document.documentElement.className+=' cydia';}</script>"
)


def page_shell(repo, title, description, root, canonical, body, back=None):
    """Wrap page content in the iOS 6 document shell.

    `back` is an optional (href, label) pair rendered as the navigation bar's
    pointed back button, the way a pushed view controller looks on iOS 6.
    """
    repo_name = escape(repo.get("name", "kerthmfy"))
    back_html = ""
    if back:
        back_html = '<a class="bar-btn bar-back" href="%s">%s</a>' % (
            escape(back[0]),
            escape(back[1]),
        )
    return """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta name="format-detection" content="telephone=no">
%(cydia_detect)s
<title>%(title)s</title>
<meta name="description" content="%(description)s">
<link rel="canonical" href="%(canonical)s">
<meta property="og:type" content="website">
<meta property="og:site_name" content="%(repo_name)s">
<meta property="og:title" content="%(title)s">
<meta property="og:description" content="%(description)s">
<meta property="og:url" content="%(canonical)s">
<meta property="og:image" content="%(og_image)s">
<link rel="icon" type="image/png" href="%(root)sfavicon.png">
<link rel="apple-touch-icon" href="%(root)sCydiaIcon.png">
<link rel="stylesheet" href="%(root)sassets/styles.css">
</head>
<body>
<header class="navbar">
  <div class="navbar-inner">
    %(back)s
    <a class="navbar-title" href="%(root)sindex.html">%(repo_name)s</a>
    <a class="bar-btn bar-right" href="%(github)s">GitHub</a>
  </div>
</header>
%(body)s
%(footer)s
<script src="%(root)sassets/app.js"></script>
</body>
</html>
""" % {
        "cydia_detect": CYDIA_DETECT,
        "title": escape(title),
        "description": escape(description),
        "canonical": escape(canonical),
        "repo_name": repo_name,
        "og_image": escape(site_url(repo, "assets/og.png")),
        "root": root,
        "back": back_html,
        "github": escape(repo.get("github", "")),
        "body": body,
        "footer": page_footer(repo, root),
    }


def page_footer(repo, root):
    """Black glossy tab bar, the site's navigation on every width."""
    tabs = [
        ("index.html", "&#8962;", "Home"),
        ("index.html#packages", "&#9638;", "Packages"),
        ("index.html#install", "&#8595;", "Install"),
    ]
    items = "".join(
        '<a class="tab" href="%s%s"><span class="tab-icon">%s</span>%s</a>'
        % (root, href, icon, label)
        for href, icon, label in tabs
    )
    items += (
        '<a class="tab" href="%s"><span class="tab-icon">&lt;/&gt;</span>Source</a>'
        % escape(repo.get("github", ""))
    )
    return """<footer class="tabbar">
  <div class="tabbar-inner">%(items)s</div>
  <p class="tabbar-note">%(name)s &middot; static files, iOS 6 friendly</p>
</footer>""" % {"items": items, "name": escape(repo.get("name", "kerthmfy"))}


def group(cells, label=None, footer=None, label_id=None, extra_class=""):
    """An iOS 6 grouped table section: optional header, cells, footer note.

    `cells` is already-rendered HTML; `label` and `footer` are plain text or
    trusted HTML built by this module.
    """
    html_parts = []
    if label:
        id_attr = ' id="%s"' % label_id if label_id else ""
        html_parts.append('<h2 class="group-label"%s>%s</h2>' % (id_attr, label))
    html_parts.append(
        '<div class="group%s">%s</div>'
        % (" " + extra_class if extra_class else "", cells)
    )
    if footer:
        html_parts.append('<p class="group-footer">%s</p>' % footer)
    return '<section class="group-section">%s</section>' % "\n".join(html_parts)


def value_cell(label, value_html):
    """A Settings-style row: bold label on the left, blue value on the right."""
    return (
        '<div class="cell cell-value"><span class="cell-label">%s</span>'
        '<span class="cell-detail">%s</span></div>' % (escape(label), value_html)
    )


def link_cell(href, label, extra_class=""):
    """A tappable row with a disclosure chevron."""
    return '<a class="cell cell-link%s" href="%s">%s</a>' % (
        " " + extra_class if extra_class else "",
        escape(href),
        escape(label),
    )


def install_section(repo):
    """Source URL with a copy button, the cydia:// shortcut, and manual steps."""
    url = repo.get("url", "")
    cells = (
        '<div class="cell source-cell">'
        '<span class="source-field" id="source-url">%(url)s</span>'
        '<button type="button" class="btn btn-blue btn-small copy-btn" data-copy="%(url)s">Copy</button>'
        "</div>"
        '<a class="cell cell-link cell-action" href="%(link)s">Add to Cydia</a>'
    ) % {"url": escape(url), "link": escape(install_link(repo))}

    steps = [
        "Open <strong>Cydia</strong> and choose <strong>Sources</strong>.",
        "Tap <strong>Edit</strong>, then <strong>Add</strong>.",
        "Enter the source above and tap <strong>Add Source</strong>.",
    ]
    step_cells = "".join(
        '<div class="cell cell-step"><span class="step-number">%d</span>%s</div>'
        % (index + 1, step)
        for index, step in enumerate(steps)
    )
    return (
        group(
            cells,
            label="Add this source",
            label_id="install",
            footer="Add it once. Cydia then offers every package here, updates included.",
        )
        + "\n"
        + group(
            step_cells,
            label="Adding it by hand",
            footer="If Cydia warns that the source is unsigned, tap <strong>Add Anyway</strong>.",
        )
    )


def split_changelog_entry(entry):
    """Split "1.0.5 — text" into ("1.0.5", "text"); no dash means no version."""
    version, separator, text = entry.partition(" — ")
    if not separator:
        return "", entry
    return version.strip(), text.strip()


# ---------------------------------------------------------------------------
# Index page
# ---------------------------------------------------------------------------

def package_row(package, published):
    """One App Store style row in the package table."""
    slug = package.get("slug", "")
    metadata = published.get(package.get("package"), {})
    return """<a class="cell cell-link pkg-row" href="p/%(slug)s/index.html">
      <img class="app-icon" src="%(icon)s" alt="" width="57" height="57">
      <span class="pkg-row-body">
        <span class="pkg-name">%(name)s</span>
        <span class="pkg-tag">%(tag)s</span>
        <span class="pkg-meta">Version %(version)s &middot; %(section)s</span>
      </span>
    </a>""" % {
        "slug": escape(slug),
        "icon": escape(package.get("icon", "")),
        "name": escape(metadata.get("Name", slug)),
        "tag": escape(package.get("tag", "")),
        "version": escape(metadata.get("Version", "")),
        "section": escape(metadata.get("Section", "")),
    }


def index_page(repo, manifest, published):
    """Render the catalog home page."""
    repo_name = escape(repo.get("name", "kerthmfy"))
    packages = manifest.get("packages", [])
    # Featured packages lead the table; the rest keep manifest order.
    ordered = [p for p in packages if p.get("featured")] + [
        p for p in packages if not p.get("featured")
    ]
    if ordered:
        package_cells = "\n".join(package_row(p, published) for p in ordered)
    else:
        package_cells = '<div class="cell cell-empty">No packages have been published yet.</div>'

    body = """<main class="wrap">
  <section class="masthead">
    <img class="app-icon app-icon-lg" src="CydiaIcon.png" alt="" width="96" height="96">
    <h1>%(name)s</h1>
    <p class="tagline">%(tagline)s</p>
  </section>

  %(packages)s

  %(install)s

  <p class="colophon">Every package here is made for iOS 6, with native UIKit controls and no modern runtime dependencies. The source and this catalog are plain static files, so they load quickly even on an iPhone 4S.</p>
</main>""" % {
        "name": repo_name,
        "tagline": escape(repo.get("tagline", "")),
        "packages": group(
            package_cells, label="Packages", label_id="packages", extra_class="pkg-table"
        ),
        "install": install_section(repo),
    }

    return page_shell(
        repo,
        "%s — %s" % (repo.get("name", "kerthmfy"), repo.get("tagline", "")),
        repo.get("tagline", ""),
        "",
        site_url(repo),
        body,
    )


# ---------------------------------------------------------------------------
# Package detail page (also the Cydia depiction)
# ---------------------------------------------------------------------------

def package_page(repo, package, metadata):
    """Render one package page, two directories below the site root.

    The same page is the package's Cydia Depiction. Web-only parts carry the
    `web-only` class so the stylesheet drops them inside Cydia.
    """
    root = "../../"
    slug = package.get("slug", "")
    name = escape(metadata.get("Name", slug))
    version = escape(metadata.get("Version", ""))
    minimum_os = escape(package.get("minimum_os", ""))
    deb_url = root + metadata.get("Filename", "")

    head = """<section class="app-head">
    <img class="app-icon app-icon-lg" src="%(root)s%(icon)s" alt="%(name)s icon" width="96" height="96">
    <div class="app-head-body">
      <h1>%(name)s</h1>
      <p class="app-tag">%(tag)s</p>
      <p class="app-meta">Version %(version)s &middot; %(size)s &middot; iOS %(minimum_os)s+</p>
      <p class="app-buttons web-only">
        <a class="btn btn-green" href="%(install_link)s">Add to Cydia</a>
        <a class="btn btn-blue" href="%(deb_url)s">Download .deb</a>
      </p>
    </div>
  </section>""" % {
        "root": root,
        "icon": escape(package.get("icon", "")),
        "name": name,
        "tag": escape(package.get("tag", "")),
        "version": version,
        "size": escape(format_size(metadata.get("Size", ""))),
        "minimum_os": minimum_os,
        "install_link": escape(install_link(repo)),
        "deb_url": escape(deb_url),
    }

    sections = []

    screenshots = package.get("screenshots", [])
    if screenshots:
        shots = "".join(
            '<img class="shot" src="%s%s" alt="%s screenshot %d">'
            % (root, escape(src), name, index + 1)
            for index, src in enumerate(screenshots)
        )
        sections.append(
            '<section class="group-section"><h2 class="group-label">Screenshots</h2>'
            '<div class="shots">%s</div></section>' % shots
        )

    paragraphs = package.get("description", [])
    if paragraphs:
        prose = "".join("<p>%s</p>" % escape(p) for p in paragraphs)
        sections.append(group('<div class="cell prose">%s</div>' % prose, label="Description"))

    changelog = package.get("changelog", [])
    if changelog:
        entries = ""
        for entry in changelog:
            entry_version, text = split_changelog_entry(entry)
            heading = (
                '<span class="change-version">%s</span>' % escape(entry_version)
                if entry_version
                else ""
            )
            entries += '<div class="cell cell-change">%s<p>%s</p></div>' % (
                heading,
                escape(text),
            )
        sections.append(group(entries, label="Version history"))

    depends = metadata.get("Depends", "")
    info = "".join(
        [
            value_cell("Package", '<span class="mono">%s</span>' % escape(package.get("package", ""))),
            value_cell("Version", version),
            value_cell("Section", escape(metadata.get("Section", ""))),
            value_cell("Size", escape(format_size(metadata.get("Size", "")))),
            value_cell("Requires", escape(depends) if depends else "iOS %s+" % minimum_os),
        ]
    )
    author = metadata.get("Author", "")
    if author:
        info += value_cell("Developer", escape(author))
    sections.append(group(info, label="Information"))

    links = ""
    if package.get("source"):
        links += link_cell(package["source"], "Source code")
    links += link_cell(root + "index.html#install", "Add the %s source" % repo.get("name", "kerthmfy"), "web-only")
    sections.append(group(links, label="Links"))

    body = """<main class="wrap">
  %(head)s

  %(sections)s
</main>""" % {"head": head, "sections": "\n\n  ".join(sections)}

    return page_shell(
        repo,
        "%s %s — %s" % (metadata.get("Name", slug), metadata.get("Version", ""), repo.get("name", "kerthmfy")),
        (paragraphs or [repo.get("tagline", "")])[0],
        root,
        site_url(repo, "p/%s/" % slug),
        body,
        back=(root + "index.html", "Packages"),
    )


def not_found_page(repo):
    """A small 404 that still works without JavaScript.

    GitHub Pages serves this file for missing paths at any depth, so every
    asset and link is absolute instead of relative to the requested path.
    """
    root_url = site_url(repo)
    body = """<main class="wrap">
  <section class="masthead">
    <h1>Page not found</h1>
    <p class="tagline">That page is not part of the %(name)s repo.</p>
  </section>
  %(links)s
</main>""" % {
        "links": group(
            link_cell(root_url + "index.html", "Back to the catalog")
            + link_cell(root_url + "index.html#install", "Add the %s source" % repo.get("name", "kerthmfy"))
        ),
        "name": escape(repo.get("name", "kerthmfy")),
    }
    return page_shell(
        repo,
        "Page not found — %s" % repo.get("name", "kerthmfy"),
        "The requested page was not found in the %s repo." % repo.get("name", "kerthmfy"),
        root_url,
        site_url(repo),
        body,
    )


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def write_site(repo_root):
    """Generate every HTML page and copy the static assets into docs/."""
    root = Path(repo_root).resolve()
    manifest = load_manifest(root / "data" / "packages.json")
    packages_path = root / "docs" / "Packages"
    published = {}
    for stanza in parse_packages(packages_path.read_text(encoding="utf-8")):
        package_id = stanza.get("Package")
        if package_id:
            if package_id in published:
                raise ValueError(
                    "duplicate package %s in docs/Packages; publish only one version"
                    % package_id
                )
            published[package_id] = stanza

    # The manifest is editorial; version/size/filename always come from the
    # generated Packages file so the catalog cannot drift from the archive.
    for package in manifest.get("packages", []):
        package_id = package.get("package", "")
        if package_id not in published:
            raise ValueError(
                "package %s is missing from %s; publish its .deb first"
                % (package_id, packages_path)
            )

    # The reverse check keeps a manually imported .deb from disappearing from
    # the catalog while remaining installable through APT.
    manifest_path = root / "data" / "packages.json"
    manifest_ids = {
        package.get("package", "") for package in manifest.get("packages", [])
    }
    for package_id in published:
        if package_id not in manifest_ids:
            raise ValueError(
                "package %s is in %s but missing from %s; add a manifest entry"
                % (package_id, packages_path, manifest_path)
            )

    # Depiction and Icon URLs are baked into each .deb's control file, so the
    # site must serve exactly those paths. Fail before writing anything if a
    # slug or icon path would leave Cydia pointing at a missing page.
    repo = manifest.get("repo", {})
    for package in manifest.get("packages", []):
        stanza = published[package.get("package", "")]
        expected = {
            "Depiction": site_url(repo, "p/%s/" % package.get("slug", "")),
            "Icon": site_url(repo, package.get("icon", "")),
        }
        for field, url in expected.items():
            actual = stanza.get(field)
            if actual and actual != url:
                raise ValueError(
                    "%s of %s is %s but the site serves %s; fix the slug/icon "
                    "in %s or the .deb control file"
                    % (field, package.get("package"), actual, url, manifest_path)
                )

    assets = root / "docs" / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(root / "site" / "styles.css", assets / "styles.css")
    shutil.copyfile(root / "site" / "app.js", assets / "app.js")

    (root / "docs" / "index.html").write_text(
        index_page(manifest.get("repo", {}), manifest, published), encoding="utf-8"
    )
    (root / "docs" / "404.html").write_text(
        not_found_page(manifest.get("repo", {})), encoding="utf-8"
    )

    # Package pages are generated; prune ones whose package left the manifest.
    pages_root = root / "docs" / "p"
    if pages_root.exists():
        shutil.rmtree(pages_root)

    for package in manifest.get("packages", []):
        page_dir = root / "docs" / "p" / package.get("slug", "")
        page_dir.mkdir(parents=True, exist_ok=True)
        (page_dir / "index.html").write_text(
            package_page(manifest.get("repo", {}), package, published[package["package"]]),
            encoding="utf-8",
        )


def main(argv=None):
    parser = argparse.ArgumentParser(description="Render the kerthmfy repo catalog.")
    parser.add_argument(
        "--repo",
        default=".",
        help="Path to the distribution repo root (default: current directory).",
    )
    args = parser.parse_args(argv)
    write_site(args.repo)
    print("Rendered site from %s" % (Path(args.repo).resolve() / "docs" / "Packages"))


if __name__ == "__main__":
    main()
