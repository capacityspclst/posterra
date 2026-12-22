"""Build the Posterra Studio frontend from Langflow's bundled frontend.

Runs in an init container that uses the same Langflow image. It copies the
built frontend to a writable folder, adds the Posterra theme and brand files, and
patches index.html (title, favicon, stylesheets). Langflow then serves that
folder (LANGFLOW_FRONTEND_PATH). Nothing in Langflow's code changes, so an
upgrade only needs a new image tag.

  python overlay.py <brand-dir> <out-dir> <product-name> [<fonts-dir>]

<brand-dir> holds posterra-theme.css, studio.css, posterra-mark.svg, posterra-mark-dark.svg
and, optionally, studio.js. They are served under /posterra/. <fonts-dir>, when
given and not empty, holds the theme's fonts (copied from the Posterra image),
served under /fonts/ where posterra-theme.css looks for them.
"""

from __future__ import annotations

import hashlib
import html
import re
import shutil
import sys
from pathlib import Path


def langflow_frontend() -> Path:
    """Where Langflow's built frontend is, found without importing Langflow."""
    import importlib.util

    # find_spec does not import Langflow (which is slow and loads ML libraries).
    spec = importlib.util.find_spec("langflow")
    if spec is None or not spec.submodule_search_locations:
        sys.exit("Langflow is not installed in this image")
    path = Path(next(iter(spec.submodule_search_locations))) / "frontend"
    if not (path / "index.html").exists():
        sys.exit(f"Langflow frontend not found at {path}")
    return path


def main() -> None:
    """Build Studio's branded frontend: copy Langflow's frontend to the output folder,
    add the Posterra theme, fonts and script, and put the product name in the page.
    """
    brand, out, product = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
    fonts = Path(sys.argv[4]) if len(sys.argv) > 4 else None
    src = langflow_frontend()
    if out.exists():
        for child in out.iterdir():
            shutil.rmtree(child) if child.is_dir() else child.unlink()
    out.mkdir(parents=True, exist_ok=True)
    # Copy children one by one: the output folder is a volume mount whose own
    # permissions cannot be changed.
    for child in src.iterdir():
        if child.is_dir():
            shutil.copytree(child, out / child.name, copy_function=shutil.copyfile)
        else:
            shutil.copyfile(child, out / child.name)

    posterra = out / "posterra"
    posterra.mkdir(exist_ok=True)
    for f in brand.iterdir():
        if f.is_file():
            shutil.copyfile(f, posterra / f.name)
    if fonts and fonts.is_dir():
        (out / "fonts").mkdir(exist_ok=True)
        for f in fonts.iterdir():
            if f.is_file():
                shutil.copyfile(f, out / "fonts" / f.name)

    def url(name: str) -> str:
        # A content hash in the URL: index.html is never cached, so browsers
        # fetch a brand file again as soon as it changes (they otherwise keep
        # an old studio.js for hours, since Langflow sends no Cache-Control).
        """The URL for a brand file with a hash of its content, so browsers fetch it
        again when it changes.
        """
        digest = hashlib.sha256((posterra / name).read_bytes()).hexdigest()[:12]
        return f"./posterra/{name}?v={digest}"

    index = out / "index.html"
    page = index.read_text()
    page = re.sub(r"<title>.*?</title>", f"<title>{html.escape(product)}</title>", page, flags=re.S)
    icon = '<link rel="icon" type="image/svg+xml" href="./posterra/posterra-mark.svg" />'
    page = re.sub(r'<link rel="icon"[^>]*>', icon, page)
    # Langflow's own font import is replaced by the theme's (loaded in posterra-theme.css).
    page = re.sub(r'<link\s+href="https://fonts.googleapis.com/css2\?family=Chivo[^>]*>', "", page, flags=re.S)
    extra = [
        f'<link rel="stylesheet" href="{url("posterra-theme.css")}">',
        f'<link rel="stylesheet" href="{url("studio.css")}">',
    ]
    if (posterra / "studio.js").exists():
        extra.append(f'<script defer src="{url("studio.js")}"></script>')
    # After Langflow's stylesheet, so the Posterra tokens win.
    page = page.replace("</head>", "    " + "\n    ".join(extra) + "\n  </head>", 1)
    index.write_text(page)

    manifest = out / "manifest.json"
    if manifest.exists():
        text = manifest.read_text()
        text = re.sub(r'"(short_name|name)"\s*:\s*"[^"]*"', lambda m: f'"{m.group(1)}": "{product}"', text)
        manifest.write_text(text)
    print(f"Posterra Studio frontend ready in {out} (from {src})")


if __name__ == "__main__":
    main()
