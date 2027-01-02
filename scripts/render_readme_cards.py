#!/usr/bin/env python3
"""Render the animated SVG cards used by the profile README.

    python scripts/render_readme_cards.py           # fetch fresh data (needs GH_TOKEN or GITHUB_TOKEN), then render
    OFFLINE=1 python scripts/render_readme_cards.py # render from data/profile.json without fetching
    STATIC=1 python scripts/render_readme_cards.py  # render the final frame only (for screenshots / review)

GitHub serves README images through <img>, so each SVG must be fully self-contained:
no scripts, no external requests. Animation is CSS keyframes + SMIL; fonts are subset
WOFF files embedded as base64 data URIs. Every card is drawn twice, dark and light, and
the README picks one with <picture>. Everything settles to its final state under
prefers-reduced-motion.

The hero background is the "ink in water" shader from the Mahjong roguelike
(assets/shaders/ink.gdshader), ported to numpy. Its time axis is bent into a circle so
the frames loop seamlessly, and the frames crossfade inside the SVG.
"""
from __future__ import annotations

import base64
import csv
import datetime as dt
import io
import json
import math
import os
import textwrap
import urllib.request
from pathlib import Path
from xml.sax.saxutils import escape

import numpy as np
from PIL import Image

# ---------------------------------------------------------------- config
LOGIN = "zkp6c4vr89-coder"
NAME = "Nandhu"
TAGLINE = "Computer Science student at UNM."
BLURB = "I build web apps, ASCII art tools and small bots."
CHIPS = ["Semenyih, Malaysia", "ascii.studio", "TypeScript · Python · C"]
# Featured repos, in order, with an accent key from the theme. Languages are fetched live, and so are the
# descriptions of any repo that is not in DESCRIPTIONS.
FEATURED = [
    ("ascii-studio-web", "cyan"),
    ("Moola", "green"),
    ("laundry-board", "amber"),
    ("docsearch", "violet"),
]
DESCRIPTIONS = {
    "ascii-studio-web": "Turns photos, videos and your webcam into ASCII art, all on your own device.",
    "Moola": "Checks real markets every day, and trades fake money when the trend changes.",
    "laundry-board": "Live washer and dryer timers for the laundry rooms at my uni. ILMU Hackathon.",
    "docsearch": "A search engine in plain C that forgives your typos. Built with three teammates.",
}
TITLES = {"ascii-studio-web": "ASCII Studio", "laundry-board": "Uniwash", "docsearch": "DocSearch"}
CHANGELOG_SIZE = 15          # commits listed in the README changelog
CHANGELOG_PER_REPO = 4       # so one busy repo cannot fill the list
CHANGELOG_TZ = dt.timezone(dt.timedelta(hours=8))  # dates shown in Malaysia time
README = Path(__file__).resolve().parent.parent / "README.md"

# GitHub's linguist counts exported web builds; show the language the project is written in.
LANG_OVERRIDE = {"mahjong-roguelike": "GDScript"}

ROOT = Path(__file__).resolve().parent.parent
CARDS = ROOT / "cards"
DATA = ROOT / "data" / "profile.json"
FONTS = ROOT / "fonts"
STATIC = os.environ.get("STATIC") == "1"

THEMES = {
    "dark": dict(
        bg="#0f1216", panel="#090c0f", text="#ece8df", body="#c9c5bc", muted="#8b919c", line="#262b33", bar="#2a313b",
        cyan="#56d4dd", amber="#f2b84b", coral="#ff7b72", violet="#b392f0", green="#7ee787",
        levels=["#181c23", "#173843", "#1b5f6b", "#2a95a3", "#56d4dd"],
        # ink shader colours: base, swirl, accent left, accent right
        ink=[(0.12, 0.15, 0.19), (0.035, 0.04, 0.05), (0.09, 0.36, 0.40), (0.38, 0.19, 0.50)],
        scrim=0.5,
    ),
    "light": dict(
        bg="#faf8f3", panel="#f0ece1", text="#1c1f24", body="#3d4148", muted="#6b7079", line="#e2ddd2", bar="#dcd6ca",
        cyan="#0f8a96", amber="#b7791f", coral="#cf3f4f", violet="#7353c2", green="#2f9e44",
        levels=["#ece8df", "#c3e5e8", "#82cbd2", "#3aa7b3", "#0f8a96"],
        ink=[(0.985, 0.97, 0.935), (0.84, 0.82, 0.77), (0.62, 0.85, 0.88), (0.86, 0.76, 0.95)],
        scrim=0.6,
    ),
}
T: dict = THEMES["dark"]

LANG_COLORS = {"Python": "#3572A5", "JavaScript": "#f1e05a", "TypeScript": "#3178c6", "HTML": "#e34c26",
               "C": "#a8b9cc", "TeX": "#3D6117", "Rust": "#dea584", "GDScript": "#355570"}


# ---------------------------------------------------------------- data
def gql(query: str, variables: dict, token: str) -> dict:
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=json.dumps({"query": query, "variables": variables}).encode(),
        headers={"Authorization": f"bearer {token}", "Content-Type": "application/json",
                 "User-Agent": "profile-readme-cards"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        body = json.load(r)
    if "errors" in body:
        raise RuntimeError(body["errors"])
    return body["data"]


QUERY = """
query($login: String!) {
  user(login: $login) {
    createdAt
    repositories(privacy: PUBLIC, ownerAffiliations: OWNER, isFork: false) { totalCount }
    contributionsCollection {
      totalCommitContributions
      restrictedContributionsCount
      contributionCalendar {
        totalContributions
        weeks { contributionDays { date contributionCount } }
      }
    }
    pinned: repositories(first: 100, privacy: PUBLIC, ownerAffiliations: OWNER) {
      nodes { name description url stargazerCount forkCount primaryLanguage { name } }
    }
  }
}"""


COMMITS_QUERY = """
query($login: String!, $id: ID!) {
  user(login: $login) {
    repositories(first: 20, privacy: PUBLIC, ownerAffiliations: OWNER, isFork: false,
                 orderBy: {field: PUSHED_AT, direction: DESC}) {
      nodes {
        name url
        defaultBranchRef { target { ... on Commit {
          history(first: 15, author: {id: $id}) { nodes { abbreviatedOid messageHeadline committedDate url } }
        } } }
      }
    }
  }
}"""


def fetch_commits(token: str) -> list[dict]:
    """Recent commits I authored on the default branch of my public, non-fork repos."""
    uid = gql("query($login: String!) { user(login: $login) { id } }", {"login": LOGIN}, token)["user"]["id"]
    repos = gql(COMMITS_QUERY, {"login": LOGIN, "id": uid}, token)["user"]["repositories"]["nodes"]
    out = []
    for r in repos:
        if r["name"].lower() == LOGIN.lower() or not r["defaultBranchRef"]:
            continue  # skip this profile repo: its history is mostly card refreshes
        for c in r["defaultBranchRef"]["target"]["history"]["nodes"]:
            if c["messageHeadline"].startswith("Merge "):
                continue  # merge commits add nothing to a changelog
            out.append({"repo": r["name"], "repo_url": r["url"], "sha": c["abbreviatedOid"],
                        "message": c["messageHeadline"], "date": c["committedDate"], "url": c["url"]})
    out.sort(key=lambda c: c["date"], reverse=True)
    seen: dict[str, int] = {}
    picked = []
    for c in out:
        seen[c["repo"]] = seen.get(c["repo"], 0) + 1
        if seen[c["repo"]] <= CHANGELOG_PER_REPO:
            picked.append(c)
    return picked[:CHANGELOG_SIZE]


def fetch_equity(token: str) -> list[list]:
    """Moola's own public log: one [date, account value] per day."""
    req = urllib.request.Request(f"https://api.github.com/repos/{LOGIN}/Moola/contents/logs/equity.csv", headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github.raw", "User-Agent": LOGIN})
    with urllib.request.urlopen(req, timeout=30) as r:
        rows = csv.DictReader(io.StringIO(r.read().decode()))
        by_day = {row["date"]: float(row["equity"]) for row in rows}
    if len(by_day) < 2:
        raise RuntimeError("Moola's equity log is empty")
    return [[day, by_day[day]] for day in sorted(by_day)]


def fetch() -> dict:
    # PROFILE_TOKEN (a fine-grained PAT of the profile owner) lets private contributions count;
    # the Action's own GITHUB_TOKEN only sees public ones.
    token = os.environ.get("PROFILE_TOKEN") or os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        raise RuntimeError("set PROFILE_TOKEN, GH_TOKEN or GITHUB_TOKEN (or OFFLINE=1)")
    u = gql(QUERY, {"login": LOGIN}, token)["user"]
    cal = u["contributionsCollection"]["contributionCalendar"]
    repos = {n["name"]: n for n in u["pinned"]["nodes"]}

    def repo(name: str) -> dict:
        n = repos.get(name) or {}
        return {"description": DESCRIPTIONS.get(name) or n.get("description") or "",
                "url": n.get("url") or f"https://github.com/{LOGIN}/{name}",
                "stars": n.get("stargazerCount", 0),
                "language": (n.get("primaryLanguage") or {}).get("name") or ""}

    return {
        "fetched_at": dt.datetime.now(CHANGELOG_TZ).date().isoformat(),  # date only: no-op runs commit nothing
        "created_at": u["createdAt"],
        "public_repos": u["repositories"]["totalCount"],
        "total_contributions": cal["totalContributions"],
        "total_commits": u["contributionsCollection"]["totalCommitContributions"],
        "weeks": [[[d["date"], d["contributionCount"]] for d in w["contributionDays"]] for w in cal["weeks"]],
        "repos": {name: repo(name) for name, _ in FEATURED},
        "commits": fetch_commits(token),
        "moola": fetch_equity(token),
    }


def streaks(days: list[tuple[str, int]]) -> tuple[int, int]:
    longest = run = 0
    for _, c in days:
        run = run + 1 if c else 0
        longest = max(longest, run)
    seq = list(days)
    if seq and seq[-1][1] == 0:  # today not counted yet: start from yesterday
        seq = seq[:-1]
    cur = 0
    for _, c in reversed(seq):
        if not c:
            break
        cur += 1
    return longest, cur


# ---------------------------------------------------------------- ink swirl (port of ink.gdshader)
def _hash(x, y):
    v = np.sin(x * 127.1 + y * 311.7) * 43758.5453
    return v - np.floor(v)


def _vnoise(x, y):
    ix, iy = np.floor(x), np.floor(y)
    fx, fy = x - ix, y - iy
    fx, fy = fx * fx * (3 - 2 * fx), fy * fy * (3 - 2 * fy)
    a, b = _hash(ix, iy), _hash(ix + 1, iy)
    c, d = _hash(ix, iy + 1), _hash(ix + 1, iy + 1)
    return (a + (b - a) * fx) + ((c + (d - c) * fx) - (a + (b - a) * fx)) * fy


def _fbm(x, y):
    v, amp = 0.0, 0.5
    for _ in range(4):
        v = v + amp * _vnoise(x, y)
        x, y = x * 2.03 + 1.7, y * 2.03 + 9.2
        amp *= 0.5
    return v


def ink_frames(w: int, h: int, n: int, colors) -> list[str]:
    """Seamlessly looping frames of the ink shader, as WebP data URIs."""
    base, swirl, acc_l, acc_r = (np.array(c) for c in colors)
    gx, gy = np.meshgrid((np.arange(w) + 0.5) / w, (np.arange(h) + 0.5) / h)
    ux, uy = gx * (w / h) * 1.6, gy * 1.6
    accent = acc_l[None, None, :] * (1 - gx[..., None]) + acc_r[None, None, :] * gx[..., None]
    out = []
    for k in range(n):
        th = 2 * math.pi * k / n
        # the shader's linear time offsets, bent onto circles so frame n == frame 0
        o = [(0.45 * math.cos(th + p), 0.45 * math.sin(th + p)) for p in (0.0, 1.9, 3.7, 5.1)]
        qx = _fbm(ux + o[0][0], uy + o[0][1])
        qy = _fbm(ux + 5.2 + o[1][0], uy + 1.3 + o[1][1])
        rx = _fbm(ux + 3 * qx + 1.7 + o[2][0], uy + 3 * qy + 9.2 + o[2][1])
        ry = _fbm(ux + 3 * qx + 8.3 + o[3][0], uy + 3 * qy + 2.8 + o[3][1])
        f = _fbm(ux + 3.5 * rx, uy + 3.5 * ry)
        # same mix as the shader, with its ranges stretched so the swirl still reads on a small card
        m = np.clip(f * f * 3.2, 0, 1)
        m = (np.clip((m - 0.3) / 0.7, 0, 1) ** 1.4)[..., None]
        c = base * (1 - m) + swirl * m
        lq = np.clip((np.hypot(qx, qy) - 0.6) / 0.3, 0, 1)
        a = (lq * lq * (3 - 2 * lq) * 0.8)[..., None]
        c = c * (1 - a) + accent * a
        img = Image.fromarray((np.clip(c, 0, 1) * 255).astype(np.uint8), "RGB")
        buf = io.BytesIO()
        img.save(buf, "WEBP", quality=88, method=6)
        out.append("data:image/webp;base64," + base64.b64encode(buf.getvalue()).decode())
    return out


# ---------------------------------------------------------------- svg helpers
def font_css(body: str) -> str:
    """Embed only the faces this card actually uses."""
    faces = [("Serif", "serif-400.woff", "normal", 400, 'class="serif"' in body),
             ("Serif", "serif-400-italic.woff", "italic", 400, 'font-style="italic"' in body),
             ("Mono", "mono-400.woff", "normal", 400, "mono" in body),
             ("Mono", "mono-700.woff", "normal", 700, 'font-weight="700"' in body)]
    out = []
    for fam, f, style, weight, used in faces:
        if not used:
            continue
        b64 = base64.b64encode((FONTS / "subset" / f).read_bytes()).decode()
        out.append(f"@font-face{{font-family:'{fam}';font-style:{style};font-weight:{weight};"
                   f"src:url(data:font/woff;base64,{b64}) format('woff')}}")
    return "".join(out)


BASE_CSS = """
.serif{font-family:'Serif',Georgia,serif} .mono{font-family:'Mono',ui-monospace,Menlo,monospace}
@keyframes rise{from{opacity:0;transform:translateY(12px)}}
@keyframes fade{from{opacity:0}}
@keyframes grow{from{transform:scaleY(0)}}
@keyframes pop{from{opacity:0;transform:scale(.4)}}
@keyframes swing{from{opacity:0;transform:translateY(14px)}}
@keyframes type{from{transform:scaleX(0)}}
@keyframes blink{50%{opacity:0}}
@keyframes reveal{0%,99%{opacity:0}}
@media (prefers-reduced-motion:reduce){*{animation:none!important} .smil{display:none}}
"""


def svg(w: int, h: int, body: str, extra_css: str = "", label: str = "") -> str:
    css = BASE_CSS + extra_css
    if STATIC:
        css += "*{animation:none!important} .smil{display:none}"
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
            f'role="img" aria-label="{escape(label)}"><title>{escape(label)}</title>'
            f"<style>{font_css(body)}{css}</style>"
            f'<rect x="1" y="1" width="{w-2}" height="{h-2}" rx="16" fill="{T["bg"]}"/>'
            f"{body}"
            f'<rect x="1" y="1" width="{w-2}" height="{h-2}" rx="16" fill="none" stroke="{T["line"]}" stroke-width="1.5"/>'
            f"</svg>")


def anim(name: str, dur: float, delay: float, origin: str = "center", extra: str = "") -> str:
    return (f'style="animation-name:{name};animation-duration:{dur}s;animation-delay:{delay:.3f}s;'
            f'animation-fill-mode:both;animation-timing-function:cubic-bezier(.2,.8,.2,1);'
            f'transform-box:fill-box;transform-origin:{origin};{extra}"')


def count_up(x: float, y: float, value: int, start: float, attrs: str, frames: int = 16,
             step: float = 0.045) -> str:
    """Count-up with SMIL <set>, ending on a CSS-revealed final value (shown alone under reduced motion)."""
    end = start + frames * step
    parts = ['<g class="smil">']
    for i in range(frames):
        v = round(value * (1 - (1 - (i + 1) / (frames + 1)) ** 3))
        t0, t1 = start + i * step, start + (i + 1) * step
        parts.append(f'<text x="{x}" y="{y}" {attrs} opacity="0">{v}'
                     f'<set attributeName="opacity" to="1" begin="{t0:.3f}s"/>'
                     f'<set attributeName="opacity" to="0" begin="{t1:.3f}s"/></text>')
    parts.append("</g>")
    parts.append(f'<text x="{x}" y="{y}" {attrs} style="animation:reveal {end:.3f}s both">{value}</text>')
    return "".join(parts)


def mon(date: str) -> str:
    return dt.date.fromisoformat(date).strftime("%b").lower()


# ---------------------------------------------------------------- cards
RAMP = " .:-=+*#%@"


def ascii_sphere(rows: int, cols: int) -> list[str]:
    """Lambert-lit sphere with a ring, drawn in ASCII (a nod to ASCII Studio)."""
    lx, ly, lz = -0.55, -0.6, 0.58
    n = math.sqrt(lx * lx + ly * ly + lz * lz)
    lx, ly, lz = lx / n, ly / n, lz / n
    out = []
    for r in range(rows):
        line = []
        for c in range(cols):
            x = (c - cols / 2 + 0.5) / (cols / 2) * 1.15
            y = (r - rows / 2 + 0.5) / (rows / 2) * 1.15
            ch = " "
            ry = y - x * 0.28
            ring = (x / 1.1) ** 2 + (ry / 0.24) ** 2
            d2 = x * x + y * y
            if d2 <= 0.62:
                z = math.sqrt(0.62 - d2)
                b = max(0.0, (x * lx + y * ly + z * lz) / math.sqrt(0.62))
                ch = RAMP[min(len(RAMP) - 1, 1 + int(b * (len(RAMP) - 1.01)))]
                if 0.78 < ring < 1.0 and ry > 0:
                    ch = "~"
            elif 0.72 < ring < 1.05:
                ch = "-" if ring > 0.9 else "="
            line.append(ch)
        out.append("".join(line))
    return out


INK_W, INK_H, INK_N, INK_LOOP = 168, 64, 20, 30.0  # frame size, frame count, loop seconds


def hero(d: dict, frames: list[str]) -> str:
    W, H = 840, 320
    b = []
    defs = (f'<clipPath id="card"><rect x="1" y="1" width="{W-2}" height="{H-2}" rx="16"/></clipPath>'
            f'<linearGradient id="scrim" x1="0" x2="1"><stop offset="0" stop-color="{T["bg"]}" stop-opacity="{T["scrim"]}"/>'
            f'<stop offset=".55" stop-color="{T["bg"]}" stop-opacity="{T["scrim"] * 0.45:.2f}"/>'
            f'<stop offset="1" stop-color="{T["bg"]}" stop-opacity="0"/></linearGradient>'
            f'<linearGradient id="shine" x1="0" x2="1" y1="0" y2="0">'
            f'<stop offset="0" stop-color="{T["text"]}"/><stop offset=".42" stop-color="{T["text"]}"/>'
            f'<stop offset=".5" stop-color="{T["amber"]}"/><stop offset=".58" stop-color="{T["text"]}"/>'
            f'<stop offset="1" stop-color="{T["text"]}"/>'
            + ("" if STATIC else '<animateTransform attributeName="gradientTransform" type="translate" '
               'values="-1 0;1 0" dur="1.6s" begin="1.1s" fill="freeze"/>')
            + '</linearGradient>'
            f'<linearGradient id="art" x1="0" x2="1" y1="0" y2="1">'
            f'<stop offset="0" stop-color="{T["cyan"]}"/><stop offset=".55" stop-color="{T["violet"]}"/>'
            f'<stop offset="1" stop-color="{T["coral"]}"/>'
            + ("" if STATIC else '<animateTransform attributeName="gradientTransform" type="rotate" '
               'values="0 .5 .5;360 .5 .5" dur="14s" repeatCount="indefinite"/>')
            + '</linearGradient>'
            f'<clipPath id="typeclip"><rect x="40" y="40" width="250" height="30" '
            f'{anim("type", 1.0, 0.2, "left", "animation-timing-function:steps(17)")}/></clipPath>')
    b.append(f"<defs>{defs}</defs>")
    # ink swirl: frame 0 always underneath, the rest crossfade over it in a loop
    n = len(frames)
    step = INK_LOOP / n
    b.append(f'<g clip-path="url(#card)" style="animation:fade 1.2s both">')
    for i, uri in enumerate(frames):
        style = "" if i == 0 else (f' opacity="0" style="animation:xf {INK_LOOP}s linear '
                                   f'{i * step - INK_LOOP:.2f}s infinite"')
        b.append(f'<image href="{uri}" x="0" y="0" width="{W}" height="{H}" preserveAspectRatio="none"{style}/>')
    b.append(f'<rect width="{W}" height="{H}" fill="url(#scrim)"/></g>')
    # the frame 0 -> frame 1 crossfade wraps into frame n-1 -> frame 0 because frame 0 is the base layer
    p1, p2 = 100 / n, 200 / n
    xf = f"@keyframes xf{{0%{{opacity:0}}{p1:.3f}%{{opacity:1}}{p2:.3f}%{{opacity:0}}100%{{opacity:0}}}}"

    b.append(f'<g clip-path="url(#typeclip)"><text x="44" y="62" class="mono" font-size="15" fill="{T["cyan"]}">'
             f'~/{escape(NAME.lower())} $ <tspan fill="{T["text"]}">whoami</tspan></text></g>')
    b.append(f'<rect x="220" y="49" width="9" height="17" fill="{T["cyan"]}" '
             f'style="animation:blink 1s steps(1) 1.2s 4 both"/>')
    b.append(f'<text x="38" y="166" class="serif" font-size="108" fill="url(#shine)" letter-spacing="-2" '
             f'{anim("rise", 0.9, 0.55)}>{escape(NAME)}</text>')
    b.append(f'<text x="42" y="212" class="serif" font-style="italic" font-size="27" fill="{T["amber"]}" '
             f'{anim("rise", 0.8, 0.85)}>{escape(TAGLINE)}</text>')
    b.append(f'<text x="42" y="246" class="serif" font-size="21" fill="{T["body"]}" '
             f'{anim("rise", 0.8, 1.0)}>{escape(BLURB)}</text>')
    # plain labels with a square marker, like the legend on the stats card
    x = 43
    for i, (chip, accent) in enumerate(zip(CHIPS, ("cyan", "amber", "green"))):
        b.append(f'<g {anim("fade", 0.6, 1.25 + i * 0.12)}>'
                 f'<rect x="{x}" y="278" width="8" height="8" fill="{T[accent]}"/>'
                 f'<text x="{x + 15}" y="287" class="mono" font-size="13" fill="{T["body"]}">{escape(chip)}</text></g>')
        x += 15 + len(chip) * 7.8 + 24
    rows = ascii_sphere(24, 46)
    b.append('<g class="mono" font-size="11" fill="url(#art)">')
    for i, row in enumerate(rows):
        if row.strip():
            b.append(f'<text x="520" y="{40 + i * 10.6:.1f}" style="white-space:pre;animation:fade .25s '
                     f'{0.3 + i * 0.045:.3f}s both">{escape(row)}</text>')
    b.append("</g>")
    return svg(W, H, "".join(b), extra_css=xf, label=f"{NAME}: {TAGLINE} {BLURB}")


def stats(d: dict) -> str:
    W, H = 840, 252
    days = [(dd, c) for w in d["weeks"] for dd, c in w]
    longest, current = streaks(days)
    b = [f'<text x="36" y="46" class="mono" font-size="13" fill="{T["muted"]}">// activity</text>',
         f'<text x="{W - 36}" y="46" text-anchor="end" class="mono" font-size="12" fill="{T["muted"]}">last 12 months</text>']
    items = [("contributions", d["total_contributions"], "cyan"), ("commits", d["total_commits"], "amber"),
             ("best streak, days", longest, "coral"), ("current streak, days", current, "green")]
    colw = (W - 72) / 4
    for i, (label, val, key) in enumerate(items):
        x = 36 + i * colw
        delay = 0.2 + i * 0.12
        if i:
            b.append(f'<line x1="{x - 18:.1f}" y1="74" x2="{x - 18:.1f}" y2="140" stroke="{T["line"]}" stroke-width="1.5"/>')
        b.append(count_up(x, 116, val, delay + 0.15,
                          f'class="serif" font-size="46" fill="{T["text"]}"'))
        b.append(f'<g {anim("fade", 0.6, delay)}>'
                 f'<rect x="{x}" y="129" width="7" height="7" rx="1.5" fill="{T[key]}"/>'
                 f'<text x="{x + 14}" y="136" class="mono" font-size="12" fill="{T["muted"]}">{label}</text></g>')
    # weekly bars across the bottom
    weeks = d["weeks"][-16:]
    sums = [sum(c for _, c in w) for w in weeks]
    top = max(sums) or 1
    best = sums.index(max(sums))
    x0, x1, base, maxh, gap = 36, W - 36, 212, 44, 8
    bw = (x1 - x0 - gap * (len(sums) - 1)) / len(sums)
    b.append(f'<line x1="{x0}" y1="{base + 0.75}" x2="{x1}" y2="{base + 0.75}" stroke="{T["line"]}" stroke-width="1.5"/>')
    for i, s in enumerate(sums):
        h = max(2.0, s / top * maxh)
        x = x0 + i * (bw + gap)
        col = T["cyan"] if i == best else T["bar"]
        b.append(f'<rect x="{x:.1f}" y="{base - h:.1f}" width="{bw:.1f}" height="{h:.1f}" rx="2" fill="{col}" '
                 f'{anim("grow", 0.7, 0.5 + i * 0.03, "bottom")}/>')
    b.append(f'<text x="{x0}" y="{base + 22}" class="mono" font-size="11" fill="{T["muted"]}">'
             f'week of {mon(weeks[0][0][0])} {int(weeks[0][0][0][8:])}</text>')
    b.append(f'<text x="{x1}" y="{base + 22}" text-anchor="end" class="mono" font-size="11" fill="{T["muted"]}">'
             f'best week: {max(sums)} contributions</text>')
    return svg(W, H, "".join(b), label=f"{d['total_contributions']} contributions and {d['total_commits']} commits "
                                       f"in the last year; best streak {longest} days")


def graph(d: dict) -> str:
    W, H = 840, 196
    levels = T["levels"]
    counts = sorted(c for w in d["weeks"] for _, c in w if c)
    q = [counts[int(len(counts) * f)] if counts else 1 for f in (0.25, 0.5, 0.75)]
    cell, gap = 11, 3
    weeks = d["weeks"][-53:]
    x0 = (W - (len(weeks) * (cell + gap) - gap)) / 2
    y0 = 62
    b = [f'<text x="{x0}" y="36" class="mono" font-size="13" fill="{T["muted"]}">// contribution graph</text>']
    last_month = None
    for wi, week in enumerate(weeks):
        m = week[0][0][:7]
        if m != last_month and wi < len(weeks) - 2:
            if last_month is not None:
                b.append(f'<text x="{x0 + wi * (cell + gap)}" y="{y0 - 8}" class="mono" font-size="11" '
                         f'fill="{T["muted"]}">{mon(m + "-01")}</text>')
            last_month = m
        for date, c in week:
            row = (dt.date.fromisoformat(date).weekday() + 1) % 7  # rows start on Sunday
            lvl = 0 if c == 0 else 1 + sum(c > t for t in q)
            x, y = x0 + wi * (cell + gap), y0 + row * (cell + gap)
            style = "" if c == 0 else f' {anim("pop", 0.35, 0.2 + wi * 0.018 + row * 0.02)}'
            b.append(f'<rect x="{x:.1f}" y="{y}" width="{cell}" height="{cell}" rx="2.5" fill="{levels[lvl]}"{style}/>')
    yl = y0 + 7 * (cell + gap) + 22
    lx = W - x0 - 5 * (cell + gap) - 40
    b.append(f'<text x="{lx - 36}" y="{yl}" class="mono" font-size="11" fill="{T["muted"]}">less</text>')
    for i, col in enumerate(levels):
        b.append(f'<rect x="{lx + i * (cell + gap)}" y="{yl - 10}" width="{cell}" height="{cell}" rx="2.5" fill="{col}"/>')
    b.append(f'<text x="{lx + 5 * (cell + gap) + 6}" y="{yl}" class="mono" font-size="11" fill="{T["muted"]}">more</text>')
    b.append(f'<text x="{x0}" y="{yl}" class="mono" font-size="11" fill="{T["muted"]}">'
             f'updated {d["fetched_at"][:10]}</text>')
    return svg(W, H, "".join(b), label=f"Contribution graph: {d['total_contributions']} contributions")


# Project cards: the top of each one shows what the project does.
CARD_W, CARD_H, ART_H = 410, 262, 160


def sunset(w: int, h: int) -> np.ndarray:
    """A small painted landscape for the ASCII Studio card: sky, sun, two ridges, water."""
    u, v = np.meshgrid((np.arange(w) + 0.5) / w, (np.arange(h) + 0.5) / h)
    aspect = w / h
    hor = 0.66

    def mix(a, b, t):
        return np.array(a) * (1 - t[..., None]) + np.array(b) * t[..., None]

    def sky(vv):
        t = np.clip(vv / hor, 0, 1)
        return np.where((t < 0.55)[..., None], mix((.13, .12, .34), (.72, .27, .45), np.clip(t / .55, 0, 1)),
                        mix((.72, .27, .45), (1, .68, .36), np.clip((t - .55) / .45, 0, 1)))

    col = sky(v)
    clouds = np.clip(_fbm(u * 5, v * 16) * 2.4 - 1.05, 0, 1) * np.clip(1 - v / hor, 0, 1)
    col = col + clouds[..., None] * np.array((.55, .3, .25))
    r = np.hypot((u - 0.5) * aspect, v - 0.47)
    col = col + (np.exp(-r * 3.2) * .5)[..., None] * np.array((1, .6, .25))
    col = np.where((r < 0.19)[..., None], np.array((1, .93, .66)), col)
    for k, (base, amp, freq, c) in enumerate(((.5, .34, 4.2, (.42, .2, .42)), (.6, .3, 6.5, (.16, .1, .25)))):
        ridge = base + amp * (.5 - _fbm(u * freq + 7.3 * k + 2, np.full_like(u, 3.1 + k))) + .1 * np.cos((u - .5) * 6.28)
        shade = np.clip((v - ridge) * 2.5, 0, 1)
        col = np.where((v > ridge)[..., None], np.array(c) * (1 + .7 * shade[..., None]), col)
    water = sky(2 * hor - v - .1) * .55
    ripple = _vnoise(u * 16, v * 70)
    path = np.exp(-((u - .5) * aspect / (.16 + (v - hor) * .7)) ** 2) * (ripple > .42)
    water = water * (.7 + .5 * ripple[..., None]) + path[..., None] * np.array((1, .72, .4))
    return np.clip(np.where((v > hor)[..., None], water, col), 0, 1)


def webp(rgb: np.ndarray) -> str:
    buf = io.BytesIO()
    Image.fromarray((np.clip(rgb, 0, 1) * 255).astype(np.uint8), "RGB").save(buf, "WEBP", quality=86, method=6)
    return "data:image/webp;base64," + base64.b64encode(buf.getvalue()).decode()


def art_ascii(d: dict, accent: str) -> tuple[str, str]:
    """A photo and its ASCII version, with the line between them sweeping back and forth."""
    W, H = CARD_W, ART_H
    fs, cw, lh = 9, 5.4, 8
    cols, rows = math.ceil(W / cw), H // lh
    photo = sunset(W, H)
    cells = sunset(cols, rows)
    lum = cells @ np.array((.3, .59, .11))
    rank = lum.ravel().argsort().argsort().reshape(lum.shape) / lum.size  # spread evenly over the characters
    lum = .5 * rank + .5 * (lum - lum.min()) / (lum.max() - lum.min())
    bright = cells / np.maximum(cells.max(axis=2, keepdims=True), .01)
    ink = cells * .3 + bright * .7 * (.6 + .4 * lum[..., None])
    b = [f'<defs><pattern id="ink" patternUnits="userSpaceOnUse" width="{W}" height="{H}">'
         f'<image href="{webp(ink)}" width="{W}" height="{H}" preserveAspectRatio="none"/></pattern>'
         f'<clipPath id="wipe"><rect x="{W / 2}" y="0" width="{W * 1.5}" height="{H}" class="sweep"/></clipPath></defs>',
         f'<rect width="{W}" height="{H}" fill="#07080c"/>',
         f'<g class="mono" font-weight="700" font-size="{fs}" fill="url(#ink)" style="font-variant-ligatures:none">']
    for y in range(rows):
        row = "".join(RAMP[min(9, int(1 + lum[y, x] * 8.99))] for x in range(cols))
        b.append(f'<text x="0" y="{(y + 1) * lh - 1}" xml:space="preserve">{escape(row)}</text>')
    b.append("</g>")
    b.append(f'<g clip-path="url(#wipe)"><image href="{webp(photo)}" width="{W}" height="{H}"/></g>')
    b.append(f'<rect x="{W / 2 - 1}" y="0" width="2" height="{H}" fill="#fff" class="sweep"/>')
    css = ("@keyframes sweep{0%{transform:translateX(150px)}100%{transform:translateX(-150px)}}"
           ".sweep{animation:sweep 6s cubic-bezier(.6,0,.4,1) infinite alternate}")
    return "".join(b), css


def art_moola(d: dict, accent: str) -> tuple[str, str]:
    """The bot's real account value, from the log it commits every day."""
    W, H = CARD_W, ART_H
    vals = [v for _, v in d["moola"]]
    start = 100_000
    lo, hi = min(vals + [start]), max(vals + [start])
    x0, x1, y0, y1 = 0, W - 30, 74, H - 20
    pts = [(x0 + (x1 - x0) * i / (len(vals) - 1), y1 - (v - lo) / ((hi - lo) or 1) * (y1 - y0))
           for i, v in enumerate(vals)]
    line = "M" + "L".join(f"{x:.1f} {y:.1f}" for x, y in pts)
    sy = y1 - (start - lo) / ((hi - lo) or 1) * (y1 - y0)
    ex, ey = pts[-1]
    b = [f'<defs><linearGradient id="area" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="{accent}" '
         f'stop-opacity=".28"/><stop offset="1" stop-color="{accent}" stop-opacity="0"/></linearGradient></defs>',
         f'<text x="24" y="42" class="serif" font-size="32" fill="{T["text"]}">${vals[-1]:,.0f}</text>',
         f'<text x="{W - 24}" y="30" text-anchor="end" class="mono" font-size="11" fill="{T["muted"]}">'
         f'started with $100,000</text>',
         f'<text x="{W - 24}" y="45" text-anchor="end" class="mono" font-size="11" fill="{T["muted"]}">'
         f'day {len(vals)}, fake money</text>',
         f'<line x1="0" x2="{W}" y1="{sy:.1f}" y2="{sy:.1f}" stroke="{T["muted"]}" stroke-opacity=".6" stroke-dasharray="2 5"/>',
         f'<path d="{line}L{ex:.1f} {H}L0 {H}Z" fill="url(#area)" style="animation:fade 1s 1.2s both"/>',
         f'<path d="{line}" fill="none" stroke="{accent}" stroke-width="2" stroke-linejoin="round" pathLength="1" '
         f'class="draw"/>',
         f'<circle cx="{ex:.1f}" cy="{ey:.1f}" r="4" fill="{accent}" class="ping"/>',
         f'<circle cx="{ex:.1f}" cy="{ey:.1f}" r="4" fill="{accent}" style="animation:fade .3s 1.8s both"/>']
    css = ("@keyframes draw{from{stroke-dasharray:1 1;stroke-dashoffset:1}to{stroke-dasharray:1 1;stroke-dashoffset:0}}"
           ".draw{animation:draw 1.8s .2s cubic-bezier(.5,0,.3,1) both}"
           "@keyframes ping{0%{transform:scale(1);opacity:.6}70%,100%{transform:scale(4);opacity:0}}"
           ".ping{transform-box:fill-box;transform-origin:center;animation:ping 2.4s 2s infinite both}")
    return "".join(b), css


def art_uniwash(d: dict, accent: str) -> tuple[str, str]:
    """A row of machines as the app shows them: running with a timer, done, or no timer."""
    W = CARD_W
    machines = [(24, .55), (7, .85), ("done", 1), (41, .2), (None, 0)]
    mw, gap, top, mh = 62, 13, 22, 92
    x = (W - (mw * 5 + gap * 4)) / 2
    b = []
    for i, (state, frac) in enumerate(machines):
        on, done = isinstance(state, int), state == "done"
        col = accent if on else T["green"] if done else T["muted"]
        cx, cy, r = x + mw / 2, top + 55, 21
        b.append(f'<g {anim("rise", 0.6, 0.1 + i * 0.09)}>'
                 f'<rect x="{x}" y="{top}" width="{mw}" height="{mh}" rx="5" fill="{T["bg"]}" stroke="{T["bar"]}" stroke-width="1.5"/>'
                 f'<line x1="{x}" x2="{x + mw}" y1="{top + 21}" y2="{top + 21}" stroke="{T["bar"]}" stroke-width="1.5"/>'
                 f'<rect x="{x + 9}" y="{top + 8}" width="18" height="6" fill="{T["bar"]}"/>'
                 f'<rect x="{x + mw - 15}" y="{top + 8}" width="6" height="6" fill="{col}"/>'
                 f'<circle cx="{cx}" cy="{cy}" r="{r + 4}" fill="none" stroke="{T["bar"]}" stroke-width="3"/>')
        if frac:
            b.append(f'<circle cx="{cx}" cy="{cy}" r="{r + 4}" fill="none" stroke="{col}" stroke-width="3" pathLength="100" '
                     f'stroke-dasharray="{frac * 100:.0f} 100" transform="rotate(-90 {cx} {cy})"/>')
        b.append(f'<circle cx="{cx}" cy="{cy}" r="{r - 1}" fill="{T["panel"]}"/>')
        if state is not None:  # clothes: tumbling while it runs, in a heap when done
            heap = "".join(f'<rect x="{cx + dx - ww / 2}" y="{cy + dy - 4}" width="{ww}" height="8" rx="3" '
                           f'transform="rotate({a} {cx + dx} {cy + dy})" fill="{T[c]}"/>' for dx, dy, ww, a, c in
                           ((-8, 7, 17, 48, "cyan"), (2, 13, 18, -6, "coral"), (11, 6, 15, -52, "amber"), (0, 5, 14, 14, "violet")))
            b.append(f'<g style="transform-box:view-box;transform-origin:{cx}px {cy}px;'
                     f'{f"animation:spin {2.2 + i * .3:.1f}s linear infinite" if on else ""}">{heap}</g>')
        label = f"{state} min" if on else state or "no timer"
        b.append(f'<text x="{cx}" y="{top + mh + 21}" text-anchor="middle" class="mono" font-size="11.5" '
                 f'fill="{T["text"] if on else col}">{label}</text></g>')
        x += mw + gap
    return "".join(b), "@keyframes spin{to{transform:rotate(360deg)}}"


def art_docsearch(d: dict, accent: str) -> tuple[str, str]:
    """A misspelt search, the program's own correction message, and ranked results."""
    W = CARD_W
    typed, fixed = "boundry", "boundary"
    b = [f'<rect x="24" y="18" width="{W - 48}" height="30" rx="3" fill="{T["bg"]}" stroke="{accent}" stroke-width="1.5"/>',
         f'<text x="36" y="38" class="mono" font-size="14" fill="{accent}">&gt;</text>']
    for i, ch in enumerate(typed):
        b.append(f'<text x="{54 + i * 8.4:.1f}" y="38" class="mono" font-size="14" fill="{T["text"]}" '
                 f'style="animation:reveal {0.4 + i * 0.11:.2f}s both">{ch}</text>')
    b.append(f'<rect x="{56 + len(typed) * 8.4:.1f}" y="26" width="8" height="15" fill="{accent}" '
             f'style="animation:blink 1.1s steps(1) infinite"/>')
    b.append(f'<text x="24" y="69" class="mono" font-size="11" fill="{T["muted"]}" style="animation:fade .4s 1.4s both">'
             f'No exact match for "{typed}", using "{fixed}"</text>')
    hits = [("the ", " layer over a flat plate", 44), ("airflow near the ", " of a wing", 30), ("heat lost across a ", "", 17)]
    for i, (pre, post, score) in enumerate(hits):
        y, cw = 94 + i * 23, 7.2
        hx = 46 + len(pre) * cw
        b.append(f'<g {anim("rise", 0.5, 1.7 + i * 0.14)}>'
                 f'<text x="24" y="{y}" class="mono" font-size="12" fill="{T["muted"]}">{i + 1}</text>'
                 f'<rect x="{hx - 2:.1f}" y="{y - 12}" width="{len(fixed) * cw + 4:.1f}" height="16" fill="{accent}" fill-opacity=".28"/>'
                 f'<text x="46" y="{y}" class="mono" font-size="12" fill="{T["body"]}" xml:space="preserve">{pre}'
                 f'<tspan fill="{T["text"]}">{fixed}</tspan>{post}</text>'
                 f'<rect x="{W - 24 - score}" y="{y - 7}" width="{score}" height="5" fill="{accent}"/></g>')
    return "".join(b), ""


ART = {"ascii-studio-web": art_ascii, "Moola": art_moola, "laundry-board": art_uniwash, "docsearch": art_docsearch}


def repo_card(name: str, accent_key: str, d: dict) -> str:
    W, H = CARD_W, CARD_H
    info = d["repos"][name]
    title = TITLES.get(name, name)
    desc = DESCRIPTIONS.get(name) or info["description"]
    art, css = ART[name](d, T[accent_key])
    b = [f'<clipPath id="card"><rect x="1" y="1" width="{W - 2}" height="{H - 2}" rx="16"/></clipPath>'
         f'<clipPath id="art"><rect width="{W}" height="{ART_H}"/></clipPath>'
         f'<g clip-path="url(#card)"><g clip-path="url(#art)"><rect width="{W}" height="{ART_H}" fill="{T["panel"]}"/>{art}</g>'
         f'<rect y="{ART_H}" width="{W}" height="1.5" fill="{T["line"]}"/></g>',
         f'<text x="24" y="{ART_H + 37}" class="serif" font-size="29" fill="{T["text"]}">{escape(title)}</text>']
    lang = LANG_OVERRIDE.get(name, info["language"])
    if lang:
        b.append(f'<text x="{W - 24}" y="{ART_H + 34}" text-anchor="end" class="mono" font-size="12" fill="{T["muted"]}">{escape(lang)}</text>'
                 f'<rect x="{W - 24 - len(lang) * 7.2 - 15:.1f}" y="{ART_H + 25.5}" width="8" height="8" '
                 f'fill="{LANG_COLORS.get(lang, T["muted"])}"/>')
    for i, ln in enumerate(textwrap.wrap(desc, 52)[:2]):
        b.append(f'<text x="24" y="{ART_H + 62 + i * 21}" class="serif" font-size="17.5" fill="{T["body"]}">{escape(ln)}</text>')
    return svg(W, H, "".join(b), extra_css=css, label=f"{title}: {desc}")


# ---------------------------------------------------------------- readme changelog
START, END = "<!-- changelog:start -->", "<!-- changelog:end -->"


def md_escape(text: str) -> str:
    for ch in "\\`*_[]|#":
        text = text.replace(ch, "\\" + ch)
    return text.replace("<", "&lt;").replace(">", "&gt;")


def changelog_md(commits: list[dict]) -> str:
    lines, last_day = [], None
    for c in commits:
        when = dt.datetime.fromisoformat(c["date"].replace("Z", "+00:00")).astimezone(CHANGELOG_TZ)
        day = f"{when:%b} {when.day}, {when.year}"
        if day != last_day:
            lines += (["", f"**{day}**", ""] if lines else [f"**{day}**", ""])
            last_day = day
        lines.append(f"- [`{c['sha']}`]({c['url']}) [{c['repo']}]({c['repo_url']}) · {md_escape(c['message'])}")
    return "\n".join(lines) if lines else "_No public commits yet._"


def update_readme(commits: list[dict]) -> None:
    text = README.read_text()
    if START not in text or END not in text:
        print("README has no changelog markers; skipping")
        return
    head, rest = text.split(START, 1)
    _, tail = rest.split(END, 1)
    README.write_text(f"{head}{START}\n{changelog_md(commits)}\n{END}{tail}")


# ---------------------------------------------------------------- main
def main() -> None:
    global T
    if os.environ.get("OFFLINE") == "1":
        d = json.loads(DATA.read_text())
    else:
        try:
            d = fetch()
            DATA.parent.mkdir(exist_ok=True)
            DATA.write_text(json.dumps(d, indent=1))
        except Exception as e:  # keep last good data rather than failing the daily run
            if not DATA.exists():
                raise
            print(f"fetch failed ({e}); rendering cached data")
            d = json.loads(DATA.read_text())
    CARDS.mkdir(exist_ok=True)
    for theme, suffix in (("dark", ""), ("light", "-light")):
        T = THEMES[theme]
        frames = ink_frames(INK_W, INK_H, 1 if STATIC else INK_N, T["ink"])
        (CARDS / f"hero{suffix}.svg").write_text(hero(d, frames))
        (CARDS / f"stats{suffix}.svg").write_text(stats(d))
        (CARDS / f"graph{suffix}.svg").write_text(graph(d))
        for i, (name, accent) in enumerate(FEATURED):
            (CARDS / f"repo-{name.lower()}{suffix}.svg").write_text(repo_card(name, accent, d))
    update_readme(d.get("commits", []))
    for f in sorted(CARDS.glob("*.svg")):
        print(f"{f.relative_to(ROOT)}  {f.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
