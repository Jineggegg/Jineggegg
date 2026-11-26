#!/usr/bin/env python3
"""Render the profile artwork in assets/.

Every module is written in four variants: light and dark, each in a wide
(desktop) and a narrow (phone) layout. The README picks one with <picture>.

Stats come from the public GitHub GraphQL API. In GitHub Actions the default
GITHUB_TOKEN is enough; locally the script falls back to `gh auth token`.
Only public, non-fork repositories are counted.

    python scripts/build.py            # fetch stats, render everything
    python scripts/build.py --offline  # re-render from assets/stats.json
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path
from xml.sax.saxutils import escape

LOGIN = "Jineggegg"
ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
ICONS = ASSETS / "icons"
STATS_FILE = ASSETS / "stats.json"
README = ROOT / "README.md"

WIDE, NARROW = 840, 340

THEMES = {
    "light": {
        "fg": "#1f2328",
        "muted": "#59636e",
        "subtle": "#818b98",
        "line": "#d1d9e0",
        "faint": "#eef1f4",
        "accent": "#5b68a6",
        "ramp": ["#5b68a6", "#59636e", "#8c959f", "#b7bfc8", "#d8dee4"],
    },
    "dark": {
        "fg": "#f0f6fc",
        "muted": "#9198a1",
        "subtle": "#6e7681",
        "line": "#30363d",
        "faint": "#1a1f26",
        "accent": "#8f99d6",
        "ramp": ["#8f99d6", "#9198a1", "#6e7681", "#4a525c", "#343b44"],
    },
}

SANS = ('-apple-system, BlinkMacSystemFont, "Segoe UI", "Noto Sans", '
        'Helvetica, Arial, sans-serif')

# --------------------------------------------------------------------------
# Content
# --------------------------------------------------------------------------

HEADLINE = "Building dependable tools for AI-assisted software development."

AREAS = [
    ("AI Engineering", "Coding agents, MCP servers and model integrations."),
    ("Software Development", "Typed, tested TypeScript and Python, shipped as real tools."),
    ("GPU Performance", "Getting local models to run well on a single workstation."),
    ("Data Analytics", "Statistical modelling, from an actuarial background."),
]

STACK = [
    ("Languages", [("typescript", "TypeScript"), ("python", "Python"),
                   ("nodedotjs", "Node.js")]),
    ("Frameworks", [("react", "React"), ("fastify", "Fastify"),
                    ("electron", "Electron"), ("pydantic", "Pydantic")]),
    ("Tooling", [("modelcontextprotocol", "MCP"), ("uv", "uv"),
                 ("vitest", "Vitest"), ("githubactions", "GitHub Actions"),
                 ("linux", "Linux")]),
]

PROJECTS = [
    {
        "slug": "cloud-harness",
        "name": "Cloud Harness",
        "tagline": "A self-hosted workspace for coding agents.",
        "body": ("Run Claude Code, Codex and API or local models on your own "
                 "machine. Every file read, edit and command stays visible, and "
                 "risky steps wait for your approval from a phone, tablet or desktop."),
        "meta": ["TypeScript", "React", "Fastify", "Electron", "MIT"],
    },
    {
        "slug": "codex-next-prompt",
        "name": "Codex Next Prompt",
        "tagline": "Your next prompt, ready to paste.",
        "body": ("A Codex plugin that ends a reply with one suggested next step, "
                 "only when there is a real one, and copies it to the clipboard. "
                 "It adds no model calls and never sends anything on its own."),
        "meta": ["Python", "Codex hooks", "Cross-platform", "MIT"],
    },
    {
        "slug": "codex-auto-archive",
        "name": "Codex Auto Archive",
        "tagline": "Rule-based archiving for Codex conversations.",
        "body": ("Manage Codex's native archive in plain language: idle, completion "
                 "and pull-request rules, a preview before every batch, reversible "
                 "operations and a local scheduler that never calls a model."),
        "meta": ["Python", "MCP", "Pydantic", "MIT"],
    },
]

FOCUS = [
    ("AI agents", "Long-running coding agents that stay observable and ask before risky steps."),
    ("Local models", "Serving capable open-weight models on hardware you own."),
    ("GPU performance", "Measuring and tuning inference throughput, memory and power."),
    ("Developer automation", "Hooks, schedulers and CI that take routine work off people."),
]

# --------------------------------------------------------------------------
# Text measurement (approximation of the system UI font, deliberately wide)
# --------------------------------------------------------------------------

_NARROW_CH = set("iljtfrI.,:;'!|() -")
_WIDE_CH = set("mwMWOQGDHNU@%")


def text_width(s: str, size: float, weight: int = 400) -> float:
    w = 0.0
    for ch in s:
        if ch in _NARROW_CH:
            w += 0.30
        elif ch in _WIDE_CH:
            w += 0.82
        elif ch.isupper():
            w += 0.64
        elif ch.isdigit():
            w += 0.56
        else:
            w += 0.51
    return w * size * (1.05 if weight >= 600 else 1.0)


def _greedy(s: str, size: float, max_w: float, weight: int) -> list[str]:
    lines, cur = [], ""
    for word in s.split():
        trial = f"{cur} {word}".strip()
        if cur and text_width(trial, size, weight) > max_w:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines


def wrap(s: str, size: float, max_w: float, weight: int = 400) -> list[str]:
    """Greedy wrap; if the last line is a lone word, narrow the measure to rebalance."""
    lines = _greedy(s, size, max_w, weight)
    if len(lines) < 2 or " " in lines[-1]:
        return lines
    for k in range(1, 16):
        trial = _greedy(s, size, max_w * (1 - 0.02 * k), weight)
        if len(trial) == len(lines) and " " in trial[-1]:
            return trial
    return lines


# --------------------------------------------------------------------------
# SVG primitives
# --------------------------------------------------------------------------


class Svg:
    def __init__(self, width: int, theme: dict, label: str):
        self.w = width
        self.t = theme
        self.label = label
        self.parts: list[str] = []

    def text(self, x, y, s, size=14, weight=400, fill="fg", anchor="start",
             spacing: float | None = None, cls: str | None = None,
             space: bool = False):
        attrs = [f'x="{x:g}"', f'y="{y:g}"', f'font-size="{size:g}"',
                 f'fill="{self.t.get(fill, fill)}"']
        if weight != 400:
            attrs.append(f'font-weight="{weight}"')
        if anchor != "start":
            attrs.append(f'text-anchor="{anchor}"')
        if spacing is not None:
            attrs.append(f'letter-spacing="{spacing:g}"')
        if cls:
            attrs.append(f'class="{cls}"')
        if space:
            attrs.append('xml:space="preserve"')
        self.parts.append(f"<text {' '.join(attrs)}>{escape(s)}</text>")

    def rect(self, x, y, w, h, fill="faint", rx=0, stroke=None):
        s = f' stroke="{self.t[stroke]}"' if stroke else ""
        f = "none" if fill is None else self.t.get(fill, fill)
        self.parts.append(
            f'<rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" rx="{rx:g}" '
            f'fill="{f}"{s}/>')

    def hline(self, x1, x2, y):
        self.parts.append(
            f'<line x1="{x1:g}" x2="{x2:g}" y1="{y:g}" y2="{y:g}" '
            f'stroke="{self.t["line"]}" stroke-width="1"/>')

    def card(self, h):
        self.parts.insert(0, (
            f'<rect x="0.5" y="0.5" width="{self.w - 1}" height="{h - 1}" rx="12" '
            f'fill="none" stroke="{self.t["line"]}"/>'))

    def icon(self, slug, x, y, size, fill="fg"):
        path = icon_path(slug)
        k = size / 24
        self.parts.append(
            f'<path transform="translate({x:g} {y:g}) scale({k:g})" '
            f'fill="{self.t[fill]}" d="{path}"/>')

    def arrow(self, x, y, fill="subtle"):
        # A small north-east arrow, 10 x 10, drawn as strokes.
        c = self.t[fill]
        self.parts.append(
            f'<path d="M{x:g} {y + 10:g} L{x + 10:g} {y:g} M{x + 3:g} {y:g} '
            f'H{x + 10:g} V{y + 7:g}" fill="none" stroke="{c}" stroke-width="1.5" '
            'stroke-linecap="round" stroke-linejoin="round"/>')

    def render(self, h) -> str:
        style = (f"text{{font-family:{SANS};font-variant-numeric:tabular-nums;}}")
        body = "\n  ".join(self.parts)
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.w}" height="{h:g}" '
            f'viewBox="0 0 {self.w} {h:g}" role="img" aria-label="{escape(self.label)}">\n'
            f"  <title>{escape(self.label)}</title>\n"
            f"  <style>{style}</style>\n  {body}\n</svg>\n")


_icon_cache: dict[str, str] = {}


def icon_path(slug: str) -> str:
    if slug not in _icon_cache:
        src = (ICONS / f"{slug}.svg").read_text()
        m = re.search(r'<path d="([^"]+)"', src)
        if not m:
            raise SystemExit(f"no path in icon {slug}")
        _icon_cache[slug] = m.group(1)
    return _icon_cache[slug]


# --------------------------------------------------------------------------
# Modules
# --------------------------------------------------------------------------


def hero(theme, narrow):
    W = NARROW if narrow else WIDE
    s = Svg(W, theme, "Jineggegg. " + HEADLINE + " " +
            " ".join(f"{a}: {b}" for a, b in AREAS))
    s.text(0, 18, "JINEGGEGG", size=12.5, weight=600, fill="subtle", spacing=1.6)
    hsize = 25 if narrow else 36
    lines = wrap(HEADLINE, hsize, W - (0 if narrow else 120), 600)
    y = 18 + (44 if narrow else 54)
    lh = 34 if narrow else 44
    for line in lines:
        s.text(0, y, line, size=hsize, weight=600, spacing=-0.6 if narrow else -0.9)
        y += lh
    y += 8 if narrow else 12
    s.hline(0, W, y)
    y += 30
    cols = 2 if narrow else 4
    gap = 20 if narrow else 24
    cw = (W - gap * (cols - 1)) / cols
    row_h = 0
    top = y
    for i, (title, desc) in enumerate(AREAS):
        c, r = i % cols, i // cols
        if c == 0 and r > 0:
            top += row_h + 36
            row_h = 0
        x = c * (cw + gap)
        s.text(x, top, title, size=13.5 if narrow else 14, weight=600)
        dl = wrap(desc, 13.5, cw - 6)
        for j, line in enumerate(dl):
            s.text(x, top + 23 + j * 20, line, size=13.5, fill="muted")
        row_h = max(row_h, 23 + (len(dl) - 1) * 20)
    return s.render(top + row_h + 22)


def stack(theme, narrow):
    W = NARROW if narrow else WIDE
    pad = 20 if narrow else 28
    s = Svg(W, theme, "Stack. " + "; ".join(
        f"{g}: " + ", ".join(n for _, n in items) for g, items in STACK))
    isz, fsz, igap, item_gap = 18, 14, 10, 26
    y = pad
    label_w = 0 if narrow else 150
    for gi, (group, items) in enumerate(STACK):
        if gi:
            s.hline(pad, W - pad, y)
            y += 20 if narrow else 22
        if narrow:
            s.text(pad, y + 12, group.upper(), size=11.5, weight=600, fill="subtle",
                   spacing=1.1)
            y += 30
        else:
            s.text(pad, y + 18, group.upper(), size=11.5, weight=600, fill="subtle",
                   spacing=1.1)
        x0 = pad + label_w
        x = x0
        for slug, name in items:
            iw = isz + igap + text_width(name, fsz)
            if x > x0 and x + iw > W - pad:
                x = x0
                y += 34
            s.icon(slug, x, y + 4, isz)
            s.text(x + isz + igap, y + 18, name, size=fsz)
            x += iw + item_gap
        y += 26 + (20 if narrow else 22)
    h = y - (20 if narrow else 22) + pad - 6
    s.card(h)
    return s.render(h)


def project(theme, narrow, p):
    W = NARROW if narrow else WIDE
    pad = 20 if narrow else 28
    s = Svg(W, theme, f"{p['name']}. {p['tagline']} {p['body']} "
            f"({', '.join(p['meta'])})")
    y = pad + 16
    s.text(pad, y, p["name"], size=18, weight=600, spacing=-0.2)
    s.arrow(W - pad - 10, y - 13)
    y += 25
    s.text(pad, y, p["tagline"], size=14.5, fill="fg")
    y += 26
    body_w = W - 2 * pad - (0 if narrow else 120)
    for line in wrap(p["body"], 14, body_w):
        s.text(pad, y, line, size=14, fill="muted")
        y += 21
    y += 14
    sep = "  \u00b7  "
    lines, cur = [], ""
    for m in p["meta"]:
        trial = f"{cur}{sep}{m}" if cur else m
        if cur and text_width(trial, 12.5) > W - 2 * pad:
            lines.append(cur)
            cur = m
        else:
            cur = trial
    lines.append(cur)
    for i, line in enumerate(lines):
        s.text(pad, y + i * 20, line, size=12.5, fill="subtle", space=True)
    y += 20 * (len(lines) - 1)
    h = y + pad - 4
    s.card(h)
    return s.render(h)


def focus(theme, narrow):
    W = NARROW if narrow else WIDE
    pad = 20 if narrow else 28
    s = Svg(W, theme, "Current focus. " + " ".join(f"{a}: {b}" for a, b in FOCUS))
    y = pad
    for i, (title, desc) in enumerate(FOCUS):
        if i:
            s.hline(pad, W - pad, y)
            y += 18 if narrow else 20
        else:
            y += 4 if narrow else 6
        if narrow:
            s.text(pad, y + 12, title, size=14.5, weight=600)
            y += 34
            for line in wrap(desc, 13.5, W - 2 * pad):
                s.text(pad, y, line, size=13.5, fill="muted")
                y += 20
            y += 0
        else:
            s.text(pad, y + 14, title, size=14.5, weight=600)
            s.text(pad + 220, y + 14, desc, size=14, fill="muted")
            y += 22
        y += 16 if narrow else 20
    h = y + pad - 18
    s.card(h)
    return s.render(h)


def fmt(n: int) -> str:
    return f"{n:,}"


def activity(theme, narrow, st):
    W = NARROW if narrow else WIDE
    pad = 20 if narrow else 28
    t = theme
    metrics = [
        (fmt(st["contributions"]), "Contributions"),
        (fmt(st["active_days"]), "Active days"),
        (fmt(st["projects"]), "Open-source projects"),
        (fmt(st["stars"]), "Stars"),
    ]
    langs = st["languages"]
    label = ("GitHub activity, past 12 months: " +
             ", ".join(f"{v} {k.lower()}" for v, k in metrics) + ". Languages: " +
             ", ".join(f"{l['name']} {l['pct']:.1f}%" for l in langs) + ".")
    s = Svg(W, t, label)

    # Metrics row.
    cols = 2 if narrow else 4
    cw = (W - 2 * pad) / cols
    y = pad
    for i, (v, k) in enumerate(metrics):
        c, r = i % cols, i // cols
        x = pad + c * cw
        yy = y + r * 72
        s.text(x, yy + 30, v, size=30 if narrow else 32, weight=600, spacing=-0.8)
        s.text(x, yy + 54, k, size=13, fill="muted")
    y += (2 if narrow else 1) * 72 + 6
    s.hline(pad, W - pad, y)
    y += 26

    # Monthly contributions.
    months = st["months"]
    chart_w = (W - 2 * pad) if narrow else 440
    s.text(pad, y, "CONTRIBUTIONS BY MONTH", size=11.5, weight=600, fill="subtle",
           spacing=1.1)
    peak = max([m["count"] for m in months] + [1])
    s.text(pad + chart_w, y, f"Peak {fmt(peak)}", size=12, fill="subtle", anchor="end")
    ch = 84
    base = y + 20 + ch
    slot = chart_w / len(months)
    bw = min(22.0, slot * 0.58)
    for i, m in enumerate(months):
        cx = pad + slot * i + slot / 2
        s.rect(cx - bw / 2, base - ch, bw, ch, fill="faint", rx=3)
        if m["count"]:
            bh = max(3.0, ch * m["count"] / peak)
            s.rect(cx - bw / 2, base - bh, bw, bh, fill="accent", rx=3)
        s.text(cx, base + 20, m["label"], size=11, fill="subtle", anchor="middle")
    chart_bottom = base + 20

    # Languages.
    if narrow:
        y = chart_bottom + 22
        s.hline(pad, W - pad, y)
        y += 26
        lx, lw = pad, W - 2 * pad
    else:
        y = y
        lx = pad + chart_w + 56
        lw = W - pad - lx
    s.text(lx, y, "LANGUAGES", size=11.5, weight=600, fill="subtle", spacing=1.1)
    by = y + 18
    x = lx
    total_gap = 2 * (len(langs) - 1)
    clip_id = f"lang-{'n' if narrow else 'w'}"
    s.parts.append(f'<clipPath id="{clip_id}"><rect x="{lx:g}" y="{by:g}" '
                   f'width="{lw:g}" height="8" rx="4"/></clipPath><g clip-path="url(#{clip_id})">')
    for i, l in enumerate(langs):
        seg = max(2.0, (lw - total_gap) * l["pct"] / 100)
        s.rect(x, by, seg, 8, fill=t["ramp"][min(i, len(t["ramp"]) - 1)])
        x += seg + 2
    s.parts.append("</g>")
    ly = by + 34
    for i, l in enumerate(langs):
        s.parts.append(
            f'<circle cx="{lx + 4:g}" cy="{ly - 4.5:g}" r="4" '
            f'fill="{t["ramp"][min(i, len(t["ramp"]) - 1)]}"/>')
        s.text(lx + 16, ly, l["name"], size=13.5)
        s.text(lx + lw, ly, f"{l['pct']:.1f}%", size=13.5, fill="muted", anchor="end")
        ly += 24
    end = max(chart_bottom, ly - 24) if not narrow else ly - 24
    h = end + pad
    s.card(h)
    return s.render(h)


# --------------------------------------------------------------------------
# Data
# --------------------------------------------------------------------------

QUERY = """
query($login: String!) {
  user(login: $login) {
    repositories(ownerAffiliations: OWNER, privacy: PUBLIC, isFork: false, first: 100) {
      nodes {
        name
        stargazerCount
        languages(first: 30, orderBy: {field: SIZE, direction: DESC}) {
          edges { size node { name } }
        }
      }
    }
    contributionsCollection {
      contributionCalendar {
        totalContributions
        weeks { contributionDays { date contributionCount } }
      }
    }
  }
}
"""


def token() -> str:
    tok = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if tok:
        return tok
    try:
        return subprocess.check_output(["gh", "auth", "token"], text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        raise SystemExit("Set GITHUB_TOKEN or log in with gh.")


def fetch() -> dict:
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=json.dumps({"query": QUERY, "variables": {"login": LOGIN}}).encode(),
        headers={"Authorization": f"bearer {token()}",
                 "Content-Type": "application/json",
                 "User-Agent": "profile-readme-stats"},
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        payload = json.load(r)
    if payload.get("errors"):
        raise SystemExit(json.dumps(payload["errors"], indent=2))
    user = payload["data"]["user"]

    # The profile repository itself is not a project.
    repos = [r for r in user["repositories"]["nodes"] if r["name"].lower() != LOGIN.lower()]
    sizes: dict[str, int] = {}
    for r in repos:
        for e in r["languages"]["edges"]:
            sizes[e["node"]["name"]] = sizes.get(e["node"]["name"], 0) + e["size"]
    total = sum(sizes.values()) or 1
    ranked = sorted(sizes.items(), key=lambda kv: -kv[1])
    top, rest = ranked[:4], ranked[4:]
    languages = [{"name": n, "pct": round(100 * b / total, 1)} for n, b in top]
    if rest:
        languages.append({"name": "Other", "pct": round(100 * sum(b for _, b in rest) / total, 1)})

    cal = user["contributionsCollection"]["contributionCalendar"]
    days = [d for w in cal["weeks"] for d in w["contributionDays"]]
    last = dt.date.fromisoformat(days[-1]["date"])
    keys = []
    y, m = last.year, last.month
    for _ in range(12):
        keys.append((y, m))
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    keys.reverse()
    counts = {k: 0 for k in keys}
    for d in days:
        day = dt.date.fromisoformat(d["date"])
        k = (day.year, day.month)
        if k in counts:
            counts[k] += d["contributionCount"]
    months = [{"month": f"{yy}-{mm:02d}",
               "label": dt.date(yy, mm, 1).strftime("%b"),
               "count": counts[(yy, mm)]} for yy, mm in keys]

    return {
        "login": LOGIN,
        "range": {"from": days[0]["date"], "to": days[-1]["date"]},
        "contributions": cal["totalContributions"],
        "active_days": sum(1 for d in days if d["contributionCount"] > 0),
        "projects": len(repos),
        "stars": sum(r["stargazerCount"] for r in repos),
        "languages": languages,
        "months": months,
    }


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------


def write(name: str, content: str) -> None:
    path = ASSETS / f"{name}.svg"
    if not path.exists() or path.read_text() != content:
        path.write_text(content)


def bust_readme_cache() -> None:
    """Append a short content hash to every asset URL in the README."""
    if not README.exists():
        return
    text = README.read_text()

    def repl(m):
        f = ASSETS / m.group(1)
        if not f.exists():
            return m.group(0)
        digest = hashlib.sha1(f.read_bytes()).hexdigest()[:8]
        return f"assets/{m.group(1)}?v={digest}"

    new = re.sub(r"assets/([\w.-]+\.svg)(?:\?v=[0-9a-f]+)?", repl, text)
    if new != text:
        README.write_text(new)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="use assets/stats.json")
    args = ap.parse_args()

    if args.offline:
        stats = json.loads(STATS_FILE.read_text())
    else:
        stats = fetch()
        STATS_FILE.write_text(json.dumps(stats, indent=2) + "\n")

    for theme_name, theme in THEMES.items():
        for narrow in (False, True):
            sfx = f"{theme_name}{'-sm' if narrow else ''}"
            write(f"hero-{sfx}", hero(theme, narrow))
            write(f"stack-{sfx}", stack(theme, narrow))
            write(f"focus-{sfx}", focus(theme, narrow))
            write(f"activity-{sfx}", activity(theme, narrow, stats))
            for p in PROJECTS:
                write(f"{p['slug']}-{sfx}", project(theme, narrow, p))
    bust_readme_cache()
    print(f"contributions={stats['contributions']} active_days={stats['active_days']} "
          f"projects={stats['projects']} stars={stats['stars']}", file=sys.stderr)


if __name__ == "__main__":
    main()
