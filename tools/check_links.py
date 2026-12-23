"""
Check every relative link in the markdown.

Run in CI. A dead link in `README.md` is not cosmetic: that file is packed into the
NuGet package and rendered on nuget.org, so a relative link there resolves against the
gallery and 404s for every visitor.
"""
import re
import sys
import pathlib

root = pathlib.Path(".")
md = [p for p in root.rglob("*.md") if ".git" not in p.parts]
broken = []

for page in md:
    text = page.read_text(encoding="utf-8", errors="replace")
    for m in re.finditer(r"\[([^\]]*)\]\(([^)]+)\)", text):
        label, target = m.group(1), m.group(2)
        if target.startswith(("http://", "https://", "mailto:", "#")):
            continue
        if page == pathlib.Path("README.md"):
            broken.append((str(page), label[:40], target + "  (relative link in the "
                           "packaged README - use an absolute URL)"))
            continue
        path = target.split("#")[0].strip()
        if not path:
            continue
        resolved = (page.parent / path).resolve()
        if not resolved.exists():
            broken.append((str(page), label[:40], target))

print(f"checked {len(md)} markdown files")
for page, label, target in broken:
    print(f"  BROKEN {page}: [{label}]({target})")
print(f"{len(broken)} broken relative links")
sys.exit(1 if broken else 0)
