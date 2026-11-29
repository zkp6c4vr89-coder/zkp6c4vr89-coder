#!/usr/bin/env python3
"""Render the animated SVG cards used by the profile README.

    python scripts/render_readme_cards.py           # fetch fresh data (needs GH_TOKEN or GITHUB_TOKEN), then render
    OFFLINE=1 python scripts/render_readme_cards.py # render from data/profile.json without fetching
    STATIC=1 python scripts/render_readme_cards.py  # render the final frame only (for screenshots / review)

GitHub serves README images through <img>, so each SVG must be fully self-contained:
no scripts, no external requests. Animation is CSS keyframes + SMIL; fonts are subset
WOFF files embedded as base64 data URIs. Everything settles to its final state under
prefers-reduced-motion.
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import math
import os
import textwrap
import urllib.request
from pathlib import Path
from xml.sax.saxutils import escape

# ---------------------------------------------------------------- config
LOGIN = "zkp6c4vr89-coder"
NAME = "Nandhu"
TAGLINE = "Computer Science student at UNM."
BLURB = "I build games, ASCII art tools and small bots."
CHIPS = ["Semenyih, Malaysia", "ascii.studio", "Godot · Python · JS · C"]
# Featured repos, in order. Swap freely; descriptions/languages are fetched live.
FEATURED = [
    ("mahjong-roguelike", "#f2b84b"),
    ("ascii-studio-web", "#56d4dd"),
    ("Moola", "#7ee787"),
    ("tiktok-xhs-signing-analysis", "#b392f0"),
]

# GitHub's linguist counts exported web builds; show the language the project is written in.
LANG_OVERRIDE = {"mahjong-roguelike": "GDScript"}

ROOT = Path(__file__).resolve().parent.parent
CARDS = ROOT / "cards"
DATA = ROOT / "data" / "profile.json"
FONTS = ROOT / "fonts"
STATIC = os.environ.get("STATIC") == "1"

INK = "#0f1216"
PAPER = "#ece8df"
MUTED = "#8b919c"
LINE = "#262b33"
CYAN = "#56d4dd"
AMBER = "#f2b84b"
CORAL = "#ff7b72"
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


def fetch() -> dict:
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        raise RuntimeError("set GH_TOKEN or GITHUB_TOKEN (or OFFLINE=1)")
    u = gql(QUERY, {"login": LOGIN}, token)["user"]
    cal = u["contributionsCollection"]["contributionCalendar"]
    repos = {n["name"]: n for n in u["pinned"]["nodes"]}
    return {
        "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "created_at": u["createdAt"],
        "public_repos": u["repositories"]["totalCount"],
        "total_contributions": cal["totalContributions"],
        "total_commits": u["contributionsCollection"]["totalCommitContributions"],
        "weeks": [[[d["date"], d["contributionCount"]] for d in w["contributionDays"]] for w in cal["weeks"]],
        "repos": {name: {
            "description": (repos.get(name) or {}).get("description") or "",
            "url": (repos.get(name) or {}).get("url") or f"https://github.com/{LOGIN}/{name}",
            "stars": (repos.get(name) or {}).get("stargazerCount", 0),
            "language": ((repos.get(name) or {}).get("primaryLanguage") or {}).get("name") or "",
        } for name, _ in FEATURED},
    }


def streaks(days: list[tuple[str, int]]) -> tuple[int, int]:
    longest = run = 0
    for _, c in days:
        run = run + 1 if c else 0
        longest = max(longest, run)
    cur = 0
    seq = list(days)
    if seq and seq[-1][1] == 0:  # today not yet counted: start from yesterday
        seq = seq[:-1]
    for _, c in reversed(seq):
        if not c:
            break
        cur += 1
    return longest, cur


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


BASE_CSS = f"""
.serif{{font-family:'Serif',Georgia,serif}} .mono{{font-family:'Mono',ui-monospace,Menlo,monospace}}
.paper{{fill:{PAPER}}} .muted{{fill:{MUTED}}}
@keyframes rise{{from{{opacity:0;transform:translateY(14px)}}}}
@keyframes fade{{from{{opacity:0}}}}
@keyframes grow{{from{{transform:scaleY(0)}}}}
@keyframes pop{{from{{opacity:0;transform:scale(.2)}}}}
@keyframes swing{{from{{opacity:0;transform:translateY(18px) rotate(-1.5deg)}}}}
@keyframes type{{from{{transform:scaleX(0)}}}}
@keyframes blink{{50%{{opacity:0}}}}
@keyframes reveal{{0%,99%{{opacity:0}}}}
@keyframes drift{{to{{transform:translateX(-50%)}}}}
@keyframes pulse{{0%{{opacity:.9;transform:scale(1)}}100%{{opacity:0;transform:scale(2.6)}}}}
@media (prefers-reduced-motion:reduce){{*{{animation:none!important}} .smil{{display:none}}}}
"""


def svg(w: int, h: int, body: str, extra_css: str = "", label: str = "") -> str:
    css = BASE_CSS + extra_css
    if STATIC:
        css += "*{animation:none!important} .smil{display:none}"
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
            f'role="img" aria-label="{escape(label)}"><title>{escape(label)}</title>'
            f"<style>{font_css(body)}{css}</style>"
            f'<rect x="1" y="1" width="{w-2}" height="{h-2}" rx="16" fill="{INK}" stroke="{LINE}" stroke-width="1.5"/>'
            f"{body}</svg>")


def anim(name: str, dur: float, delay: float, origin: str = "center", extra: str = "") -> str:
    return (f'style="animation-name:{name};animation-duration:{dur}s;animation-delay:{delay:.3f}s;'
            f'animation-fill-mode:both;animation-timing-function:cubic-bezier(.2,.8,.2,1);'
            f'transform-box:fill-box;transform-origin:{origin};{extra}"')


def count_up(x: float, y: float, value: int, start: float, cls: str, attrs: str = "", frames: int = 18,
             step: float = 0.05) -> str:
    """Odometer-style count-up with SMIL <set>, ending on a CSS-revealed final value."""
    end = start + frames * step
    parts = [f'<g class="smil">']
    for i in range(frames):
        v = round(value * (1 - (1 - (i + 1) / (frames + 1)) ** 3))
        t0, t1 = start + i * step, start + (i + 1) * step
        parts.append(f'<text x="{x}" y="{y}" class="{cls}" {attrs} opacity="0">{v}'
                     f'<set attributeName="opacity" to="1" begin="{t0:.3f}s"/>'
                     f'<set attributeName="opacity" to="0" begin="{t1:.3f}s"/></text>')
    parts.append("</g>")
    parts.append(f'<text x="{x}" y="{y}" class="{cls}" {attrs} '
                 f'style="animation:reveal {end:.3f}s both">{value}</text>')
    return "".join(parts)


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
            # tilted ring
            ry = y - x * 0.28
            ring = (x / 1.1) ** 2 + (ry / 0.24) ** 2
            d2 = x * x + y * y
            if d2 <= 0.62:
                z = math.sqrt(0.62 - d2)
                b = max(0.0, (x * lx + y * ly + z * lz) / math.sqrt(0.62))
                ch = RAMP[min(len(RAMP) - 1, 1 + int(b * (len(RAMP) - 1.01)))]
                if 0.78 < ring < 1.0 and ry > 0:  # ring passes in front of the lower half
                    ch = "~"
            elif 0.72 < ring < 1.05:
                ch = "-" if ring > 0.9 else "="
            line.append(ch)
        out.append("".join(line))
    return out


def hero(d: dict) -> str:
    W, H = 840, 320
    b = []
    b.append(f'<defs><linearGradient id="shine" x1="0" x2="1" y1="0" y2="0" gradientUnits="objectBoundingBox">'
             f'<stop offset="0" stop-color="{PAPER}"/><stop offset=".42" stop-color="{PAPER}"/>'
             f'<stop offset=".5" stop-color="{AMBER}"/><stop offset=".58" stop-color="{PAPER}"/>'
             f'<stop offset="1" stop-color="{PAPER}"/>'
             + ("" if STATIC else '<animateTransform attributeName="gradientTransform" type="translate" '
                'values="-1 0;1 0" dur="1.6s" begin="1.1s" fill="freeze"/>')
             + '</linearGradient>'
             f'<linearGradient id="art" x1="0" x2="1" y1="0" y2="1">'
             f'<stop offset="0" stop-color="{CYAN}"/><stop offset=".55" stop-color="#b392f0"/>'
             f'<stop offset="1" stop-color="{CORAL}"/>'
             + ("" if STATIC else '<animateTransform attributeName="gradientTransform" type="rotate" '
                'values="0 .5 .5;360 .5 .5" dur="14s" repeatCount="indefinite"/>')
             + '</linearGradient>'
             f'<clipPath id="typeclip"><rect x="40" y="40" width="250" height="30" '
             f'{anim("type", 1.0, 0.2, "left", "animation-timing-function:steps(17)")}/></clipPath></defs>')
    # prompt line, typed in
    b.append(f'<g clip-path="url(#typeclip)"><text x="44" y="62" class="mono" font-size="15" fill="{CYAN}">'
             f'~/{escape(NAME.lower())} $ <tspan class="paper">whoami</tspan></text></g>')
    b.append(f'<rect x="220" y="49" width="9" height="17" fill="{CYAN}" '
             f'style="animation:blink 1s steps(1) 1.2s 4 both"/>')
    # name
    b.append(f'<text x="38" y="166" class="serif" font-size="108" fill="url(#shine)" letter-spacing="-2" '
             f'{anim("rise", 0.9, 0.55)}>{escape(NAME)}</text>')
    b.append(f'<text x="42" y="212" class="serif" font-style="italic" font-size="27" fill="{AMBER}" '
             f'{anim("rise", 0.8, 0.85)}>{escape(TAGLINE)}</text>')
    b.append(f'<text x="42" y="246" class="serif" font-size="21" fill="{MUTED}" '
             f'{anim("rise", 0.8, 1.0)}>{escape(BLURB)}</text>')
    # chips
    x = 42
    for i, chip in enumerate(CHIPS):
        w = 22 + len(chip) * 7.8
        b.append(f'<g {anim("pop", 0.5, 1.25 + i * 0.12, "left")}>'
                 f'<rect x="{x}" y="270" width="{w:.0f}" height="26" rx="13" fill="none" stroke="{LINE}" stroke-width="1.5"/>'
                 f'<text x="{x + 11}" y="288" class="mono" font-size="13" fill="{PAPER}">{escape(chip)}</text></g>')
        x += w + 10
    # ascii art, printed row by row
    rows = ascii_sphere(24, 46)
    b.append('<g class="mono" font-size="11" fill="url(#art)" xml:space="preserve">')
    for i, row in enumerate(rows):
        if row.strip():
            b.append(f'<text x="520" y="{40 + i * 10.6:.1f}" style="white-space:pre;animation:fade .25s '
                     f'{0.3 + i * 0.045:.3f}s both">{escape(row)}</text>')
    b.append("</g>")
    return svg(W, H, "".join(b), label=f"{NAME}: {TAGLINE} {BLURB}")


def stats(d: dict) -> str:
    W, H = 840, 240
    days = [(dd, c) for w in d["weeks"] for dd, c in w]
    longest, current = streaks(days)
    b = [f'<text x="36" y="44" class="mono" font-size="13" fill="{MUTED}">// activity · last 12 months</text>']
    items = [("contributions", d["total_contributions"], CYAN), ("commits", d["total_commits"], AMBER),
             ("longest streak", longest, CORAL), ("current streak", current, "#7ee787")]
    for i, (label, val, col) in enumerate(items):
        cx, cy = 36 + (i % 2) * 190, 108 + (i // 2) * 92
        delay = 0.25 + i * 0.15
        b.append(f'<g {anim("rise", 0.7, delay)}>'
                 f'<circle cx="{cx + 5}" cy="{cy - 44}" r="4" fill="{col}"/>'
                 f'<circle cx="{cx + 5}" cy="{cy - 44}" r="4" fill="none" stroke="{col}" '
                 f'style="transform-box:fill-box;transform-origin:center;animation:pulse 1.8s ease-out {delay + 0.6:.2f}s 3 both"/>'
                 f'<text x="{cx + 16}" y="{cy - 40}" class="mono" font-size="12" fill="{MUTED}">{label}</text></g>')
        suffix = " d" if "streak" in label else ""
        b.append(count_up(cx, cy, val, delay + 0.2, "serif", f'font-size="52" fill="{PAPER}"'))
        if suffix:
            b.append(f'<text x="{cx + 28 * len(str(val)) + 6}" y="{cy}" class="serif" font-style="italic" '
                     f'font-size="22" fill="{MUTED}" {anim("fade", 0.4, delay + 1.1)}>{"day" if val == 1 else "days"}</text>')
    # monthly bars
    months: dict[str, int] = {}
    for dd, c in days:
        months[dd[:7]] = months.get(dd[:7], 0) + c
    keys = sorted(months)[-6:]
    vals = [months[k] for k in keys]
    top = max(vals) or 1
    best = vals.index(max(vals))
    x0, base, maxh, bw, gap = 450, 196, 120, 42, 18
    b.append(f'<line x1="{x0 - 6}" y1="{base}" x2="{x0 + len(keys) * (bw + gap) - gap + 6}" y2="{base}" stroke="{LINE}" stroke-width="1.5"/>')
    for i, (k, v) in enumerate(zip(keys, vals)):
        h = max(3, v / top * maxh)
        x = x0 + i * (bw + gap)
        col = CYAN if i == best else "#2f3a46"
        delay = 0.5 + i * 0.1
        b.append(f'<rect x="{x}" y="{base - h:.1f}" width="{bw}" height="{h:.1f}" rx="5" fill="{col}" '
                 f'{anim("grow", 0.8, delay, "bottom")}/>')
        b.append(f'<text x="{x + bw / 2}" y="{base - h - 8:.1f}" text-anchor="middle" class="mono" font-size="12" '
                 f'fill="{PAPER if i == best else MUTED}" {anim("fade", 0.4, delay + 0.6)}>{v}</text>')
        mon = dt.date.fromisoformat(k + "-01").strftime("%b").lower()
        b.append(f'<text x="{x + bw / 2}" y="{base + 20}" text-anchor="middle" class="mono" font-size="12" '
                 f'fill="{MUTED}">{mon}</text>')
    return svg(W, H, "".join(b), label=f"{d['total_contributions']} contributions in the last year, "
                                       f"longest streak {longest} days")


def graph(d: dict) -> str:
    W, H = 840, 196
    levels = ["#181c23", "#173843", "#1b5f6b", "#2a95a3", CYAN]
    counts = sorted(c for w in d["weeks"] for _, c in w if c)
    q = [counts[int(len(counts) * f)] if counts else 1 for f in (0.25, 0.5, 0.75)]
    cell, gap = 11, 3
    weeks = d["weeks"][-53:]
    x0 = (W - (len(weeks) * (cell + gap) - gap)) / 2
    y0 = 62
    b = [f'<text x="{x0}" y="36" class="mono" font-size="13" fill="{MUTED}">// contribution graph</text>']
    last_month = None
    for wi, week in enumerate(weeks):
        m = week[0][0][:7]
        if m != last_month and wi < len(weeks) - 2:
            if last_month is not None:
                mon = dt.date.fromisoformat(m + "-01").strftime("%b").lower()
                b.append(f'<text x="{x0 + wi * (cell + gap)}" y="{y0 - 8}" class="mono" font-size="11" fill="{MUTED}">{mon}</text>')
            last_month = m
        for di, (date, c) in enumerate(week):
            dow = dt.date.fromisoformat(date).weekday()  # 0=Mon
            row = (dow + 1) % 7  # GitHub rows start on Sunday
            lvl = 0 if c == 0 else 1 + sum(c > t for t in q)
            x, y = x0 + wi * (cell + gap), y0 + row * (cell + gap)
            style = "" if c == 0 else f' {anim("pop", 0.35, 0.2 + wi * 0.018 + row * 0.02)}'
            b.append(f'<rect x="{x:.1f}" y="{y}" width="{cell}" height="{cell}" rx="2.5" fill="{levels[lvl]}"{style}/>')
    lx = W - x0 - 5 * (cell + gap) - 40
    b.append(f'<text x="{lx - 36}" y="{y0 + 7 * (cell + gap) + 22}" class="mono" font-size="11" fill="{MUTED}">less</text>')
    for i, col in enumerate(levels):
        b.append(f'<rect x="{lx + i * (cell + gap)}" y="{y0 + 7 * (cell + gap) + 12}" width="{cell}" height="{cell}" rx="2.5" fill="{col}"/>')
    b.append(f'<text x="{lx + 5 * (cell + gap) + 6}" y="{y0 + 7 * (cell + gap) + 22}" class="mono" font-size="11" fill="{MUTED}">more</text>')
    b.append(f'<text x="{x0}" y="{y0 + 7 * (cell + gap) + 22}" class="mono" font-size="11" fill="{MUTED}">'
             f'updated {d["fetched_at"][:10]}</text>')
    return svg(W, H, "".join(b), label=f"Contribution graph: {d['total_contributions']} contributions")


MOTIFS = ["[1m][2p][3s][EW][RD][GD][9s]", ".:-=+*#%@%#*+=-:.", "$ /\\ \\/ $ /\\ /\\ \\/ ", "0x5f 0x3a 0x9c 0xe1 "]


def repo_card(name: str, accent: str, info: dict, idx: int) -> str:
    W, H = 410, 176
    delay = 0.1
    desc = info["description"] or "No description yet."
    lines = textwrap.wrap(desc, 44)
    if len(lines) > 3:
        lines = lines[:3]
        lines[-1] = lines[-1][:41].rstrip() + "…"
    b = [f'<g {anim("swing", 0.8, delay, "left bottom")}>']
    b.append(f'<rect x="1" y="1" width="6" height="{H - 2}" rx="3" fill="{accent}"/>')
    b.append(f'<text x="26" y="42" class="mono" font-weight="700" font-size="17" fill="{PAPER}">{escape(name)}</text>')
    b.append(f'<text x="{W - 24}" y="42" text-anchor="end" class="mono" font-size="15" fill="{accent}">↗</text>')
    for i, ln in enumerate(lines):
        b.append(f'<text x="26" y="{72 + i * 21}" class="serif" font-size="17.5" fill="#c9c5bc" '
                 f'{anim("fade", 0.5, delay + 0.35 + i * 0.08)}>{escape(ln)}</text>')
    lang = LANG_OVERRIDE.get(name, info["language"])
    if lang:
        b.append(f'<circle cx="31" cy="{H - 26}" r="5" fill="{LANG_COLORS.get(lang, MUTED)}"/>'
                 f'<text x="43" y="{H - 22}" class="mono" font-size="12" fill="{MUTED}">{escape(lang)}</text>')
    if info.get("stars"):
        b.append(f'<text x="{60 + len(lang) * 7.5}" y="{H - 22}" class="mono" font-size="12" fill="{MUTED}">★ {info["stars"]}</text>')
    b.append("</g>")
    # drifting ascii motif along the bottom-right
    motif = escape((MOTIFS[idx % len(MOTIFS)] + " ") * 6)
    b.append(f'<clipPath id="m{idx}"><rect x="200" y="{H - 40}" width="{W - 220}" height="24"/></clipPath>'
             f'<g clip-path="url(#m{idx})"><text x="200" y="{H - 22}" class="mono" font-size="11" fill="{accent}" '
             f'opacity=".45" xml:space="preserve" style="white-space:pre;animation:drift 18s linear infinite">'
             f'{motif}{motif}</text></g>')
    return svg(W, H, "".join(b), label=f"{name}: {desc}")


# ---------------------------------------------------------------- main
def main() -> None:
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
    (CARDS / "hero.svg").write_text(hero(d))
    (CARDS / "stats.svg").write_text(stats(d))
    (CARDS / "graph.svg").write_text(graph(d))
    for i, (name, accent) in enumerate(FEATURED):
        (CARDS / f"repo-{name.lower()}.svg").write_text(repo_card(name, accent, d["repos"][name], i))
    for f in sorted(CARDS.glob("*.svg")):
        print(f"{f.relative_to(ROOT)}  {f.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
