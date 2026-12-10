#!/usr/bin/env python3
"""The Climb: turn real GitHub data into assets/mountain.svg, assets/stats.svg and assets/skyline.svg.

How progress works
------------------
* Source: GitHub's own contribution calendar (GraphQL `contributionCalendar`), every
  year since the account was created. This counts commits, PRs, issues, reviews and
  repo creation the same way your profile graph does. Nothing is fabricated.
* Model: cumulative, all-time. Progress only ever goes up; a quiet week means the
  climber rests at camp, never slides down.
* Spike guard: each day counts for at most DAILY_CAP "steps", so one giant bulk-commit
  day can't teleport the climber up the mountain. The raw total is still displayed.
* High-water mark: if GitHub later reports fewer contributions (e.g. a repo was
  deleted), the climber keeps their last position instead of jumping back.
* Milestones are fixed step thresholds; between them the climber moves smoothly along
  the trail. Same input data → byte-identical SVG (no timestamps, seeded randomness).

Usage
-----
    GH_TOKEN=... python scripts/update_mountain.py --user prannavdeshpande
    python scripts/update_mountain.py --demo 900 --out /tmp/preview.svg   # local preview

Standard library only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import random
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "assets" / "mountain.svg"
DEFAULT_STATE = ROOT / "assets" / "climb.json"
API = "https://api.github.com/graphql"

DAILY_CAP = 20  # max steps any single day can contribute

# name, steps needed, trail vertex index, label offset (dx, dy), label anchor
MILESTONES = [
    ("Base Camp", 0, 0, (-14, 4), "end"),
    ("Camp I", 250, 2, (26, 4), "start"),
    ("Camp II", 700, 4, (26, 4), "start"),
    ("Camp III", 1400, 6, (26, 4), "start"),
    ("Summit", 2500, 8, (0, -46), "middle"),
]


# Switchback trail from base camp (index 0) to the peak (index 8).
TRAIL = [(205, 498), (520, 474), (770, 424), (440, 364), (728, 304),
         (520, 248), (692, 192), (600, 146), (640, 98)]

# ── 1. data ────────────────────────────────────────────────────────────────
class FetchError(RuntimeError):
    pass


def graphql(token: str, query: str, variables: dict) -> dict:
    body = json.dumps({"query": query, "variables": variables}).encode()
    last = None
    for attempt in range(3):
        req = urllib.request.Request(API, data=body, method="POST", headers={
            "Authorization": f"bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "the-climb-mountain-generator",
        })
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.load(resp)
            if data.get("errors"):
                raise FetchError("GraphQL error: " + "; ".join(e.get("message", "?") for e in data["errors"]))
            return data["data"]
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}"
            if e.code in (401, 403, 404):  # auth problems won't fix themselves
                break
        except (urllib.error.URLError, TimeoutError) as e:
            last = str(e)
        time.sleep(2 ** attempt * 2)
    raise FetchError(f"GitHub API request failed: {last}")


def fetch_calendar(user: str, token: str) -> tuple[dict[str, int], dict]:
    """Return ({YYYY-MM-DD: count} since the account was created, repo/language extras). 2 requests."""
    meta = graphql(token, """query($u:String!){user(login:$u){
      contributionsCollection{contributionYears}
      repositories(first:100, ownerAffiliations:OWNER, isFork:false, privacy:PUBLIC){
        totalCount nodes{stargazerCount languages(first:8, orderBy:{field:SIZE, direction:DESC}){edges{size node{name}}}}}
    }}""", {"u": user})
    if not meta.get("user"):
        raise FetchError(f"user '{user}' not found")
    years = sorted(meta["user"]["contributionsCollection"]["contributionYears"])
    extras = summarize_repos(meta["user"]["repositories"])
    if not years:
        return {}, extras
    fields = "\n".join(
        f'y{y}: contributionsCollection(from:"{y}-01-01T00:00:00Z", to:"{y}-12-31T23:59:59Z")'
        "{contributionCalendar{weeks{contributionDays{date contributionCount}}}}" for y in years)
    data = graphql(token, f"query($u:String!){{user(login:$u){{{fields}}}}}", {"u": user})
    days: dict[str, int] = {}
    for y in years:
        for week in data["user"][f"y{y}"]["contributionCalendar"]["weeks"]:
            for d in week["contributionDays"]:
                days[d["date"]] = max(days.get(d["date"], 0), int(d["contributionCount"]))
    return days, extras


def summarize_repos(repos: dict) -> dict:
    """Public repo count, stars, and top-5 languages by bytes (rest folded into 'Other')."""
    sizes: dict[str, int] = {}
    stars = 0
    for r in repos.get("nodes") or []:
        stars += r.get("stargazerCount", 0)
        for e in r["languages"]["edges"]:
            sizes[e["node"]["name"]] = sizes.get(e["node"]["name"], 0) + e["size"]
    tot = sum(sizes.values()) or 1
    ranked = sorted(sizes.items(), key=lambda kv: (-kv[1], kv[0]))
    langs = [(n, round(100 * v / tot, 1)) for n, v in ranked[:5]]
    rest = round(100 - sum(p for _, p in langs), 1)
    if len(ranked) > 5 and rest > 0:
        langs.append(("Other", rest))
    return {"repos": repos.get("totalCount", 0), "stars": stars, "languages": langs}


def demo_calendar(total: int, today: dt.date) -> dict[str, int]:
    """Synthetic data for local previews only (never used by the workflow)."""
    rnd = random.Random(total)
    days, left, d = {}, total, today
    while left > 0:
        c = min(left, rnd.choice([0, 0, 1, 2, 3, 4, 6, 9]))
        days[d.isoformat()] = c
        left -= c
        d -= dt.timedelta(days=1)
    return days


# ── 2. progress model ──────────────────────────────────────────────────────
def compute(days: dict[str, int], today: dt.date, prev: dict | None) -> dict:
    dates = sorted(k for k in days if k <= today.isoformat())
    counts = [days[k] for k in dates]
    total = sum(counts)
    steps = sum(min(c, DAILY_CAP) for c in counts)
    hw = max(steps, int((prev or {}).get("steps_high_water", 0)))

    # streaks: the calendar has every day (zeros included); today only counts once it has activity
    cur, d = 0, today
    if days.get(d.isoformat(), 0) == 0:
        d -= dt.timedelta(days=1)
    while days.get(d.isoformat(), 0) > 0:
        cur += 1
        d -= dt.timedelta(days=1)
    longest = run = 0
    for c in counts:
        run = run + 1 if c > 0 else 0
        longest = max(longest, run)
    cutoff = (today - dt.timedelta(days=364)).isoformat()
    year = sum(c for k, c in zip(dates, counts) if k >= cutoff)
    week = sum(c for k, c in zip(dates, counts) if k >= (today - dt.timedelta(days=6)).isoformat())

    # checkpoint + fraction between checkpoints
    ck = max(i for i, m in enumerate(MILESTONES) if hw >= m[1])
    if ck == len(MILESTONES) - 1:
        seg = 1.0
        nxt = None
    else:
        lo, hi = MILESTONES[ck][1], MILESTONES[ck + 1][1]
        seg = (hw - lo) / (hi - lo)
        nxt = (MILESTONES[ck + 1][0], hi - hw)
    return {
        "synced": True, "total": total, "steps": steps, "steps_high_water": hw,
        "last_365": year, "last_7": week, "current_streak": cur, "longest_streak": longest,
        "active_days": sum(1 for c in counts if c > 0), "checkpoint": ck, "segment": seg,
        "next": nxt, "percent": round(100 * min(hw / MILESTONES[-1][1], 1.0)),
    }


# ── 3. geometry ────────────────────────────────────────────────────────────
def catmull(points, n=24):
    """Dense smooth polyline through points; remembers where each vertex lands."""
    out, marks = [], []
    p = [points[0]] + points + [points[-1]]
    for i in range(1, len(p) - 2):
        marks.append(len(out))
        p0, p1, p2, p3 = p[i - 1], p[i], p[i + 1], p[i + 2]
        for s in range(n):
            t = s / n
            t2, t3 = t * t, t * t * t
            out.append(tuple(0.5 * ((2 * p1[k]) + (-p0[k] + p2[k]) * t + (2 * p0[k] - 5 * p1[k] + 4 * p2[k] - p3[k]) * t2
                                    + (-p0[k] + 3 * p1[k] - 3 * p2[k] + p3[k]) * t3) for k in (0, 1)))
    marks.append(len(out))
    out.append(points[-1])
    return out, marks


def cumlen(pts):
    acc = [0.0]
    for a, b in zip(pts, pts[1:]):
        acc.append(acc[-1] + math.dist(a, b))
    return acc


def point_at(pts, acc, length):
    length = max(0.0, min(length, acc[-1]))
    for i in range(1, len(acc)):
        if acc[i] >= length:
            seg = acc[i] - acc[i - 1] or 1
            t = (length - acc[i - 1]) / seg
            (x1, y1), (x2, y2) = pts[i - 1], pts[i]
            return (x1 + (x2 - x1) * t, y1 + (y2 - y1) * t), i
    return pts[-1], len(pts) - 1


def d_of(pts):
    return "M" + " L".join(f"{x:.1f} {y:.1f}" for x, y in pts)


# ── 4. render ──────────────────────────────────────────────────────────────
# Dusk palette
NIGHT, PLUM, WINE, CORAL, EMBER, GOLD = "#0E1836", "#283A6E", "#6E6AA6", "#E8A0A6", "#F7B88E", "#FFE3AE"
CREAM, ROSE, SHADE = "#FFF7EC", "#C3C9E6", "#0F1428"
SERIF = "'Iowan Old Style','Palatino Linotype',Palatino,'Book Antiqua',Georgia,serif"
MONO = "'JetBrains Mono','SF Mono',ui-monospace,Menlo,Consolas,monospace"
SANS = "'Inter','Segoe UI',system-ui,-apple-system,Helvetica,Arial,sans-serif"


def txt(x, y, s, size=13, fill=CREAM, family=MONO, weight=400, anchor="start", extra=""):
    return (f'<text x="{x:.1f}" y="{y:.1f}" font-family="{family}" font-size="{size}" font-weight="{weight}" '
            f'fill="{fill}" text-anchor="{anchor}" {extra}>{escape(s)}</text>')


def hiker_defs(uid="h"):
    """One light source for the whole figure (userSpaceOnUse), so the body reads as a single lit form.
    Two versions because the figure is mirrored when walking left."""
    def g(gid, flip):
        x1, x2 = ("13", "-13") if flip else ("-13", "13")
        return (f'<linearGradient id="{gid}" gradientUnits="userSpaceOnUse" x1="{x1}" y1="0" x2="{x2}" y2="0">'
                f'<stop offset="0" stop-color="#FFC9A8"/><stop offset=".16" stop-color="#B48AA8"/>'
                f'<stop offset=".4" stop-color="#2E3462"/><stop offset="1" stop-color="#151B38"/></linearGradient>')
    return (g(f"{uid}litL", False) + g(f"{uid}litR", True)
            + f'<linearGradient id="{uid}beam" gradientUnits="userSpaceOnUse" x1="8" y1="0" x2="36" y2="0">'
              f'<stop offset="0" stop-color="#FFF4D6" stop-opacity=".5"/><stop offset="1" stop-color="#FFF4D6" stop-opacity="0"/></linearGradient>')


# walk cycle: knee, ankle, toe relative to the hip at (0,-20); one leg is half a cycle behind the other
_LEG = {
    "front": ((4.0, -11.0), (7.6, -1.0), (10.6, -0.8)),
    "mid": ((1.8, -10.6), (0.6, -0.8), (3.8, -0.8)),
    "back": ((-2.6, -10.6), (-6.8, -2.6), (-4.2, -0.6)),
    "swing": ((4.8, -13.2), (1.4, -6.4), (4.2, -6.2)),
}
_ARM = {  # elbow, hand (shoulder at 1.6,-32); pole tip follows the hand
    "fwd": ((5.2, -27.4), (8.8, -23.6), (13.2, 0)),
    "mid": ((3.8, -27.0), (6.0, -23.0), (10.0, -1.6)),
    "back": ((2.4, -26.8), (3.0, -22.6), (6.6, 0)),
}


def _leg(p):
    (k, a, t) = _LEG[p]
    return f"M0 -20 L{k[0]} {k[1]} L{a[0]} {a[1]} L{t[0]} {t[1]}"


def _arm(p):
    (e, h, _) = _ARM[p]
    return f"M1.6 -32 L{e[0]} {e[1]} L{h[0]} {h[1]}"


def _pole(p):
    (_, h, t) = _ARM[p]
    return f"M{h[0]} {h[1]} L{t[0]} {t[1]}"


def _anim(frames, fn, dur):
    vals = ";".join(fn(f) for f in frames)
    return (f'<animate attributeName="d" dur="{dur}s" repeatCount="indefinite" calcMode="spline" '
            f'keyTimes="0;.25;.5;.75;1" keySplines=".4 0 .6 1;.4 0 .6 1;.4 0 .6 1;.4 0 .6 1" values="{vals}"/>')


def hiker(x, y, scale=1.0, uid="h", facing=1, sun_left=True, walking=True, lamp=True):
    """A walking hiker, feet at (x, y). Lit from the sun's side, casts a soft shadow away from it."""
    dur = 1.15
    lit = f"url(#{uid}litL)" if (facing == 1) == sun_left else f"url(#{uid}litR)"
    leg_c = "#1E1029"
    l1 = ["front", "mid", "back", "swing", "front"]
    l2 = ["back", "swing", "front", "mid", "back"]
    arm = ["back", "mid", "fwd", "mid", "back"]

    def path(frames, fn, w, color):
        first = fn(frames[0])
        anim = _anim(frames, fn, dur) if walking else ""
        return (f'<path d="{first}" fill="none" stroke="{color}" stroke-width="{w}" '
                f'stroke-linecap="round" stroke-linejoin="round">{anim}</path>')

    body = (
        # far leg sits behind, a shade darker
        path(l2, _leg, 3.6, "#10152C")
        # backpack resting on the back, rolled mat on top
        + f'<path d="M-2.6 -34.8 C-6.8 -35.6 -9.8 -33.4 -10 -29.6 L-10.2 -23.2 C-10 -21 -8.4 -20.2 -6.2 -20.4 L-2.4 -21.2 Z" fill="{lit}"/>'
        + f'<rect x="-10.4" y="-38.2" width="8.4" height="3.8" rx="1.9" fill="{lit}"/>'
        # torso (jacket), leaning into the slope
        + f'<path d="M-4 -33.4 C-1.4 -36.2 4 -35.8 5.8 -32.4 L5 -24 C4.6 -21 3.4 -19.2 1.4 -18.8 L-2.6 -19 '
          f'C-4.2 -20.4 -4.8 -23 -4.8 -26.4 Z" fill="{lit}"/>'
        # neck + head + beanie
        + f'<path d="M2.4 -35.4 L5.4 -35.6 L5.6 -34 L2.6 -33.6 Z" fill="{lit}"/>'
        + f'<circle cx="4.6" cy="-38.8" r="3.4" fill="{lit}"/>'
        + f'<path d="M1.1 -39.6 C1.3 -43.6 7.5 -44 8.2 -40 Z" fill="#1C2246"/>'
        # near leg, then arm and pole in front of the body
        + path(l1, _leg, 3.9, "#181E3C")
        + path(arm, _pole, 1.1, "#6A7098")
        + path(arm, _arm, 2.5, "#222A50")
    )
    if lamp:
        body += (f'<path d="M7.8 -39.4 L36 -47 L36 -31 Z" fill="url(#{uid}beam)" class="lamp"/>'
                 f'<circle cx="7.9" cy="-39.4" r=".9" fill="#FFF4D6"/>')
    bob = '<animateTransform attributeName="transform" type="translate" values="0 0;0 -0.7;0 0" dur="%.3fs" repeatCount="indefinite"/>' % (dur / 2)
    shadow_dx = 9 if sun_left else -9
    return (f'<ellipse cx="{x + shadow_dx * scale:.1f}" cy="{y + .6:.1f}" rx="{15 * scale:.1f}" ry="{1.9 * scale:.1f}" fill="#0A0E20" fill-opacity=".5"/>'
            f'<g transform="translate({x:.1f},{y:.1f}) scale({scale * facing:.3f},{scale:.3f})">'
            f'<g>{bob if walking else ""}{body}</g></g>')


def pine(x, y, s, shade):
    return (f'<path d="M{x} {y - 34 * s:.1f} L{x + 10 * s:.1f} {y - 15 * s:.1f} L{x + 5 * s:.1f} {y - 15 * s:.1f} '
            f'L{x + 14 * s:.1f} {y:.1f} L{x - 14 * s:.1f} {y:.1f} L{x - 5 * s:.1f} {y - 15 * s:.1f} '
            f'L{x - 10 * s:.1f} {y - 15 * s:.1f} Z" fill="{shade}"/>')


def sky_defs(h, uid="s"):
    return f'''<linearGradient id="{uid}sky" x1="0" y1="0" x2="0" y2="1">
<stop offset="0" stop-color="{NIGHT}"/><stop offset=".34" stop-color="{PLUM}"/><stop offset=".58" stop-color="{WINE}"/>
<stop offset=".76" stop-color="{CORAL}"/><stop offset=".88" stop-color="{EMBER}"/><stop offset="1" stop-color="{GOLD}"/></linearGradient>
<radialGradient id="{uid}sun" cx=".5" cy=".5" r=".5"><stop offset="0" stop-color="#FFF2D0" stop-opacity=".95"/>
<stop offset=".25" stop-color="{GOLD}" stop-opacity=".55"/><stop offset="1" stop-color="{EMBER}" stop-opacity="0"/></radialGradient>'''


def render(stats: dict) -> str:
    W, H = 1000, 540
    rnd = random.Random(42)
    synced = stats.get("synced", False)
    pts, marks = catmull(TRAIL)
    acc = cumlen(pts)
    ck = stats.get("checkpoint", 0)
    if ck == len(MILESTONES) - 1:
        pos_len = acc[-1]
    else:
        a, b = acc[marks[MILESTONES[ck][2]]], acc[marks[MILESTONES[ck + 1][2]]]
        pos_len = a + (b - a) * stats.get("segment", 0.0)
    (cx, cy), cut = point_at(pts, acc, pos_len)
    walked = pts[:cut] + [(cx, cy)]

    o = [f'''<defs>
{sky_defs(H)}
<linearGradient id="litface" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#5C6098"/><stop offset="1" stop-color="#9C8FC4"/></linearGradient>
<linearGradient id="darkface" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#3A4478"/><stop offset="1" stop-color="#262E5A"/></linearGradient>
<linearGradient id="haze" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{EMBER}" stop-opacity="0"/><stop offset="1" stop-color="{EMBER}" stop-opacity=".28"/></linearGradient>
<radialGradient id="halo" cx=".5" cy=".5" r=".5"><stop offset="0" stop-color="{GOLD}" stop-opacity=".35"/><stop offset="1" stop-color="{GOLD}" stop-opacity="0"/></radialGradient>
<filter id="glow" x="-20%" y="-20%" width="140%" height="140%"><feGaussianBlur stdDeviation="2.4" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
{hiker_defs()}
<filter id="soft" x="-10%" y="-200%" width="120%" height="500%"><feGaussianBlur stdDeviation="2.5"/></filter>
<clipPath id="card"><rect width="{W}" height="{H}" rx="16"/></clipPath>
</defs>
<g clip-path="url(#card)">
<rect width="{W}" height="{H}" fill="url(#ssky)"/>''']
    # a few early stars, only in the dark upper sky
    for _ in range(40):
        x, y = rnd.uniform(0, W), rnd.uniform(0, 140)
        o.append(f'<circle cx="{x:.0f}" cy="{y:.0f}" r="{rnd.choice([.6, .8, 1.0])}" fill="{CREAM}" '
                 f'fill-opacity="{rnd.uniform(.2, .6):.2f}" class="tw" style="animation-delay:{rnd.uniform(0, 5):.1f}s"/>')
    # setting sun, low on the left
    o.append(f'<circle cx="905" cy="330" r="230" fill="url(#ssun)" class="pulse"/>')
    o.append(f'<circle cx="905" cy="330" r="38" fill="#FFF1CF" fill-opacity=".95"/>')
    # thin sunset cloud streaks
    for (x, y, w, op) in [(80, 300, 260, .16), (360, 262, 300, .12), (720, 318, 240, .14), (560, 352, 200, .10)]:
        o.append(f'<ellipse class="drift" cx="{x + w / 2}" cy="{y}" rx="{w / 2}" ry="4" fill="#FFE4E1" fill-opacity="{op * 1.6:.2f}" filter="url(#soft)"/>')
    # far ranges with haze
    o.append(f'<path d="M0 410 L120 330 L230 372 L360 300 L470 360 L600 318 L760 370 L880 300 L1000 340 L1000 540 L0 540 Z" fill="#7F7DB6"/>')
    o.append(f'<path d="M0 450 L110 395 L210 425 L330 372 L430 418 L860 420 L950 380 L1000 400 L1000 540 L0 540 Z" fill="#46508A"/>')
    o.append(f'<rect y="330" width="{W}" height="140" fill="url(#haze)"/>')
    # the mountain: sun-lit west face, shadowed east face, lit snow
    o.append('<path d="M100 540 L120 520 L640 92 L1000 470 L1000 540 Z" fill="url(#darkface)"/>')
    o.append('<path d="M640 92 L1000 470 L1000 540 L700 540 L760 430 L690 330 L735 238 L668 170 Z" fill="url(#litface)"/>')
    o.append('<path d="M640 92 L606 122 L622 121 L612 140 L634 128 L646 143 L656 127 L676 136 L664 112 Z" fill="#FFE6D6"/>')
    o.append('<path d="M640 92 L664 112 L676 136 L656 127 L648 118 Z" fill="#FFF4EA"/>')
    # trail
    o.append(f'<path d="{d_of(pts)}" fill="none" stroke="{CREAM}" stroke-opacity=".38" stroke-width="1.6" stroke-dasharray="2 6" stroke-linecap="round"/>')
    if synced and len(walked) > 1:
        o.append(f'<path d="{d_of(walked)}" fill="none" stroke="{GOLD}" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" filter="url(#glow)"/>')
        # light running up the walked trail toward the climber
        o.append(f'<path d="{d_of(walked)}" fill="none" stroke="#FFF4D6" stroke-width="2.4" stroke-linecap="round" '
                 f'stroke-dasharray="4 26" class="flow"/>')
    # milestones
    for i, (name, need, vi, (dx, dy), anchor) in enumerate(MILESTONES):
        mx, my = pts[marks[vi]]
        reached = synced and ck >= i
        if i == len(MILESTONES) - 1:
            o.append(f'<line x1="{mx}" y1="{my}" x2="{mx}" y2="{my - 26}" stroke="{CREAM}" stroke-width="1.4"/>'
                     f'<path d="M{mx} {my - 26} L{mx + 18} {my - 21.5} L{mx} {my - 16} Z" fill="{GOLD if reached else CREAM}" fill-opacity="{1 if reached else .75}" class="wave"/>')
        else:
            o.append(f'<rect x="{mx - 4:.1f}" y="{my - 4:.1f}" width="8" height="8" transform="rotate(45 {mx:.1f} {my:.1f})" '
                     f'fill="{GOLD if reached else SHADE}" stroke="{GOLD if reached else ROSE}" stroke-opacity="{1 if reached else .7}" stroke-width="1.4"/>')
        o.append(txt(mx + dx, my + dy, name.upper(), 10.5, CREAM, MONO, 600, anchor,
                     f'letter-spacing="2" fill-opacity="{1 if reached else .6}"'))
        o.append(txt(mx + dx, my + dy + 14, "start" if need == 0 else f"{need:,}+ contributions", 9.5, ROSE, MONO, 400, anchor,
                     f'fill-opacity="{.85 if reached else .5}"'))
    # foreground ridge with pines, in silhouette
    o.append(f'<path d="M0 520 Q160 500 320 514 T640 520 T1000 508 L1000 540 L0 540 Z" fill="{SHADE}"/>')
    for _ in range(30):
        x = rnd.uniform(0, 1000)
        if 160 < x < 250:
            continue
        o.append(pine(round(x), round(rnd.uniform(524, 548)), rnd.uniform(.55, 1.1), rnd.choice(["#0F1530", "#131A38", "#0C1128"])))
    # the climber
    (ax, ay), (bx, by) = pts[max(cut - 2, 0)], pts[min(cut + 1, len(pts) - 1)]
    o.append(hiker(cx, cy, 1.3, facing=1 if bx >= ax else -1, sun_left=False, walking=synced and ck < len(MILESTONES) - 1))
    o.append(f'<line class="meteor" x1="0" y1="0" x2="64" y2="-24" stroke="{CREAM}" stroke-width="1.3" stroke-linecap="round"/>')
    # minimal HUD in the dark upper sky
    o.append(txt(40, 52, "THE CLIMB", 11, GOLD, MONO, 600, extra='letter-spacing="4"'))
    if synced:
        pct = stats["percent"]
        o.append(txt(40, 86, MILESTONES[ck][0], 26, CREAM, SERIF, 500))
        o.append(f'<rect x="40" y="102" width="200" height="2" fill="{CREAM}" fill-opacity=".2"/>')
        o.append(f'<rect x="40" y="101" width="{max(3, 2 * pct):.1f}" height="4" rx="2" fill="{GOLD}"/>')
        o.append(txt(250, 106, f"{pct}%", 11, CREAM, MONO, 600))
        o.append(txt(40, 130, f"{stats['total']:,} contributions", 12, ROSE))
        o.append(txt(40, 149, f"streak {stats['current_streak']}d · longest {stats['longest_streak']}d", 12, ROSE))
        nxt = stats["next"]
        o.append(txt(40, 168, f"{nxt[1]:,} more to {nxt[0]}" if nxt else "summit reached", 12, ROSE, extra='fill-opacity=".75"'))
    else:
        o.append(txt(40, 86, "Base camp", 26, CREAM, SERIF, 500))
        o.append(txt(40, 116, "awaiting first sync", 12, ROSE))
    o.append(txt(W - 32, H - 14, "one commit at a time. one step closer to the summit.", 11, CREAM, MONO, 400, "end", 'fill-opacity=".55"'))
    o.append('</g>')

    style = ("@keyframes tw{0%,100%{opacity:.2}50%{opacity:.9}}.tw{animation:tw 5s ease-in-out infinite}"
             "@keyframes pulse{0%,100%{opacity:.85}50%{opacity:1}}.pulse{animation:pulse 6s ease-in-out infinite}"
             "@keyframes drift{from{transform:translateX(-18px)}to{transform:translateX(18px)}}.drift{animation:drift 22s ease-in-out infinite alternate}"
             "@keyframes lamp{0%,100%{opacity:.75}50%{opacity:1}}.lamp{animation:lamp 3s ease-in-out infinite}"
             "@keyframes flow{to{stroke-dashoffset:-30}}.flow{animation:flow 1.6s linear infinite}"
             "@keyframes meteor{0%,88%{opacity:0;transform:translate(900px,40px)}90%{opacity:.9}100%{opacity:0;transform:translate(720px,110px)}}"
             ".meteor{animation:meteor 11s linear infinite;opacity:0}"
             "@keyframes wave{0%,100%{transform:skewY(0)}50%{transform:skewY(-7deg)}}"
             ".wave{transform-box:fill-box;transform-origin:left center;animation:wave 2.6s ease-in-out infinite}"
             "@media (prefers-reduced-motion: reduce){*{animation:none!important}}")
    label = (f"The Climb: a hiker at {MILESTONES[ck][0]}, {stats['percent']}% of the way up a mountain at sunrise, "
             f"{stats['total']} contributions all-time" if synced else "The Climb: a hiker at base camp, awaiting first sync")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" '
            f'aria-label="{escape(label)}">\n<title>{escape(label)}</title>\n<style>{style}</style>\n'
            + "\n".join(o) + "\n</svg>\n")


# ── 4b. sunset-skin stats card + year skyline ──────────────────────────────
LANG_TONES = [GOLD, EMBER, CORAL, "#A98CD6", "#6F8FE0", ROSE]
CARD_BG = "#141C3A"


def _card(W, H, uid):
    return (f'<defs><linearGradient id="{uid}bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#1C2750"/>'
            f'<stop offset="1" stop-color="{NIGHT}"/></linearGradient>'
            f'<linearGradient id="{uid}edge" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="{EMBER}" stop-opacity=".9"/>'
            f'<stop offset=".5" stop-color="{CORAL}" stop-opacity=".35"/><stop offset="1" stop-color="#6F8FE0" stop-opacity=".8"/></linearGradient>'
            f'<radialGradient id="{uid}glow" cx="1" cy="1" r="1"><stop offset="0" stop-color="{EMBER}" stop-opacity=".28"/>'
            f'<stop offset="1" stop-color="{EMBER}" stop-opacity="0"/></radialGradient></defs>'
            f'<rect x=".75" y=".75" width="{W - 1.5}" height="{H - 1.5}" rx="16" fill="url(#{uid}bg)" stroke="#2E3A6A"/>'
            f'<rect x=".75" y=".75" width="{W - 1.5}" height="{H - 1.5}" rx="16" fill="url(#{uid}glow)"/>'
            f'<rect x="24" y=".75" width="{W - 48}" height="2" fill="url(#{uid}edge)"/>')


CARD_STYLE = ("@keyframes rise{from{opacity:0;transform:translateY(8px)}to{opacity:1;transform:none}}"
              ".rise{opacity:0;animation:rise .7s ease-out forwards}"
              "@keyframes grow{from{transform:scaleX(0)}to{transform:scaleX(1)}}"
              ".grow{transform-box:fill-box;transform-origin:left center;transform:scaleX(0);animation:grow 1.2s cubic-bezier(.2,.7,.2,1) .4s forwards}"
              "@keyframes breathe{0%,100%{opacity:.55}50%{opacity:1}}.breathe{animation:breathe 2.4s ease-in-out infinite}"
              "@media (prefers-reduced-motion: reduce){*{animation:none!important;opacity:1!important;transform:none!important}}")


def _wrap(W, H, label, body, style=CARD_STYLE):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" '
            f'aria-label="{escape(label)}">\n<title>{escape(label)}</title>\n<style>{style}</style>\n{body}\n</svg>\n')


def render_stats(stats: dict, extras: dict | None) -> str:
    W, H = 1000, 230
    o = [_card(W, H, "st"), txt(32, 40, "FIELD NOTES", 11, GOLD, MONO, 600, extra='letter-spacing="4"')]
    if not stats.get("synced"):
        o.append(txt(32, 110, "Awaiting first sync.", 22, CREAM, SERIF, 500))
        return _wrap(W, H, "GitHub stats, awaiting first sync", "\n".join(o))
    ex = extras or {}
    tiles = [(f"{stats['total']:,}", "contributions", "all-time"),
             (f"{stats['last_365']:,}", "this year", "last 365 days"),
             (f"{stats['current_streak']}d", "current streak", f"longest {stats['longest_streak']}d"),
             (f"{ex.get('repos', 0)}", "public repos", f"{ex.get('stars', 0)} stars earned")]
    for i, (big, l1, l2) in enumerate(tiles):
        x = 32 + i * 140
        delay = f'style="animation-delay:{.1 + i * .12:.2f}s"'
        o.append(f'<g class="rise" {delay}>'
                 + txt(x, 102, big, 34, CREAM, SERIF, 500)
                 + txt(x, 128, l1, 12.5, ROSE, SANS, 500)
                 + txt(x, 146, l2, 11, ROSE, MONO, 400, extra='fill-opacity=".6"') + '</g>')
        if i:
            o.append(f'<line x1="{x - 18}" y1="70" x2="{x - 18}" y2="150" stroke="#2E3A6A"/>')
    # live dot
    if stats["last_7"] > 0:
        o.append(f'<circle cx="38" cy="182" r="4" fill="{EMBER}" class="breathe"/>'
                 + txt(50, 186, f"active this week · {stats['last_7']} contributions in the last 7 days", 11.5, ROSE, MONO))
    else:
        o.append(txt(32, 186, "resting this week · the trail will wait", 11.5, ROSE, MONO))
    # languages
    langs = ex.get("languages") or []
    lx, lw = 620, 348
    o.append(f'<line x1="{lx - 26}" y1="40" x2="{lx - 26}" y2="{H - 30}" stroke="#2E3A6A"/>')
    o.append(txt(lx, 40, "LANGUAGES", 11, GOLD, MONO, 600, extra='letter-spacing="4"'))
    if langs:
        x = lx
        o.append(f'<g class="grow"><rect x="{lx}" y="66" width="{lw}" height="10" rx="5" fill="#232E58"/>')
        for i, (name, pct) in enumerate(langs):
            w = lw * pct / 100
            o.append(f'<rect x="{x:.1f}" y="66" width="{max(w - 2, 1):.1f}" height="10" rx="3" fill="{LANG_TONES[i % len(LANG_TONES)]}"/>')
            x += w
        o.append('</g>')
        for i, (name, pct) in enumerate(langs):
            cx, cy = lx + (i % 2) * 178, 104 + (i // 2) * 26
            o.append(f'<g class="rise" style="animation-delay:{.5 + i * .08:.2f}s">'
                     f'<circle cx="{cx + 5}" cy="{cy - 4}" r="4.5" fill="{LANG_TONES[i % len(LANG_TONES)]}"/>'
                     + txt(cx + 18, cy, name, 13, CREAM, SANS, 500)
                     + txt(cx + 160, cy, f"{pct:.1f}%", 11.5, ROSE, MONO, 400, "end") + '</g>')
    else:
        o.append(txt(lx, 90, "no public language data yet", 12, ROSE, MONO))
    label = (f"GitHub stats: {stats['total']} contributions all-time, {stats['last_365']} in the last year, "
             f"current streak {stats['current_streak']} days, longest {stats['longest_streak']} days, "
             f"{ex.get('repos', 0)} public repositories. Top languages: "
             + ", ".join(f"{n} {p:.0f}%" for n, p in langs))
    return _wrap(W, H, label, "\n".join(o))


def render_skyline(days: dict[str, int] | None, today: dt.date) -> str:
    """The last 52 weeks drawn as a ridgeline: every week's contributions is the height of the range."""
    W, H = 1000, 220
    o = [_card(W, H, "sk")]
    if not days:
        o.append(txt(32, 40, "THE YEAR, AS A RIDGELINE", 11, GOLD, MONO, 600, extra='letter-spacing="4"'))
        o.append(txt(32, 110, "Awaiting first sync.", 22, CREAM, SERIF, 500))
        return _wrap(W, H, "Contribution skyline, awaiting first sync", "\n".join(o))
    start = today - dt.timedelta(days=52 * 7 - 1)
    weeks = [sum(days.get((start + dt.timedelta(days=w * 7 + d)).isoformat(), 0) for d in range(7)) for w in range(52)]
    total = sum(weeks)
    peak = max(weeks) or 1
    x0, x1, base, top = 32, W - 32, 178, 70
    step = (x1 - x0) / 51
    pts = [(x0 + i * step, base - (base - top) * (v / peak) ** 0.8) for i, v in enumerate(weeks)]
    line, _ = catmull(pts, 8)
    line = [(x, min(y, base)) for x, y in line]
    area = d_of(line) + f" L{x1} {base} L{x0} {base} Z"
    pi = max(range(52), key=lambda i: weeks[i])
    px, py = pts[pi]
    o.append(f'''<defs>
<linearGradient id="skfill" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{EMBER}" stop-opacity=".85"/>
<stop offset=".55" stop-color="#7F7DB6" stop-opacity=".75"/><stop offset="1" stop-color="#1E2A55" stop-opacity=".2"/></linearGradient>
<radialGradient id="sksun" cx=".5" cy=".5" r=".5"><stop offset="0" stop-color="#FFF2D0" stop-opacity=".9"/>
<stop offset=".3" stop-color="{GOLD}" stop-opacity=".35"/><stop offset="1" stop-color="{EMBER}" stop-opacity="0"/></radialGradient>
<clipPath id="skreveal"><rect x="0" y="0" width="0" height="{H}"><animate attributeName="width" from="0" to="{W}" dur="2.4s" begin="0s" fill="freeze" calcMode="spline" keyTimes="0;1" keySplines=".25 .6 .3 1"/></rect></clipPath>
</defs>''')
    o.append(txt(32, 40, "THE YEAR, AS A RIDGELINE", 11, GOLD, MONO, 600, extra='letter-spacing="4"'))
    o.append(txt(W - 32, 40, f"{total:,} contributions · last 52 weeks", 11.5, ROSE, MONO, 400, "end"))
    o.append(f'<circle cx="{px:.1f}" cy="{py - 6:.1f}" r="46" fill="url(#sksun)" class="breathe"/>')
    o.append(f'<g clip-path="url(#skreveal)"><path d="{area}" fill="url(#skfill)"/>'
             f'<path d="{d_of(line)}" fill="none" stroke="{GOLD}" stroke-width="1.8" stroke-linejoin="round"/></g>')
    o.append(f'<line x1="{x0}" y1="{base}" x2="{x1}" y2="{base}" stroke="#2E3A6A"/>')
    # month ticks
    seen = set()
    for i in range(52):
        d = start + dt.timedelta(days=i * 7)
        if d.month not in seen and d.day <= 7 and x0 + i * step < x1 - 30:
            seen.add(d.month)
            o.append(txt(x0 + i * step, base + 20, d.strftime("%b").lower(), 10.5, ROSE, MONO, 400, "start", 'fill-opacity=".7"'))
    if weeks[pi]:
        wk = start + dt.timedelta(days=pi * 7)
        o.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="3.2" fill="{CREAM}"/>')
        anchor = "end" if px > W - 200 else "start"
        dx = -10 if anchor == "end" else 10
        o.append(txt(px + dx, py - 10, f"peak · week of {wk.strftime('%d %b')} · {weeks[pi]}", 11, CREAM, MONO, 500, anchor))
    label = f"Contribution skyline: {total} contributions over the last 52 weeks, busiest week {weeks[pi]} contributions"
    return _wrap(W, H, label, "\n".join(o))


# ── 5. main ────────────────────────────────────────────────────────────────
def write_all(out: Path, stats: dict, days: dict | None, extras: dict | None, today: dt.date) -> None:
    """mountain.svg at `out`; stats.svg and skyline.svg next to it."""
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(stats), encoding="utf-8")
    (out.parent / "stats.svg").write_text(render_stats(stats, extras), encoding="utf-8")
    (out.parent / "skyline.svg").write_text(render_skyline(days, today), encoding="utf-8")


def demo_extras() -> dict:
    return {"repos": 27, "stars": 14, "languages": [("Go", 38.2), ("TypeScript", 24.6), ("Python", 14.1),
                                                     ("JavaScript", 11.8), ("C++", 6.3), ("Other", 5.0)]}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--user", default=os.environ.get("GH_USER", "prannavdeshpande"))
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--state", type=Path, default=DEFAULT_STATE)
    ap.add_argument("--demo", type=int, help="render with N synthetic contributions (preview only)")
    ap.add_argument("--fallback", action="store_true", help="write the pre-sync SVGs and exit")
    args = ap.parse_args()
    today = dt.datetime.now(dt.timezone.utc).date()

    if args.fallback:
        write_all(args.out, {"synced": False}, None, None, today)
        print(f"wrote fallback SVGs in {args.out.parent}")
        return 0

    if args.demo is not None:
        days = demo_calendar(args.demo, today)
        stats = compute(days, today, None)
        write_all(args.out, stats, days, demo_extras(), today)
        print(json.dumps(stats, indent=2))
        return 0

    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        print("error: set GH_TOKEN (the workflow does this for you)", file=sys.stderr)
        return 2

    prev = None
    if args.state.exists():
        try:
            prev = json.loads(args.state.read_text())
        except json.JSONDecodeError:
            print("warning: state file unreadable, starting fresh", file=sys.stderr)

    try:
        days, extras = fetch_calendar(args.user, token)
    except FetchError as e:
        # keep the last good images; only write fallbacks if nothing exists yet
        print(f"error: {e}", file=sys.stderr)
        if not args.out.exists():
            write_all(args.out, {"synced": False}, None, None, today)
            print("wrote fallback SVGs", file=sys.stderr)
        return 1

    stats = compute(days, today, prev)
    write_all(args.out, stats, days, extras, today)
    state = {k: stats[k] for k in ("total", "steps", "steps_high_water", "last_365", "current_streak",
                                   "longest_streak", "active_days", "percent")}
    state["checkpoint"] = MILESTONES[stats["checkpoint"]][0]
    state.update(repos=extras["repos"], stars=extras["stars"], languages=extras["languages"])
    args.state.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    print(f"{args.user}: {stats['total']} contributions, {stats['steps_high_water']} steps → "
          f"{state['checkpoint']} ({stats['percent']}%)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
