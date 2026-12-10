#!/usr/bin/env python3
"""Build the static SVGs (banner, footer, link buttons) in the dusk theme.

    python scripts/build_cards.py

Shares its palette and the hiker silhouette with scripts/update_mountain.py.
Standard library only.
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from update_mountain import (CREAM, EMBER, GOLD, MONO, NIGHT, ROSE, SANS, SERIF, SHADE,  # noqa: E402
                             escape, hiker, hiker_defs, pine, sky_defs, txt)

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
MOTION = "@media (prefers-reduced-motion: reduce){*{animation:none!important}}"
BANNER_FX = ("@keyframes flap{to{transform:scaleY(.35)}}.flap{transform-box:fill-box;transform-origin:center;animation:flap .7s ease-in-out infinite alternate}"
             "@keyframes meteor{0%,86%{opacity:0;transform:translate(1080px,40px)}88%{opacity:.9}100%{opacity:0;transform:translate(880px,115px)}}"
             ".meteor{animation:meteor 9s linear infinite;opacity:0}"
             "@keyframes pulse{0%,100%{opacity:.8}50%{opacity:1}}.pulse{animation:pulse 6s ease-in-out infinite}"
             "@keyframes drift{from{transform:translateX(-22px)}to{transform:translateX(22px)}}.drift{animation:drift 20s ease-in-out infinite alternate}")
TW = "@keyframes tw{0%,100%{opacity:.2}50%{opacity:.9}}.tw{animation:tw 5s ease-in-out infinite}"


def svg_doc(w, h, body, title, style=""):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
            f'role="img" aria-label="{escape(title)}">\n<title>{escape(title)}</title>\n'
            f'<style>{style}{MOTION}</style>\n{body}\n</svg>\n')


def write(name, content):
    path = ASSETS / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    print(f"wrote {path.relative_to(ROOT)} ({len(content.encode()) / 1024:.1f} KB)")


def stars(rnd, n, x0, x1, y0, y1):
    return "".join(
        f'<circle cx="{rnd.uniform(x0, x1):.0f}" cy="{rnd.uniform(y0, y1):.0f}" r="{rnd.choice([.6, .8, 1.0])}" '
        f'fill="{CREAM}" fill-opacity="{rnd.uniform(.2, .6):.2f}" class="tw" style="animation-delay:{rnd.uniform(0, 5):.1f}s"/>'
        for _ in range(n))


def banner():
    W, H = 1200, 340
    rnd = random.Random(5)
    o = [f'<defs>{sky_defs(H, "b")}{hiker_defs()}'
         f'<filter id="soft" x="-10%" y="-200%" width="120%" height="500%"><feGaussianBlur stdDeviation="2.5"/></filter>'
         f'<clipPath id="c"><rect width="{W}" height="{H}" rx="16"/></clipPath></defs>',
         f'<g clip-path="url(#c)"><rect width="{W}" height="{H}" fill="url(#bsky)"/>',
         stars(rnd, 34, 0, W, 0, 110)]
    # sun low on the right, sinking behind the ridgeline
    o.append('<circle cx="880" cy="214" r="210" fill="url(#bsun)" class="pulse"/>')
    o.append('<circle cx="880" cy="214" r="34" fill="#FFF1CF" fill-opacity=".95"/>')
    for (x, y, w, op) in [(640, 196, 280, .22), (900, 170, 240, .18), (760, 226, 200, .16)]:
        o.append(f'<ellipse cx="{x + w / 2}" cy="{y}" rx="{w / 2}" ry="3.5" fill="#FFE4E1" fill-opacity="{op}" filter="url(#soft)" class="drift"/>')
    # ranges rise toward the right so the left stays clear for type
    o.append('<path d="M0 312 L300 300 L520 262 L640 214 L720 246 L820 196 L900 236 L1010 186 L1100 228 L1200 204 L1200 340 L0 340 Z" fill="#7F7DB6"/>')
    o.append('<path d="M0 326 L360 316 L560 288 L680 262 L760 286 L880 250 L980 280 L1080 246 L1200 268 L1200 340 L0 340 Z" fill="#46508A"/>')
    o.append(f'<path d="M0 334 L420 328 L640 312 L820 300 L960 286 L1060 296 L1200 290 L1200 340 L0 340 Z" fill="{SHADE}"/>')
    for x in (700, 742, 1150, 1176):
        o.append(pine(x, 316 if x < 1000 else 300, .6, "#0F1530"))
    o.append(hiker(960, 287, 0.66, facing=-1, walking=False, lamp=False))
    # birds drifting across the dusk sky
    flock = "".join(f'<path class="flap" style="animation-delay:{d}s" transform="translate({dx},{dy}) scale({sc})" d="M-6 0 Q-3 -3.5 0 0 Q3 -3.5 6 0"/>'
                    for dx, dy, sc, d in [(0, 0, 1, 0), (16, 7, .8, .3), (-14, 9, .7, .5), (30, -4, .6, .15)])
    o.append(f'<g fill="none" stroke="#1E2A55" stroke-width="1.5" stroke-linecap="round">{flock}'
             f'<animateMotion dur="48s" repeatCount="indefinite" path="M-80 170 C320 120 760 190 1300 120"/></g>')
    # occasional shooting star
    o.append(f'<line class="meteor" x1="0" y1="0" x2="70" y2="-26" stroke="{CREAM}" stroke-width="1.4" stroke-linecap="round"/>')
    # type
    o.append(txt(72, 78, "pune, india  ·  backend & distributed systems", 12, GOLD, MONO, 500, extra='letter-spacing="2"'))
    o.append(txt(70, 150, "Pranav Deshpande", 60, CREAM, SERIF, 500))
    o.append(f'<rect x="72" y="170" width="64" height="2" fill="{GOLD}"/>')
    o.append(txt(72, 206, "Full Stack Developer  ·  Backend & Distributed Systems", 19, CREAM, SANS, 400, extra='fill-opacity=".92"'))
    o.append(txt(72, 238, "Go  ·  Kafka  ·  Microservices  ·  Cloud  ·  AI/LLMs", 14, ROSE, MONO, 400))
    o.append(txt(72, 280, "Building systems. Solving problems. Climbing higher.", 15, CREAM, SERIF, 400,
                 extra='font-style="italic" fill-opacity=".8"'))
    o.append('</g>')
    write("banner.svg", svg_doc(W, H, "\n".join(o),
                                "Pranav Deshpande — Full Stack Developer, Backend and Distributed Systems", TW + BANNER_FX))


def footer():
    W, H = 1000, 130
    rnd = random.Random(9)
    o = [f'<defs>{sky_defs(H, "f")}<clipPath id="c"><rect width="{W}" height="{H}" rx="14"/></clipPath></defs>',
         f'<g clip-path="url(#c)"><rect width="{W}" height="{H}" fill="url(#fsky)"/>', stars(rnd, 18, 0, W, 0, 40),
         '<circle cx="500" cy="122" r="130" fill="url(#fsun)"/>',
         '<circle cx="500" cy="118" r="24" fill="#FFF1CF" fill-opacity=".95"/>',
         '<path d="M0 116 L180 96 L320 108 L450 84 L520 98 L640 80 L780 104 L1000 92 L1000 130 L0 130 Z" fill="#46508A"/>',
         f'<path d="M0 124 L300 118 L560 110 L760 118 L1000 112 L1000 130 L0 130 Z" fill="{SHADE}"/>',
         txt(500, 54, "Still climbing. Still building. Still learning.", 19, CREAM, SERIF, 400, "middle",
             'font-style="italic"'),
         '</g>']
    write("footer.svg", svg_doc(W, H, "\n".join(o), "Still climbing. Still building. Still learning.", TW))


def links():
    for name, label in [("linkedin", "LinkedIn"), ("leetcode", "LeetCode"), ("email", "Email")]:
        w, h = int(len(label) * 8 + 48), 34
        body = (f'<rect x=".75" y=".75" width="{w - 1.5}" height="{h - 1.5}" rx="17" fill="{NIGHT}" stroke="{EMBER}" stroke-opacity=".7"/>'
                f'<circle cx="18" cy="17" r="3" fill="{GOLD}"/>'
                + txt(30, 21.5, label, 13, CREAM, SANS, 500))
        write(f"links/{name}.svg", svg_doc(w, h, body, label))


if __name__ == "__main__":
    banner()
    footer()
    links()
