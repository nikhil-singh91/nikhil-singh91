#!/usr/bin/env python3
"""Regenerates the live parts of the profile README from the GitHub API.

Writes (each card in a light and a dark version, to match GitHub's theme):
  assets/header-*.svg     name banner
  assets/stats-*.svg      merged / in review / orgs / contributions
  assets/kubescape-*.svg  Kubescape spotlight: merged count, weekly merges, areas worked on
  assets/latest-*.svg     three most recently merged PRs
  assets/activity-*.svg   contribution heatmap (the README shows the snake from snake.yml instead)
  data/stats.json         the same data, machine-readable (the portfolio reads it)
  README.md               the KUBESCAPE / OTHER / ACTIVITY / UPDATED marker blocks

Standard library only. Needs GITHUB_TOKEN (the Actions token is enough: public data only).
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

USER = os.environ.get("GH_USER", "nikhil-singh91")
TOKEN = os.environ.get("GITHUB_TOKEN", "")
ROOT = Path(__file__).resolve().parent.parent
API = "https://api.github.com"

# Coursework / classroom repositories: real PRs, but not upstream open source.
EXCLUDE_OWNERS = {o.lower() for o in os.environ.get("EXCLUDE_OWNERS", "vikas0799,vikash2006-dot").split(",") if o}


def request(url: str, body: dict | None = None) -> dict:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "profile-live-stats",
    }
    if TOKEN:
        headers["Authorization"] = f"Bearer {TOKEN}"
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as res:
        return json.load(res)


def search_prs() -> list[dict]:
    q = f"author:{USER} type:pr -user:{USER}"
    items, page = [], 1
    while True:
        url = f"{API}/search/issues?" + urllib.parse.urlencode(
            {"q": q, "per_page": 100, "page": page, "sort": "created", "order": "desc"}
        )
        res = request(url)
        items += res["items"]
        if len(items) >= res["total_count"] or not res["items"] or page >= 10:
            return items
        page += 1


def classify(item: dict) -> dict:
    repo = "/".join(item["repository_url"].split("/")[-2:])
    merged_at = (item.get("pull_request") or {}).get("merged_at")
    state = "merged" if merged_at else item["state"]
    if state == "open" and item.get("draft"):
        state = "draft"
    return {
        "repo": repo,
        "number": item["number"],
        "title": item["title"],
        "state": state,
        "url": item["html_url"],
        "created_at": item["created_at"],
        "merged_at": merged_at,
    }


def contribution_calendar() -> dict | None:
    if not TOKEN:
        return None
    query = (
        "query($l:String!){user(login:$l){contributionsCollection{contributionCalendar{"
        "totalContributions weeks{contributionDays{date contributionCount}}}}}}"
    )
    try:
        res = request(f"{API}/graphql", {"query": query, "variables": {"l": USER}})
        cal = res["data"]["user"]["contributionsCollection"]["contributionCalendar"]
    except Exception as exc:  # the cards still render without it
        print(f"calendar: {exc}", file=sys.stderr)
        return None
    days = [(d["date"], d["contributionCount"]) for w in cal["weeks"] for d in w["contributionDays"]]
    # Current streak: today may still be empty, so start from yesterday in that case.
    i = len(days) - 1
    if days and days[i][1] == 0:
        i -= 1
    current = 0
    while i >= 0 and days[i][1] > 0:
        current += 1
        i -= 1
    longest = run = 0
    for _, c in days:
        run = run + 1 if c else 0
        longest = max(longest, run)
    return {
        "total": cal["totalContributions"],
        "current_streak": current,
        "longest_streak": longest,
        "active_days": sum(1 for _, c in days if c),
        "weeks": [[d["contributionCount"] for d in w["contributionDays"]] for w in cal["weeks"]],
        "best_day": max(days, key=lambda d: d[1]) if days else None,
    }


# ── Themes ────────────────────────────────────────────────────────────
# Matches GitHub's own light / dark palettes so the cards sit naturally on the profile.

PALETTE = {
    "light": {
        "bg": "#FFFFFF", "panel": "#F6F8FA", "line": "#D0D7DE", "text": "#1F2328", "muted": "#656D76",
        "indigo": "#4F46E5", "sky": "#0969DA", "green": "#1A7F37", "violet": "#8250DF",
        "heat": ["#EBEDF0", "#C7D2FE", "#A5B4FC", "#818CF8", "#4F46E5"],
    },
    "dark": {
        "bg": "#0D1117", "panel": "#161B22", "line": "#30363D", "text": "#E6EDF3", "muted": "#8B949E",
        "indigo": "#818CF8", "sky": "#58A6FF", "green": "#3FB950", "violet": "#A371F7",
        "heat": ["#161B22", "#1E3A8A", "#3B5BDB", "#818CF8", "#C4B5FD"],
    },
}
SANS = "-apple-system,BlinkMacSystemFont,'Segoe UI','Noto Sans',Helvetica,Arial,sans-serif"
MONO = "ui-monospace,SFMono-Regular,'SF Mono',Menlo,Consolas,monospace"


def esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def svg_open(w: int, h: int, label: str, c: dict) -> list[str]:
    return [
        f'<svg width="100%" viewBox="0 0 {w} {h}" fill="none" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="{esc(label)}">',
        "<defs>"
        f'<linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{c["indigo"]}"/><stop offset="1" stop-color="{c["sky"]}"/></linearGradient>'
        f'<clipPath id="card"><rect x="0.5" y="0.5" width="{w-1}" height="{h-1}" rx="12"/></clipPath>'
        "</defs>",
        f'<rect x="0.5" y="0.5" width="{w-1}" height="{h-1}" rx="12" fill="{c["bg"]}" stroke="{c["line"]}"/>',
    ]


def live_dot(x: float, y: float, text: str, c: dict, anchor: str = "end") -> str:
    tx = x - 14 if anchor == "end" else x + 14
    return (
        f'<circle cx="{x}" cy="{y-4}" r="4" fill="{c["green"]}">'
        '<animate attributeName="opacity" values="1;0.35;1" dur="2s" repeatCount="indefinite"/></circle>'
        f'<text x="{tx}" y="{y}" text-anchor="{anchor}" font-family="{MONO}" font-size="11" fill="{c["muted"]}">{esc(text)}</text>'
    )


# ── Header ────────────────────────────────────────────────────────────


def header_svg(c: dict) -> str:
    W, H = 1000, 230
    out = svg_open(W, H, "Nikhil Singh, open-source contributor to Kubescape", c)
    out.append(f'<rect x="0" y="0" width="{W}" height="4" fill="url(#g)" clip-path="url(#card)"/>')
    out.append(f'<text x="48" y="66" font-family="{MONO}" font-size="13" fill="{c["sky"]}">~/nikhil-singh91 $ whoami</text>')
    out.append(f'<text x="46" y="122" font-family="{SANS}" font-size="50" font-weight="700" fill="{c["text"]}">Nikhil Singh</text>')
    out.append(
        f'<text x="48" y="156" font-family="{SANS}" font-size="18" fill="{c["muted"]}">'
        f'Open-source contributor · <tspan fill="{c["indigo"]}" font-weight="600">Kubescape (CNCF)</tspan> · B.Tech AI &amp; ML</text>'
    )
    x = 48
    for chip in ("Go", "Kubernetes", "C++", "Python", "AI agents"):
        w = 18 + 8.2 * len(chip)
        out.append(
            f'<rect x="{x}" y="176" width="{w:.0f}" height="26" rx="13" fill="{c["panel"]}" stroke="{c["line"]}"/>'
            f'<text x="{x + w/2:.0f}" y="193" text-anchor="middle" font-family="{MONO}" font-size="12" fill="{c["text"]}">{chip}</text>'
        )
        x += w + 8
    # Hexagon cluster (Kubernetes-style nodes) with a slow pulse travelling through it.
    import math

    def hexagon(cx: float, cy: float, r: float) -> str:
        pts = " ".join(f"{cx + r*math.cos(math.radians(60*i - 30)):.1f},{cy + r*math.sin(math.radians(60*i - 30)):.1f}" for i in range(6))
        return pts

    cx0, cy0, r = 800, 118, 34
    dx, dy = r * math.sqrt(3), r * 1.5
    cells = [(0, 0), (1, 0), (-1, 0), (0.5, -1), (-0.5, -1), (0.5, 1), (-0.5, 1)]
    for i, (q, row) in enumerate(cells):
        cx, cy = cx0 + q * dx, cy0 + row * dy
        fill = "url(#g)" if i == 0 else c["panel"]
        out.append(
            f'<polygon points="{hexagon(cx, cy, r - 3)}" fill="{fill}" stroke="{c["line"]}" stroke-width="1.5" opacity="{1 if i == 0 else 0.9}">'
            + (f'<animate attributeName="stroke" values="{c["line"]};{c["indigo"]};{c["line"]}" dur="3.5s" begin="{i*0.5:.1f}s" repeatCount="indefinite"/>' if i else "")
            + "</polygon>"
        )
    out.append(f'<text x="{cx0}" y="{cy0 + 6}" text-anchor="middle" font-family="{MONO}" font-size="16" font-weight="700" fill="#FFFFFF">k8s</text>')
    out.append("</svg>")
    return "\n".join(out)


# ── Stats ─────────────────────────────────────────────────────────────


def stats_svg(s: dict, c: dict) -> str:
    W, H = 1000, 150
    out = svg_open(W, H, f'{s["merged"]} PRs merged, {s["open"]} in review, {s["projects"]} projects', c)
    out.append(f'<text x="28" y="36" font-family="{MONO}" font-size="12" fill="{c["muted"]}" letter-spacing="1.5">OPEN-SOURCE IMPACT</text>')
    out.append(live_dot(W - 28, 36, f'live · {s["updated_date"]}', c))
    tiles = [
        (s["merged"], "PRs merged", c["violet"]),
        (s["open"], "in review", c["green"]),
        (s["projects"], "orgs contributed to", c["sky"]),
        (s["contributions"] if s["contributions"] is not None else "—", "contributions this year", c["indigo"]),
    ]
    tw = (W - 56 - 3 * 14) / 4
    for i, (value, label, color) in enumerate(tiles):
        x = 28 + i * (tw + 14)
        out.append(
            f'<rect x="{x:.0f}" y="54" width="{tw:.0f}" height="74" rx="10" fill="{c["panel"]}" stroke="{c["line"]}"/>'
            f'<rect x="{x:.0f}" y="54" width="4" height="74" rx="2" fill="{color}"/>'
            f'<text x="{x + 22:.0f}" y="96" font-family="{SANS}" font-size="32" font-weight="700" fill="{c["text"]}">{value}</text>'
            f'<text x="{x + 22:.0f}" y="116" font-family="{SANS}" font-size="13" fill="{c["muted"]}">{label}</text>'
        )
    out.append("</svg>")
    return "\n".join(out)


# ── Kubescape spotlight ───────────────────────────────────────────────

SCOPE_RE = re.compile(r"^\w+\(([^)]+)\)")


def kubescape_svg(prs: list[dict], s: dict, c: dict) -> str:
    ks = [p for p in prs if p["repo"].split("/")[0].lower() == "kubescape"]
    merged = sorted([p for p in ks if p["state"] == "merged"], key=lambda p: p["merged_at"])
    active = [p for p in ks if p["state"] in ("open", "draft")]
    W, H = 1000, 270
    out = svg_open(W, H, f"Kubescape: {len(merged)} merged pull requests", c)
    out.append(f'<rect x="0" y="0" width="5" height="{H}" fill="url(#g)" clip-path="url(#card)"/>')
    out.append(f'<text x="36" y="44" font-family="{MONO}" font-size="12" fill="{c["sky"]}" letter-spacing="1.5">PRIMARY LFX ORGANIZATION</text>')
    out.append(f'<text x="34" y="82" font-family="{SANS}" font-size="30" font-weight="700" fill="{c["text"]}">Kubescape</text>')
    out.append(f'<text x="36" y="106" font-family="{SANS}" font-size="14" fill="{c["muted"]}">CNCF Kubernetes security platform · Go</text>')
    out.append(f'<text x="34" y="178" font-family="{SANS}" font-size="64" font-weight="800" fill="url(#g)">{len(merged)}</text>')
    out.append(f'<text x="36" y="204" font-family="{SANS}" font-size="15" fill="{c["text"]}">pull requests merged</text>')
    out.append(f'<text x="36" y="226" font-family="{SANS}" font-size="13" fill="{c["muted"]}">{len(active)} in review right now</text>')
    out.append(live_dot(W - 28, 44, f'live · {s["updated_date"]}', c))

    # Weekly merge timeline.
    gx, gy, gw, gh = 330, 70, 640, 110
    out.append(f'<text x="{gx}" y="{gy - 8}" font-family="{MONO}" font-size="11" fill="{c["muted"]}">merges per week</text>')
    if merged:
        def week(iso: str) -> datetime:
            d = datetime.fromisoformat(iso.replace("Z", "+00:00"))
            return (d - timedelta(days=d.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)

        start = week(merged[0]["merged_at"]) - timedelta(weeks=1)
        end = week(datetime.now(timezone.utc).isoformat())
        n = max(1, (end - start).days // 7 + 1)
        counts = [0] * n
        for p in merged:
            counts[min(n - 1, (week(p["merged_at"]) - start).days // 7)] += 1
        peak = max(counts) or 1
        bw = gw / n
        out.append(f'<line x1="{gx}" y1="{gy + gh}" x2="{gx + gw}" y2="{gy + gh}" stroke="{c["line"]}"/>')
        for i, k in enumerate(counts):
            h = 0 if k == 0 else max(6, gh * k / peak)
            x = gx + i * bw + bw * 0.18
            if h:
                out.append(
                    f'<rect x="{x:.1f}" y="{gy + gh - h:.1f}" width="{bw*0.64:.1f}" height="{h:.1f}" rx="4" fill="url(#g)">'
                    f'<animate attributeName="height" from="0" to="{h:.1f}" dur="0.9s" begin="{i*0.08:.2f}s" fill="freeze"/>'
                    f'<animate attributeName="y" from="{gy + gh}" to="{gy + gh - h:.1f}" dur="0.9s" begin="{i*0.08:.2f}s" fill="freeze"/></rect>'
                    f'<text x="{x + bw*0.32:.1f}" y="{gy + gh - h - 6:.1f}" text-anchor="middle" font-family="{MONO}" font-size="11" fill="{c["muted"]}">{k}</text>'
                )
            else:
                out.append(f'<rect x="{x:.1f}" y="{gy + gh - 2}" width="{bw*0.64:.1f}" height="2" rx="1" fill="{c["line"]}"/>')
        out.append(f'<text x="{gx}" y="{gy + gh + 18}" font-family="{MONO}" font-size="11" fill="{c["muted"]}">{start.strftime("%d %b")}</text>')
        out.append(f'<text x="{gx + gw}" y="{gy + gh + 18}" text-anchor="end" font-family="{MONO}" font-size="11" fill="{c["muted"]}">this week</text>')

    # Areas worked on, from the conventional-commit scope of each merged title.
    scopes: dict[str, int] = defaultdict(int)
    for p in merged:
        m = SCOPE_RE.match(p["title"])
        if m:
            scopes[m.group(1)] += 1
    x = gx
    for name, k in sorted(scopes.items(), key=lambda t: (-t[1], t[0]))[:7]:
        label = f"{name} ×{k}" if k > 1 else name
        w = 16 + 7.4 * len(label)
        if x + w > gx + gw:
            break
        out.append(
            f'<rect x="{x:.0f}" y="{H - 48}" width="{w:.0f}" height="24" rx="12" fill="{c["panel"]}" stroke="{c["line"]}"/>'
            f'<text x="{x + w/2:.0f}" y="{H - 32}" text-anchor="middle" font-family="{MONO}" font-size="11" fill="{c["text"]}">{esc(label)}</text>'
        )
        x += w + 6
    out.append("</svg>")
    return "\n".join(out)


# ── Recently merged ───────────────────────────────────────────────────


def ago(iso: str, now: datetime) -> str:
    d = (now - datetime.fromisoformat(iso.replace("Z", "+00:00"))).days
    if d <= 0:
        return "today"
    if d == 1:
        return "yesterday"
    if d < 30:
        return f"{d} days ago"
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).strftime("%d %b %Y")


def latest_svg(prs: list[dict], s: dict, c: dict, now: datetime) -> str:
    merged = sorted([p for p in prs if p["state"] == "merged"], key=lambda p: p["merged_at"], reverse=True)[:3]
    W, row = 1000, 46
    H = 62 + row * max(1, len(merged)) + 12
    out = svg_open(W, H, "Recently merged pull requests", c)
    out.append(f'<text x="28" y="36" font-family="{MONO}" font-size="12" fill="{c["muted"]}" letter-spacing="1.5">RECENTLY MERGED</text>')
    out.append(live_dot(W - 28, 36, f'live · {s["updated_date"]}', c))
    for i, p in enumerate(merged):
        y = 58 + i * row
        title = p["title"] if len(p["title"]) <= 78 else p["title"][:75] + "…"
        out.append(
            "<g>"
            f'<rect x="28" y="{y}" width="{W-56}" height="{row-8}" rx="8" fill="{c["panel"]}" stroke="{c["line"]}"/>'
            # merged icon: two nodes joined
            f'<circle cx="50" cy="{y+12}" r="4" fill="none" stroke="{c["violet"]}" stroke-width="2"/>'
            f'<circle cx="50" cy="{y+27}" r="4" fill="none" stroke="{c["violet"]}" stroke-width="2"/>'
            f'<path d="M50 {y+16} V{y+23} M54 {y+12} Q64 {y+12} 64 {y+22}" stroke="{c["violet"]}" stroke-width="2" fill="none"/>'
            f'<text x="80" y="{y+24}" font-family="{MONO}" font-size="12" fill="{c["sky"]}">{esc(p["repo"])} #{p["number"]}</text>'
            f'<text x="{80 + 7.3 * (len(p["repo"]) + len(str(p["number"])) + 3):.0f}" y="{y+24}" font-family="{SANS}" font-size="14" fill="{c["text"]}">{esc(title)}</text>'
            f'<text x="{W-44}" y="{y+24}" text-anchor="end" font-family="{MONO}" font-size="11" fill="{c["muted"]}">{ago(p["merged_at"], now)}</text>'
            "</g>"
        )
    out.append("</svg>")
    return "\n".join(out)


# ── Heatmap ───────────────────────────────────────────────────────────


def heatmap_svg(weeks: list[list[int]], c: dict) -> str:
    cell, gap = 11, 3
    weeks = weeks[-53:]
    W, H = len(weeks) * (cell + gap), 7 * (cell + gap)
    peak = max([v for w in weeks for v in w] or [1]) or 1
    shades = c["heat"]
    out = [f'<svg width="100%" viewBox="0 0 {W} {H}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Contribution heatmap">']
    for wi, week in enumerate(weeks):
        for di, v in enumerate(week):
            fill = shades[0] if v == 0 else shades[min(4, 1 + int(3 * v / peak))]
            out.append(f'<rect x="{wi*(cell+gap)}" y="{di*(cell+gap)}" width="{cell}" height="{cell}" rx="2" fill="{fill}"/>')
    out.append("</svg>")
    return "\n".join(out)


# ── README blocks ─────────────────────────────────────────────────────


def md(s: str) -> str:
    return s.replace("|", "\\|").replace("<", "&lt;").replace(">", "&gt;")


def day(iso: str) -> str:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).strftime("%d %b %Y")


def kubescape_block(prs: list[dict]) -> str:
    ks = [p for p in prs if p["repo"].split("/")[0].lower() == "kubescape"]
    merged = sorted([p for p in ks if p["state"] == "merged"], key=lambda p: p["merged_at"], reverse=True)
    active = sorted([p for p in ks if p["state"] in ("open", "draft")], key=lambda p: p["created_at"], reverse=True)
    lines = ["<details>", f"<summary><b>All {len(merged)} merged Kubescape PRs</b></summary>", ""]
    lines += ["| PR | What it fixes | Merged |", "| :-- | :-- | :-: |"]
    for p in merged:
        lines.append(f"| [#{p['number']}]({p['url']}) | {md(p['title'])} | {day(p['merged_at'])} |")
    lines += ["", "</details>"]
    if active:
        lines += ["", "<details>", f"<summary><b>In review ({len(active)})</b></summary>", ""]
        for p in active:
            where = "" if p["repo"] == "kubescape/kubescape" else f" · `{p['repo']}`"
            lines.append(f"- [#{p['number']}]({p['url']}) {md(p['title'])}{where}")
        lines += ["", "</details>"]
    return "\n".join(lines)


def other_block(prs: list[dict]) -> str:
    per: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for p in prs:
        if p["repo"] == "kubescape/kubescape":
            continue
        if p["state"] == "merged":
            per[p["repo"]][0] += 1
        elif p["state"] in ("open", "draft"):
            per[p["repo"]][1] += 1
    rows = sorted(((r, m, o) for r, (m, o) in per.items() if m or o), key=lambda t: (-t[1], -t[2], t[0].lower()))
    lines = ["| | Project | Merged | In review |", "| :-: | :-- | :-: | :-: |"]
    for repo, m, o in rows:
        owner = repo.split("/")[0]
        link = f"https://github.com/{repo}/pulls?q=is%3Apr+author%3A{USER}"
        lines.append(
            f'| <img src="https://github.com/{owner}.png?size=40" width="20" alt="" /> '
            f"| [**{repo}**]({link}) | {m or '·'} | {o or '·'} |"
        )
    return "\n".join(lines)


def plural(n: int) -> str:
    return "day" if n == 1 else "days"


def activity_block(stats: dict) -> str:
    st = stats.get("streak")
    if not st:
        return ""
    return (
        f"<sub><b>{stats['contributions']}</b> contributions in the last year · <b>{st['active_days']}</b> active days · "
        f"longest streak <b>{st['longest_streak']}</b> {plural(st['longest_streak'])} · current streak <b>{st['current_streak']}</b> {plural(st['current_streak'])}</sub>"
    )


def replace_block(text: str, name: str, block: str) -> str:
    pattern = re.compile(rf"(<!-- {name}:START -->)(.*?)(<!-- {name}:END -->)", re.S)
    if not pattern.search(text):
        print(f"README.md has no {name} markers; skipped", file=sys.stderr)
        return text
    return pattern.sub(lambda m: f"{m.group(1)}\n{block}\n{m.group(3)}", text)


def main() -> None:
    prs = [classify(i) for i in search_prs()]
    prs = [p for p in prs if p["repo"].split("/")[0].lower() not in EXCLUDE_OWNERS]

    per_repo: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for p in prs:
        if p["state"] == "merged":
            per_repo[p["repo"]][0] += 1
        elif p["state"] in ("open", "draft"):
            per_repo[p["repo"]][1] += 1
    rows = sorted(((r, m, o) for r, (m, o) in per_repo.items() if m or o), key=lambda t: (-t[1], -t[2], t[0].lower()))

    now = datetime.now(timezone.utc)
    cal = contribution_calendar()
    stats = {
        "user": USER,
        "updated_at": now.isoformat(timespec="seconds"),
        "updated_human": now.strftime("%d %b %Y, %H:%M UTC"),
        "updated_date": now.strftime("%d %b %Y"),
        "merged": sum(1 for p in prs if p["state"] == "merged"),
        "open": sum(1 for p in prs if p["state"] in ("open", "draft")),
        "closed_unmerged": sum(1 for p in prs if p["state"] == "closed"),
        "projects": len({p["repo"].split("/")[0].lower() for p in prs if p["state"] in ("merged", "open", "draft")}),
        "contributions": cal["total"] if cal else None,
        "streak": {k: cal[k] for k in ("current_streak", "longest_streak", "active_days")} if cal else None,
        "per_repo": [{"repo": r, "merged": m, "open": o} for r, m, o in rows],
        "prs": prs,
    }

    (ROOT / "assets").mkdir(exist_ok=True)
    (ROOT / "data").mkdir(exist_ok=True)
    for theme, c in PALETTE.items():
        (ROOT / f"assets/header-{theme}.svg").write_text(header_svg(c))
        (ROOT / f"assets/stats-{theme}.svg").write_text(stats_svg(stats, c))
        (ROOT / f"assets/kubescape-{theme}.svg").write_text(kubescape_svg(prs, stats, c))
        (ROOT / f"assets/latest-{theme}.svg").write_text(latest_svg(prs, stats, c, now))
        if cal:
            (ROOT / f"assets/activity-{theme}.svg").write_text(heatmap_svg(cal["weeks"], c))
    (ROOT / "data/stats.json").write_text(json.dumps({k: v for k, v in stats.items() if k != "updated_date"}, indent=2) + "\n")

    readme = ROOT / "README.md"
    text = readme.read_text()
    text = replace_block(text, "KUBESCAPE", kubescape_block(prs))
    text = replace_block(text, "OTHER", other_block(prs))
    text = replace_block(text, "ACTIVITY", activity_block(stats))
    text = replace_block(text, "UPDATED", f"<sub>Every number, card and PR list on this page is generated from the GitHub API by a scheduled workflow · last sync {stats['updated_human']}</sub>")
    readme.write_text(text)
    print(f"merged={stats['merged']} open={stats['open']} projects={stats['projects']} contributions={stats['contributions']}")


if __name__ == "__main__":
    main()
