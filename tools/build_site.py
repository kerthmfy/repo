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
# chrome (nav bar, install buttons) in that mode.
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
    }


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


def masthead_logo(repo):
    """The repo icon, linked to the owner's personal site when one is set."""
    img = '<img class="app-icon app-icon-lg" src="CydiaIcon.png" alt="%s" width="96" height="96">'
    website = repo.get("website", "")
    if not website:
        return img % ""
    return '<a class="masthead-logo" href="%s" title="%s">%s</a>' % (
        escape(website),
        escape(website),
        img % ("Visit " + escape(repo.get("name", "kerthmfy"))),
    )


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
    %(logo)s
    <h1>%(name)s</h1>
    <p class="tagline">%(tagline)s</p>
  </section>

  %(packages)s

  %(install)s
</main>""" % {
        "name": repo_name,
        "logo": masthead_logo(repo),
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
# Package pages (also the Cydia depiction)
# ---------------------------------------------------------------------------

# Package pages are what Cydia loads as the depiction, over a slow TLS link on
# an iOS 6 device. Each one is a single self-contained document: the styles
# are inline, the page needs no script file, and in Cydia it loads no images
# (the icon is a CSS background on a web-only element, which WebKit does not
# fetch while that element is hidden). Screenshots, the full changelog and app
# install links live on sub-pages that load only when tapped.
DEPICTION_CSS = """
html{-webkit-text-size-adjust:100%}
body{margin:0;padding:0 0 24px;font:15px/1.35 "Helvetica Neue",Helvetica,Arial,sans-serif;color:#000;
background:#d6dbe3 -webkit-repeating-linear-gradient(left,#d6dbe3 0,#d6dbe3 5px,#cfd5de 5px,#cfd5de 7px);}
a{color:#2a5db0;text-decoration:none}
.wrap{max-width:640px;margin:0 auto;padding:6px 9px 0}
.box{display:block;background:#fff;border:1px solid #a9adb3;border-radius:9px;padding:9px 12px;margin:9px 0;
-webkit-box-shadow:0 1px 0 rgba(255,255,255,.7);box-shadow:0 1px 0 rgba(255,255,255,.7)}
.box p{margin:0 0 8px}.box p:last-child{margin-bottom:0}
.dashed{background:#eef0f3;border:1px dashed #9ea3aa}
.ok{background:#e1f5d9;border-color:#9bc48d;font-size:18px;font-weight:bold;padding:12px}
.bad{background:#f8dcdc;border-color:#d28d8d;font-size:16px;font-weight:bold;padding:12px}
.mark{display:inline-block;width:28px;height:28px;margin:-4px 10px -6px 0;border-radius:14px;text-align:center;
font:bold 20px/28px Helvetica,Arial,sans-serif;color:#fff}
.ok .mark{background:#3aa52c}.bad .mark{background:#c23a3a}
.compat{display:none}
.note{margin:6px 0 2px;text-align:center;font-size:12px;color:#333;text-shadow:0 1px 0 rgba(255,255,255,.7)}
h2{margin:18px 10px 0;font-size:19px;color:#4c566c;text-shadow:0 1px 0 #fff}
.ver{font-weight:bold;padding-bottom:7px;margin-bottom:7px;border-bottom:1px dashed #b5b9bf}
.row{position:relative;font-size:17px;font-weight:bold;color:#000;padding:13px 34px 13px 12px}
.row:after{content:"";position:absolute;right:15px;top:50%;width:8px;height:8px;margin-top:-5px;
border-top:3px solid #7f7f7f;border-right:3px solid #7f7f7f;-webkit-transform:rotate(45deg);transform:rotate(45deg)}
.back{color:#2a5db0;padding-right:12px}.back:after{display:none}
.row small{display:block;font-size:13px;font-weight:normal;color:#555}
.kv{display:block;overflow:hidden;padding:3px 0}
.kv b{float:left}.kv span{float:right;color:#385487;text-align:right;max-width:65%}
.head{overflow:hidden;padding:14px 4px 4px}
.icon{float:left;width:72px;height:72px;margin-right:12px;border-radius:14px;background-size:72px 72px;
-webkit-box-shadow:0 1px 3px rgba(0,0,0,.4);box-shadow:0 1px 3px rgba(0,0,0,.4)}
.head h1{margin:6px 0 2px;font-size:22px}.head p{margin:0;color:#444}
.btns{margin:10px 0 0}
.btn{display:inline-block;padding:7px 14px;margin:0 6px 6px 0;border-radius:6px;color:#fff;font-weight:bold;
border:1px solid rgba(0,0,0,.35);background:#2d6fd2}
.btn.green{background:#3d9a30}
.shot{display:block;max-width:100%;margin:10px auto;border-radius:6px}
.mono{font-family:Menlo,Courier,monospace;font-size:12px}
.cydia .web-only{display:none}
"""

# Shows the compatibility box that matches the device's iOS version. Only iOS
# user agents (Cydia, Mobile Safari) carry "OS x_y"; elsewhere nothing shows.
COMPAT_SCRIPT = """<script>(function(){var m=/OS (\\d+)_(\\d+)/.exec(navigator.userAgent),n=document.body.getAttribute('data-min').split('.');
if(!m)return;var ok=+m[1]>+n[0]||(+m[1]==+n[0]&&+m[2]>=+(n[1]||0));
document.getElementById(ok?'compat-ok':'compat-bad').style.display='block';})();</script>"""


def depiction_shell(title, body, min_os="", canonical=""):
    """A self-contained page in Cydia's own depiction style."""
    return """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0">
<meta name="format-detection" content="telephone=no">
%(cydia_detect)s
<title>%(title)s</title>%(canonical)s
<style>%(css)s</style>
</head>
<body data-min="%(min_os)s">
<div class="wrap">
%(body)s
</div>
</body>
</html>
""" % {
        "cydia_detect": CYDIA_DETECT,
        "title": escape(title),
        "canonical": '\n<link rel="canonical" href="%s">' % escape(canonical) if canonical else "",
        "css": DEPICTION_CSS.strip(),
        "min_os": escape(min_os),
        "body": body,
    }


def depiction_row(href, title, subtitle="", extra_class=""):
    """A white tappable box with a disclosure chevron, like Cydia's rows."""
    sub = "<small>%s</small>" % escape(subtitle) if subtitle else ""
    return '<a class="box row%s" href="%s">%s%s</a>' % (
        " " + extra_class if extra_class else "",
        escape(href),
        escape(title),
        sub,
    )


def changelog_box(entry):
    """One changelog entry: version on a dashed rule, then the notes."""
    version, text = split_changelog_entry(entry)
    heading = '<div class="ver">Version %s</div>' % escape(version) if version else ""
    return '<div class="box">%s<p>%s</p></div>' % (heading, escape(text))


def back_link(href, label):
    """Web-only way back; Cydia has its own navigation bar."""
    return '<p class="note web-only"><a href="%s">&lsaquo; %s</a></p>' % (escape(href), escape(label))


def back_row(name):
    """Way back from a sub-page to the package page, shown in Cydia too.

    Cydia opens a depiction's links inside the same page view, where its own
    Back button leaves the package entirely, so sub-pages carry their own.
    """
    return '<a class="box row back" href="../">&lsaquo; Back to %s</a>' % escape(name)


def package_page(repo, package, metadata):
    """Render one package's depiction, two directories below the site root."""
    root = "../../"
    slug = package.get("slug", "")
    name = metadata.get("Name", slug)
    version = metadata.get("Version", "")
    minimum_os = package.get("minimum_os", "")
    deb_url = root + metadata.get("Filename", "")
    parts = []

    # Browser-only header: icon, name and the ways to install.
    parts.append(
        """<div class="head web-only">
<div class="icon" style="background-image:url('%(root)s%(icon)s')"></div>
<h1>%(name)s</h1>
<p>%(tag)s</p>
<p>Version %(version)s &middot; %(size)s</p>
<p class="btns"><a class="btn green" href="%(add)s">Add to Cydia</a><a class="btn" href="%(deb)s">Download .deb</a></p>
</div>"""
        % {
            "root": root,
            "icon": escape(package.get("icon", "")),
            "name": escape(name),
            "tag": escape(package.get("tag", "")),
            "version": escape(version),
            "size": escape(format_size(metadata.get("Size", ""))),
            "add": escape(install_link(repo)),
            "deb": escape(deb_url),
        }
    )

    if minimum_os:
        parts.append(
            '<div class="box ok compat" id="compat-ok"><span class="mark">&#10003;</span>Your device is compatible!</div>'
            '<div class="box bad compat" id="compat-bad"><span class="mark">!</span>Requires iOS %s or later</div>'
            % escape(minimum_os)
        )

    extras = []
    if package.get("app_install"):
        extras.append("app install")
    if package.get("screenshots"):
        extras.append("screenshots")
    if len(package.get("changelog", [])) > 1:
        extras.append("full changelog")
    if extras:
        listed = ", ".join(extras[:-1]) + (" & " if len(extras) > 1 else "") + extras[-1]
        parts.append('<p class="note">%s can be found below</p>' % escape(listed[0].upper() + listed[1:]))

    paragraphs = package.get("description", [])
    if paragraphs:
        parts.append("<h2>Description</h2>")
        parts.append(
            '<div class="box dashed">%s</div>' % "".join("<p>%s</p>" % escape(p) for p in paragraphs)
        )

    changelog = package.get("changelog", [])
    if changelog:
        parts.append("<h2>Changelog</h2>")
        parts.append(changelog_box(changelog[0]))

    rows = []
    if len(changelog) > 1:
        rows.append(depiction_row("changelog/", "View full changelog"))
    if package.get("screenshots"):
        rows.append(depiction_row("screenshots/", "Screenshots", "%d images" % len(package["screenshots"])))
    app = package.get("app_install")
    if app:
        rows.append(depiction_row("install/", app.get("title", "Install the app"), app.get("subtitle", "")))
    if package.get("source"):
        rows.append(depiction_row(package["source"], "Source code", "GitHub"))
    if rows:
        parts.append("\n".join(rows))

    depends = metadata.get("Depends", "")
    info = [
        ("Version", escape(version)),
        ("Size", escape(format_size(metadata.get("Size", "")))),
        ("Requires", escape(depends) if depends else "iOS %s+" % escape(minimum_os)),
    ]
    if metadata.get("Author"):
        info.append(("Developer", escape(metadata["Author"])))
    info.append(("Package", '<span class="mono">%s</span>' % escape(package.get("package", ""))))
    parts.append("<h2>Information</h2>")
    parts.append(
        '<div class="box">%s</div>'
        % "".join('<div class="kv"><b>%s</b><span>%s</span></div>' % (k, v) for k, v in info)
    )

    parts.append(back_link(root + "index.html", "All packages"))
    if minimum_os:
        parts.append(COMPAT_SCRIPT)

    return depiction_shell(
        "%s %s — %s" % (name, version, repo.get("name", "kerthmfy")),
        "\n".join(parts),
        min_os=minimum_os,
        canonical=site_url(repo, "p/%s/" % slug),
    )


def changelog_page(repo, package, metadata):
    """Every changelog entry, newest first."""
    name = metadata.get("Name", package.get("slug", ""))
    body = back_row(name) + "\n<h2>Changelog</h2>\n" + "\n".join(changelog_box(e) for e in package.get("changelog", []))
    return depiction_shell("%s changelog" % name, body)


def screenshots_page(repo, package, metadata):
    """Screenshots, kept off the main depiction so it loads fast."""
    name = metadata.get("Name", package.get("slug", ""))
    shots = "".join(
        '<img class="shot" src="../../../%s" alt="%s screenshot %d">' % (escape(src), escape(name), i + 1)
        for i, src in enumerate(package.get("screenshots", []))
    )
    body = back_row(name) + "\n<h2>Screenshots</h2>\n" + shots
    return depiction_shell("%s screenshots" % name, body)


def app_install_url(repo, package):
    """itms-services link that installs the app from the generated manifest."""
    manifest_url = site_url(repo, "p/%s/install/manifest.plist" % package.get("slug", ""))
    return "itms-services://?action=download-manifest&url=" + quote(manifest_url, safe="")


def app_install_page(repo, package, metadata):
    """A page that installs the original app the package needs.

    The app itself is never hosted here: `ipa_url` points at an existing
    public copy, and this repo serves only the install manifest for it.
    """
    app = package["app_install"]
    name = metadata.get("Name", package.get("slug", ""))
    notes = "".join("<p>%s</p>" % escape(n) for n in app.get("notes", []))
    body = [
        back_row(name),
        "<h2>%s</h2>" % escape(app.get("title", "Install the app")),
        '<div class="box dashed">%s</div>' % notes if notes else "",
    ]
    if app.get("ipa_url"):
        body.append(depiction_row(app_install_url(repo, package), "Install %s %s" % (app["name"], app["version"]),
                                  "Tap, then confirm Install"))
    # Plain links, e.g. to the app or Cydia package that installs the app.
    for link in app.get("links", []):
        body.append(depiction_row(link["href"], link["title"], link.get("subtitle", "")))
    if app.get("source_url"):
        body.append(depiction_row(app["source_url"], "Where the app comes from", app.get("source_name", "")))
    return depiction_shell(app.get("title", "Install the app"), "\n".join(body))


def app_install_manifest(package):
    """The plist that itms-services reads to download and install the IPA."""
    app = package["app_install"]
    return """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>items</key>
  <array>
    <dict>
      <key>assets</key>
      <array>
        <dict>
          <key>kind</key>
          <string>software-package</string>
          <key>url</key>
          <string>%(ipa)s</string>
        </dict>
      </array>
      <key>metadata</key>
      <dict>
        <key>bundle-identifier</key>
        <string>%(bundle)s</string>
        <key>bundle-version</key>
        <string>%(version)s</string>
        <key>kind</key>
        <string>software</string>
        <key>title</key>
        <string>%(name)s</string>
      </dict>
    </dict>
  </array>
</dict>
</plist>
""" % {
        "ipa": escape(app["ipa_url"]),
        "bundle": escape(app["bundle_id"]),
        "version": escape(app["version"]),
        "name": escape(app["name"]),
    }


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
    # A transitional package keeps an old package ID alive just long enough to
    # move existing installs to the new ID: it is empty and depends on the new
    # package. It is listed in the manifest's "transitional" array, has no page
    # of its own, and must point at a package the catalog does list.
    transitional = {}
    for entry in manifest.get("transitional", []):
        old_id, new_id = entry.get("package", ""), entry.get("moved_to", "")
        if new_id not in manifest_ids:
            raise ValueError(
                "transitional package %s moves to %s, which is not in %s"
                % (old_id, new_id, manifest_path)
            )
        stanza = published.get(old_id)
        if stanza is not None and new_id not in stanza.get("Depends", ""):
            raise ValueError(
                "transitional package %s must depend on %s" % (old_id, new_id)
            )
        transitional[old_id] = new_id
    for package_id in published:
        if package_id not in manifest_ids and package_id not in transitional:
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
        metadata = published[package["package"]]
        subpages = []
        if len(package.get("changelog", [])) > 1:
            subpages.append(("changelog", changelog_page))
        if package.get("screenshots"):
            subpages.append(("screenshots", screenshots_page))
        if package.get("app_install"):
            subpages.append(("install", app_install_page))
            if package["app_install"].get("ipa_url"):
                (page_dir / "install").mkdir(parents=True, exist_ok=True)
                (page_dir / "install" / "manifest.plist").write_text(
                    app_install_manifest(package), encoding="utf-8"
                )
        for name, render in subpages:
            (page_dir / name).mkdir(parents=True, exist_ok=True)
            (page_dir / name / "index.html").write_text(
                render(manifest.get("repo", {}), package, metadata), encoding="utf-8"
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
