#!/usr/bin/env python3
"""Regenerates the live parts of the profile README from the GitHub API.

Writes:
  assets/live-stats.svg     headline numbers (merged / open PRs, projects, contributions)
  assets/live-projects.svg  merged and open PRs per upstream project
  assets/live-activity.svg  contribution calendar and streaks
  data/stats.json           the same data, machine-readable (the portfolio reads it)
  README.md                 the block between <!-- LIVE-OSS:START --> and <!-- LIVE-OSS:END -->

Standard library only. Needs GITHUB_TOKEN (the Actions token is enough: public data only).
"""
from __future__ import annotations

import html
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone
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


# ── SVG ───────────────────────────────────────────────────────────────

BG, PANEL, LINE = "#080C16", "#0D1322", "#1E293B"
TEXT, MUTED, WHITE = "#94A3B8", "#64748B", "#F1F5F9"
SKY, INDIGO, VIOLET, GREEN = "#38BDF8", "#818CF8", "#A78BFA", "#34D399"
FONT = "ui-monospace,SFMono-Regular,Menlo,Consolas,monospace"
SANS = "-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif"


def esc(s: str) -> str:
    return html.escape(s, quote=True)


def grow(width: float, delay: float) -> str:
    """SMIL grow-in. Renderers without SMIL simply show the final width."""
    return (
        f'<animate attributeName="width" from="0" to="{width:.1f}" begin="{delay:.2f}s" dur="1.1s" '
        'fill="freeze" calcMode="spline" keySplines="0.2 0.7 0.2 1" keyTimes="0;1"/>'
    )


def live_badge(x: int, y: int, stamp: str) -> str:
    return f"""
  <g transform="translate({x},{y})">
    <circle cx="6" cy="-4" r="9" fill="{GREEN}" opacity="0.25"><animate attributeName="r" values="4;10;4" dur="2s" repeatCount="indefinite"/><animate attributeName="opacity" values="0.5;0;0.5" dur="2s" repeatCount="indefinite"/></circle>
    <circle cx="6" cy="-4" r="4" fill="{GREEN}"/>
    <text x="18" y="0" font-family="{FONT}" font-size="11" fill="{GREEN}" letter-spacing="1.5">LIVE</text>
    <text x="56" y="0" font-family="{FONT}" font-size="11" fill="{MUTED}">synced {esc(stamp)}</text>
  </g>"""


def stats_svg(s: dict) -> str:
    W, H = 1000, 230
    tiles = [
        ("PRs MERGED", s["merged"], VIOLET, "into upstream projects"),
        ("PRs OPEN", s["open"], GREEN, "in review right now"),
        ("PROJECTS", s["projects"], SKY, "orgs contributed to"),
        ("CONTRIBUTIONS", s["contributions"] if s["contributions"] is not None else "—", INDIGO, "in the last year"),
    ]
    tw, gap, x0, y0 = 226, 16, 24, 70
    out = [
        f'<svg width="100%" viewBox="0 0 {W} {H}" fill="none" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Live open-source stats: {s["merged"]} PRs merged, {s["open"]} open, {s["projects"]} projects">',
        f'<defs><linearGradient id="rate" x1="0" x2="1"><stop offset="0" stop-color="{VIOLET}"/><stop offset="1" stop-color="{SKY}"/></linearGradient></defs>',
        f'<rect x="0.5" y="0.5" width="{W-1}" height="{H-1}" rx="14" fill="{BG}" stroke="{LINE}"/>',
        f'<text x="24" y="38" font-family="{FONT}" font-size="13" fill="{SKY}" letter-spacing="2">$ gh pr list --author @{esc(USER)} --upstream</text>',
        live_badge(W - 330, 38, s["updated_human"]),
    ]
    for i, (label, value, color, sub) in enumerate(tiles):
        x = x0 + i * (tw + gap)
        out.append(
            "<g>"
            f'<rect x="{x}" y="{y0}" width="{tw}" height="104" rx="10" fill="{PANEL}" stroke="{LINE}"/>'
            f'<rect x="{x}" y="{y0}" width="3" height="104" rx="1.5" fill="{color}"/>'
            f'<text x="{x+20}" y="{y0+28}" font-family="{FONT}" font-size="11" fill="{MUTED}" letter-spacing="1.5">{label}</text>'
            f'<text x="{x+20}" y="{y0+72}" font-family="{SANS}" font-size="40" font-weight="700" fill="{WHITE}">{value}</text>'
            f'<text x="{x+20}" y="{y0+92}" font-family="{FONT}" font-size="11" fill="{color}">{sub}</text>'
            "</g>"
        )
    # Merged share of decided upstream PRs
    decided = s["merged"] + s["open"]
    share = s["merged"] / decided if decided else 0
    bw = 760  # track: x=190 → 784, label sits right of it
    out.append(
        f'<text x="24" y="204" font-family="{FONT}" font-size="11" fill="{MUTED}">merged vs. in review</text>'
        f'<rect x="190" y="195" width="{bw-166}" height="8" rx="4" fill="{PANEL}" stroke="{LINE}"/>'
        f'<rect x="190" y="195" width="{(bw-166)*share:.1f}" height="8" rx="4" fill="url(#rate)">{grow((bw-166)*share, 0)}</rect>'
        f'<text x="{W-24}" y="204" text-anchor="end" font-family="{FONT}" font-size="11" fill="{TEXT}">{s["merged"]} merged · {s["open"]} open</text>'
    )
    out.append("</svg>")
    return "\n".join(out)


def projects_svg(rows: list[tuple[str, int, int]], stamp: str) -> str:
    W, row_h, top = 1000, 34, 74
    H = top + row_h * len(rows) + 30
    peak = max([m + o for _, m, o in rows] or [1])
    label_w, track = 260, 600
    out = [
        f'<svg width="100%" viewBox="0 0 {W} {H}" fill="none" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Pull requests per upstream project">',
        f'<rect x="0.5" y="0.5" width="{W-1}" height="{H-1}" rx="14" fill="{BG}" stroke="{LINE}"/>',
        f'<text x="24" y="38" font-family="{FONT}" font-size="13" fill="{SKY}" letter-spacing="2">UPSTREAM PROJECTS</text>',
        f'<g transform="translate(250,34)"><rect width="10" height="10" rx="2" fill="{VIOLET}" y="-4"/><text x="16" y="5" font-family="{FONT}" font-size="11" fill="{TEXT}">merged</text>'
        f'<rect x="84" width="10" height="10" rx="2" fill="{GREEN}" y="-4"/><text x="100" y="5" font-family="{FONT}" font-size="11" fill="{TEXT}">open</text></g>',
        live_badge(W - 330, 38, stamp),
    ]
    for i, (repo, merged, open_) in enumerate(rows):
        y = top + i * row_h
        mw = track * merged / peak
        ow = track * open_ / peak
        out.append(
            f'<text x="24" y="{y+15}" font-family="{FONT}" font-size="12" fill="{WHITE}">{esc(repo)}</text>'
            f'<rect x="{label_w+24}" y="{y+4}" width="{track}" height="14" rx="4" fill="{PANEL}"/>'
            + (f'<rect x="{label_w+24}" y="{y+4}" width="{mw:.1f}" height="14" rx="4" fill="{VIOLET}">{grow(mw, i*0.08)}</rect>' if merged else "")
            + (f'<rect x="{label_w+24+mw:.1f}" y="{y+4}" width="{ow:.1f}" height="14" rx="4" fill="{GREEN}" opacity="0.85">{grow(ow, i*0.08 + 0.6)}</rect>' if open_ else "")
            + f'<text x="{W-24}" y="{y+15}" text-anchor="end" font-family="{FONT}" font-size="12" fill="{TEXT}">'
            f'<tspan fill="{VIOLET}">{merged}</tspan> · <tspan fill="{GREEN}">{open_}</tspan></text>'
        )
    out.append("</svg>")
    return "\n".join(out)


def activity_svg(cal: dict, stamp: str) -> str:
    W, H = 1000, 250
    cell, gap = 13, 3
    weeks = cal["weeks"][-53:]
    grid_w = len(weeks) * (cell + gap)
    gx, gy = (W - grid_w) / 2 + 1, 112
    peak = max([c for w in weeks for c in w] or [1]) or 1
    shades = ["#111827", "#1E3A5F", "#3B5BDB", "#818CF8", "#C4B5FD"]

    def shade(c: int) -> str:
        return shades[0] if c == 0 else shades[min(4, 1 + int(3 * c / peak))]

    tiles = [
        ("CURRENT STREAK", f'{cal["current_streak"]} days', GREEN),
        ("LONGEST STREAK", f'{cal["longest_streak"]} days', VIOLET),
        ("ACTIVE DAYS", str(cal["active_days"]), SKY),
        ("LAST 12 MONTHS", f'{cal["total"]} contributions', INDIGO),
    ]
    out = [
        f'<svg width="100%" viewBox="0 0 {W} {H}" fill="none" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Contribution activity: {cal["total"]} contributions in the last year">',
        f'<rect x="0.5" y="0.5" width="{W-1}" height="{H-1}" rx="14" fill="{BG}" stroke="{LINE}"/>',
        f'<text x="24" y="38" font-family="{FONT}" font-size="13" fill="{SKY}" letter-spacing="2">CONTRIBUTION ACTIVITY</text>',
        live_badge(W - 330, 38, stamp),
    ]
    for i, (label, value, color) in enumerate(tiles):
        x = 24 + i * 238
        out.append(
            f'<text x="{x}" y="70" font-family="{FONT}" font-size="10" fill="{MUTED}" letter-spacing="1.5">{label}</text>'
            f'<text x="{x}" y="94" font-family="{SANS}" font-size="20" font-weight="700" fill="{color}">{esc(value)}</text>'
        )
    for wi, week in enumerate(weeks):
        for di, c in enumerate(week):
            x = gx + wi * (cell + gap)
            y = gy + di * (cell + gap)
            out.append(f'<rect x="{x:.1f}" y="{y}" width="{cell}" height="{cell}" rx="3" fill="{shade(c)}"/>')
    lx = W - 24 - 5 * 16 - 70
    out.append(f'<text x="{lx}" y="{H-8}" font-family="{FONT}" font-size="10" fill="{MUTED}">less</text>')
    for k, col in enumerate(shades):
        out.append(f'<rect x="{lx + 32 + k*16}" y="{H-18}" width="11" height="11" rx="2" fill="{col}"/>')
    out.append(f'<text x="{lx + 32 + 5*16 + 4}" y="{H-8}" font-family="{FONT}" font-size="10" fill="{MUTED}">more</text>')
    out.append("</svg>")
    return "\n".join(out)


# ── README block ──────────────────────────────────────────────────────

STATE_BADGE = {
    "merged": "![merged](https://img.shields.io/badge/merged-8957E5?style=flat-square&logo=github&logoColor=white)",
    "open": "![open](https://img.shields.io/badge/open-238636?style=flat-square&logo=github&logoColor=white)",
    "draft": "![draft](https://img.shields.io/badge/draft-6E7681?style=flat-square&logo=github&logoColor=white)",
}


def md_escape(s: str) -> str:
    return s.replace("|", "\\|").replace("<", "&lt;").replace(">", "&gt;")


def readme_block(prs: list[dict], s: dict) -> str:
    merged = sorted([p for p in prs if p["state"] == "merged"], key=lambda p: p["merged_at"], reverse=True)
    active = sorted([p for p in prs if p["state"] in ("open", "draft")], key=lambda p: p["created_at"], reverse=True)

    def rows(items: list[dict], date_key: str) -> str:
        lines = ["| Project | Pull request | Status | Date |", "| :-- | :-- | :-: | :-: |"]
        for p in items:
            d = datetime.fromisoformat(p[date_key].replace("Z", "+00:00")).strftime("%d %b %Y")
            lines.append(
                f"| [`{p['repo']}`](https://github.com/{p['repo']}) "
                f"| [#{p['number']}]({p['url']}) {md_escape(p['title'])} "
                f"| {STATE_BADGE[p['state']]} | {d} |"
            )
        return "\n".join(lines)

    parts = [
        f"<sub>🔄 Auto-generated from the GitHub API by a scheduled workflow · last sync **{s['updated_human']}**</sub>",
        "",
        f"### ✅ Merged ({len(merged)})",
        "",
        rows(merged, "merged_at"),
        "",
        "<details>",
        f"<summary><b>🟢 In review ({len(active)})</b> — click to expand</summary>",
        "",
        rows(active, "created_at") if active else "_Nothing open right now._",
        "",
        "</details>",
    ]
    return "\n".join(parts)


def replace_block(text: str, block: str) -> str:
    pattern = re.compile(r"(<!-- LIVE-OSS:START -->)(.*?)(<!-- LIVE-OSS:END -->)", re.S)
    if not pattern.search(text):
        raise SystemExit("README.md has no LIVE-OSS markers")
    return pattern.sub(lambda m: f"{m.group(1)}\n{block}\n{m.group(3)}", text)


def main() -> None:
    all_prs = [classify(i) for i in search_prs()]
    prs = [p for p in all_prs if p["repo"].split("/")[0].lower() not in EXCLUDE_OWNERS]

    per_repo: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for p in prs:
        if p["state"] == "merged":
            per_repo[p["repo"]][0] += 1
        elif p["state"] in ("open", "draft"):
            per_repo[p["repo"]][1] += 1
    rows = sorted(
        ((r, m, o) for r, (m, o) in per_repo.items() if m or o),
        key=lambda t: (-t[1], -t[2], t[0].lower()),
    )

    now = datetime.now(timezone.utc)
    cal = contribution_calendar()
    stats = {
        "user": USER,
        "updated_at": now.isoformat(timespec="seconds"),
        "updated_human": now.strftime("%d %b %Y, %H:%M UTC"),
        "merged": sum(1 for p in prs if p["state"] == "merged"),
        "open": sum(1 for p in prs if p["state"] in ("open", "draft")),
        "closed_unmerged": sum(1 for p in prs if p["state"] == "closed"),
        "projects": len({p["repo"].split("/")[0] for p in prs if p["state"] in ("merged", "open", "draft")}),
        "contributions": None,
        "streak": {k: cal[k] for k in ("current_streak", "longest_streak", "active_days")} if cal else None,
        "per_repo": [{"repo": r, "merged": m, "open": o} for r, m, o in rows],
        "prs": prs,
    }

    if cal:
        stats["contributions"] = cal["total"]
    (ROOT / "assets").mkdir(exist_ok=True)
    if cal:
        (ROOT / "assets/live-activity.svg").write_text(activity_svg(cal, stats["updated_human"]))
    (ROOT / "data").mkdir(exist_ok=True)
    (ROOT / "assets/live-stats.svg").write_text(stats_svg(stats))
    (ROOT / "assets/live-projects.svg").write_text(projects_svg(rows, stats["updated_human"]))
    (ROOT / "data/stats.json").write_text(json.dumps(stats, indent=2) + "\n")
    readme = ROOT / "README.md"
    readme.write_text(replace_block(readme.read_text(), readme_block(prs, stats)))
    print(f"merged={stats['merged']} open={stats['open']} projects={stats['projects']} contributions={stats['contributions']}")


if __name__ == "__main__":
    main()
