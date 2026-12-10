#!/usr/bin/env python3
"""Sanity-check the profile before anything is committed.

* every SVG under assets/ is well-formed XML with a viewBox and a <title>
* no scripts, event handlers, foreignObject or external resources inside SVGs
* every local path referenced by README.md exists
Exit code 1 on any problem. Standard library only.
"""
from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NS = "{http://www.w3.org/2000/svg}"
MAX_KB = 120


def check_svg(path: Path) -> list[str]:
    errs = []
    raw = path.read_text(encoding="utf-8")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        return [f"{path}: invalid XML ({e})"]
    if root.tag != f"{NS}svg":
        errs.append(f"{path}: root element is not <svg>")
    if "viewBox" not in root.attrib:
        errs.append(f"{path}: missing viewBox")
    if root.find(f"{NS}title") is None:
        errs.append(f"{path}: missing <title> (accessibility)")
    for el in root.iter():
        tag = el.tag.replace(NS, "")
        if tag in ("script", "foreignObject", "iframe"):
            errs.append(f"{path}: forbidden <{tag}>")
        for k, v in el.attrib.items():
            if k.lower().startswith("on"):
                errs.append(f"{path}: event handler attribute {k}")
            if k.endswith("href") and not v.startswith("#"):
                errs.append(f"{path}: external reference {v}")
    if re.search(r"url\((['\"]?)(https?:|//)", raw) or "@import" in raw:
        errs.append(f"{path}: external url() or @import in CSS")
    if re.search(r"gh[pousr]_[A-Za-z0-9]{20,}|github_pat_", raw):
        errs.append(f"{path}: looks like it contains a token!")
    kb = len(raw.encode()) / 1024
    if kb > MAX_KB:
        errs.append(f"{path}: {kb:.0f} KB is larger than {MAX_KB} KB")
    return errs


def check_readme() -> list[str]:
    readme = ROOT / "README.md"
    if not readme.exists():
        return ["README.md missing"]
    text = readme.read_text(encoding="utf-8")
    refs = re.findall(r'(?:src|href)="(\./[^"#]+|assets/[^"#]+)"', text)
    refs += re.findall(r"\]\((\./[^)#\s]+|assets/[^)#\s]+)\)", text)
    return [f"README.md: missing local file {r}" for r in refs if not (ROOT / r.lstrip("./")).exists()]


def main() -> int:
    svgs = sorted((ROOT / "assets").rglob("*.svg"))
    errs = [e for p in svgs for e in check_svg(p)] + check_readme()
    for e in errs:
        print("✗", e)
    print(f"checked {len(svgs)} SVGs + README: {'OK' if not errs else f'{len(errs)} problem(s)'}")
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
