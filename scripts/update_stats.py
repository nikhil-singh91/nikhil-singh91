#!/usr/bin/env python3
"""Regenerates the live parts of the profile README from the GitHub API.

Writes:
  README.md                      the blocks between <!-- NAME:START --> / <!-- NAME:END --> markers
                                 (STATS, KUBESCAPE, OTHER, UPDATED): plain markdown, so it
                                 follows GitHub's light / dark theme
  assets/activity-{light,dark}.svg  contribution heatmap
  data/stats.json                the same data, machine-readable (the portfolio reads it)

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


# ── Heatmap ───────────────────────────────────────────────────────────

THEMES = {
    "light": ["#EBEDF0", "#C7D2FE", "#A5B4FC", "#818CF8", "#4F46E5"],
    "dark": ["#161B22", "#1E3A8A", "#3B5BDB", "#818CF8", "#C4B5FD"],
}


def heatmap_svg(weeks: list[list[int]], theme: str) -> str:
    cell, gap = 11, 3
    weeks = weeks[-53:]
    W, H = len(weeks) * (cell + gap), 7 * (cell + gap)
    peak = max([c for w in weeks for c in w] or [1]) or 1
    shades = THEMES[theme]
    out = [f'<svg width="100%" viewBox="0 0 {W} {H}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Contribution heatmap">']
    for wi, week in enumerate(weeks):
        for di, c in enumerate(week):
            fill = shades[0] if c == 0 else shades[min(4, 1 + int(3 * c / peak))]
            out.append(f'<rect x="{wi*(cell+gap)}" y="{di*(cell+gap)}" width="{cell}" height="{cell}" rx="2" fill="{fill}"/>')
    out.append("</svg>")
    return "\n".join(out)


# ── README blocks ─────────────────────────────────────────────────────


def md(s: str) -> str:
    return s.replace("|", "\\|").replace("<", "&lt;").replace(">", "&gt;")


def day(iso: str) -> str:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).strftime("%b %Y")


def stats_block(s: dict) -> str:
    cells = [
        (s["merged"], "PRs merged"),
        (s["open"], "PRs in review"),
        (s["projects"], "projects"),
    ]
    if s["contributions"] is not None:
        cells.append((s["contributions"], "contributions this year"))
    head = " | ".join(f"**{v}**" for v, _ in cells)
    sub = " | ".join(label for _, label in cells)
    return f"| {head} |\n|{':-:|' * len(cells)}\n| {sub} |"


def kubescape_block(prs: list[dict]) -> str:
    ks = [p for p in prs if p["repo"].split("/")[0].lower() == "kubescape"]
    merged = sorted([p for p in ks if p["state"] == "merged"], key=lambda p: p["merged_at"], reverse=True)
    active = sorted([p for p in ks if p["state"] in ("open", "draft")], key=lambda p: p["created_at"], reverse=True)
    lines = [f"**{len(merged)} merged** · **{len(active)} in review**", ""]
    for p in merged:
        lines.append(f"- ✅ [{md(p['title'])}]({p['url']}) <sub>#{p['number']} · {day(p['merged_at'])}</sub>")
    if active:
        lines += ["", "<details>", f"<summary>In review ({len(active)})</summary>", ""]
        for p in active:
            repo = "" if p["repo"] == "kubescape/kubescape" else f" <sub>{p['repo']}</sub>"
            lines.append(f"- 🟢 [{md(p['title'])}]({p['url']}) <sub>#{p['number']}</sub>{repo}")
        lines += ["", "</details>"]
    return "\n".join(lines)


def other_block(prs: list[dict]) -> str:
    per: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for p in prs:
        if p["repo"].split("/")[0].lower() == "kubescape":
            continue
        if p["state"] == "merged":
            per[p["repo"]][0] += 1
        elif p["state"] in ("open", "draft"):
            per[p["repo"]][1] += 1
    rows = sorted(((r, m, o) for r, (m, o) in per.items() if m or o), key=lambda t: (-t[1], -t[2], t[0].lower()))
    out = []
    for repo, m, o in rows:
        parts = ([f"{m} merged"] if m else []) + ([f"{o} in review"] if o else [])
        link = f"https://github.com/{repo}/pulls?q=is%3Apr+author%3A{USER}"
        out.append(f"- [**{repo}**]({link}) · {' · '.join(parts)}")
    return "\n".join(out)


def replace_block(text: str, name: str, block: str) -> str:
    pattern = re.compile(rf"(<!-- {name}:START -->)(.*?)(<!-- {name}:END -->)", re.S)
    if not pattern.search(text):
        raise SystemExit(f"README.md has no {name} markers")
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
    if cal:
        for theme in THEMES:
            (ROOT / f"assets/activity-{theme}.svg").write_text(heatmap_svg(cal["weeks"], theme))
    (ROOT / "data/stats.json").write_text(json.dumps(stats, indent=2) + "\n")

    readme = ROOT / "README.md"
    text = readme.read_text()
    text = replace_block(text, "STATS", stats_block(stats))
    text = replace_block(text, "KUBESCAPE", kubescape_block(prs))
    text = replace_block(text, "OTHER", other_block(prs))
    text = replace_block(text, "UPDATED", f"<sub>Numbers and PR lists update automatically from the GitHub API · last sync {stats['updated_human']}</sub>")
    readme.write_text(text)
    print(f"merged={stats['merged']} open={stats['open']} projects={stats['projects']} contributions={stats['contributions']}")


if __name__ == "__main__":
    main()
