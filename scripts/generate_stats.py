#!/usr/bin/env python3
"""
generate_stats.py
-----------------
Generates self-hosted, pure-SVG GitHub telemetry cards for Pranav Pushya's profile README.
Zero third-party Vercel/Heroku uptime dependencies.

Outputs (written to assets/):
- github-stats.svg    (468x195)
- github-streak.svg   (468x195)
- top-langs.svg       (946x155)
- activity-graph.svg  (946x235)
- ekg-telemetry.svg   (960x120) - updates live public repo count
"""

import html
import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime

USERNAME = os.environ.get("GITHUB_USER", "pranav-pushya")
TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()

LANG_COLORS = {
    "Python": "#3572A5",
    "JavaScript": "#f1e05a",
    "TypeScript": "#3178c6",
    "HTML": "#e34f26",
    "CSS": "#663399",
    "Java": "#b07219",
    "C++": "#f34b7d",
    "C": "#555555",
    "Shell": "#89e051",
    "Jupyter Notebook": "#DA5B0B",
    "Go": "#00ADD8",
    "Rust": "#dea584",
    "Other": "#8b949e",
}


def http_get(url, headers=None):
    req_headers = {"User-Agent": "pranav-profile-stats-generator"}
    if TOKEN:
        req_headers["Authorization"] = f"Bearer {TOKEN}"
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read().decode("utf-8")


def graphql_query(query, variables):
    payload = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=payload,
        headers={
            "Authorization": f"Bearer {TOKEN}",
            "Content-Type": "application/json",
            "User-Agent": "pranav-profile-stats-generator",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_contributions_from_html():
    """Fallback parser using GitHub's public contribution calendar HTML."""
    page = http_get(f"https://github.com/users/{USERNAME}/contributions")
    m = re.search(r"([\d,]+)\s+contributions?\s+in the last year", page)
    total = int(m.group(1).replace(",", "")) if m else 0
    tips = dict(re.findall(r'for="(contribution-day-component-[^"]+)"[^>]*>([^<]+)<', page))
    days_raw = re.findall(r'data-date="(\d{4}-\d{2}-\d{2})"[^>]*id="(contribution-day-component-[^"]+)"', page)

    days = []
    for dt, cid in days_raw:
        tip = tips.get(cid, "").strip()
        cm = re.match(r"^(\d+)\s+contribution", tip)
        cnt = int(cm.group(1)) if cm else 0
        days.append((dt, cnt))
    days.sort(key=lambda x: x[0])
    if total == 0 and days:
        total = sum(c for _, c in days)
    return total, days


def fetch_github_data():
    """Fetches profile metrics, languages, and daily contribution calendar."""
    if TOKEN:
        query = """
        query($login: String!) {
          user(login: $login) {
            followers { totalCount }
            repositories(first: 100, ownerAffiliations: OWNER, isFork: false) {
              totalCount
              nodes {
                stargazerCount
                languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
                  edges {
                    size
                    node { name color }
                  }
                }
              }
            }
            contributionsCollection {
              totalCommitContributions
              totalPullRequestContributions
              totalIssueContributions
              contributionCalendar {
                totalContributions
                weeks {
                  contributionDays {
                    date
                    contributionCount
                  }
                }
              }
            }
          }
        }
        """
        data = graphql_query(query, {"login": USERNAME})["data"]["user"]
        repos = data["repositories"]["nodes"]
        total_stars = sum(r["stargazerCount"] for r in repos)
        lang_bytes = {}
        for r in repos:
            for edge in r["languages"]["edges"]:
                name = edge["node"]["name"]
                lang_bytes[name] = lang_bytes.get(name, 0) + edge["size"]
                if edge["node"].get("color") and name not in LANG_COLORS:
                    LANG_COLORS[name] = edge["node"]["color"]

        cal = data["contributionsCollection"]["contributionCalendar"]
        days = []
        for week in cal["weeks"]:
            for d in week["contributionDays"]:
                days.append((d["date"], d["contributionCount"]))
        days.sort(key=lambda x: x[0])

        return {
            "public_repos": data["repositories"]["totalCount"],
            "followers": data["followers"]["totalCount"],
            "total_stars": total_stars,
            "total_contributions": cal["totalContributions"],
            "commits": data["contributionsCollection"]["totalCommitContributions"],
            "prs": data["contributionsCollection"]["totalPullRequestContributions"],
            "lang_bytes": lang_bytes,
            "days": days,
        }

    # Unauthenticated REST + public contributions HTML fallback
    user = json.loads(http_get(f"https://api.github.com/users/{USERNAME}"))
    repos = json.loads(http_get(f"https://api.github.com/users/{USERNAME}/repos?per_page=100&type=owner"))
    non_fork_repos = [r for r in repos if not r.get("fork")]
    total_stars = sum(r.get("stargazers_count", 0) for r in non_fork_repos)

    lang_bytes = {}
    for r in non_fork_repos:
        try:
            ldata = json.loads(http_get(r["languages_url"]))
            for k, v in ldata.items():
                lang_bytes[k] = lang_bytes.get(k, 0) + v
        except urllib.error.HTTPError:
            if r.get("language"):
                lang_bytes[r["language"]] = lang_bytes.get(r["language"], 0) + max(1, r.get("size", 1)) * 1024

    total_contrib, days = fetch_contributions_from_html()
    return {
        "public_repos": user.get("public_repos", len(non_fork_repos)),
        "followers": user.get("followers", 0),
        "total_stars": total_stars,
        "total_contributions": total_contrib,
        "commits": None,
        "prs": None,
        "lang_bytes": lang_bytes,
        "days": days,
    }


def compute_streaks(days):
    """Computes current streak, longest streak, active days, and date ranges."""
    if not days:
        return 0, "", 0, "", 0

    active_days = sum(1 for _, c in days if c > 0)

    # Longest streak
    longest = 0
    longest_start = ""
    longest_end = ""
    run = 0
    run_start = ""
    for dt, cnt in days:
        if cnt > 0:
            if run == 0:
                run_start = dt
            run += 1
            if run > longest:
                longest = run
                longest_start = run_start
                longest_end = dt
        else:
            run = 0

    # Current streak (include today if >0; otherwise allow yesterday as active tail)
    idx = len(days) - 1
    if days[idx][1] == 0 and idx > 0 and days[idx - 1][1] > 0:
        idx -= 1

    curr = 0
    curr_end = days[idx][0] if days[idx][1] > 0 else ""
    curr_start = curr_end
    while idx >= 0 and days[idx][1] > 0:
        curr_start = days[idx][0]
        curr += 1
        idx -= 1

    def fmt_date(iso_str):
        if not iso_str:
            return ""
        return datetime.strptime(iso_str, "%Y-%m-%d").strftime("%b %d").replace(" 0", " ")

    curr_range = f"{fmt_date(curr_start)} – {fmt_date(curr_end)}" if curr > 1 else fmt_date(curr_end) or "Today"
    longest_range = f"{fmt_date(longest_start)} – {fmt_date(longest_end)}" if longest > 1 else fmt_date(longest_end)
    return curr, curr_range, longest, longest_range, active_days


def compute_rank(total_contrib, total_stars, public_repos):
    score = total_contrib + total_stars * 25 + public_repos * 10
    if score >= 1200:
        return "S"
    if score >= 800:
        return "A+"
    if score >= 450:
        return "A"
    return "B+"


def render_github_stats(data, active_days):
    total = data["total_contributions"]
    repos = data["public_repos"]
    stars = data["total_stars"]
    followers = data["followers"]
    rank = compute_rank(total, stars, repos)

    if data.get("commits") is not None:
        row3_lbl, row3_val = "Commits (1Y)", f"{data['commits']:,}"
    else:
        row3_lbl, row3_val = "Active Coding Days (1Y)", f"{active_days} days"

    return f'''<svg viewBox="0 0 468 195" width="468" height="195" xmlns="http://www.w3.org/2000/svg"
     role="img" aria-label="Pranav Pushya GitHub Stats">
  <title>Pranav Pushya — GitHub Telemetry</title>
  <defs>
    <style>
      @import url('https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;600;700;800&amp;display=swap');
      text {{ font-family: 'JetBrains Mono', -apple-system, BlinkMacSystemFont, monospace; }}
    </style>
    <linearGradient id="rankGrad" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#55e5ed"/><stop offset="100%" stop-color="#a692ff"/>
    </linearGradient>
  </defs>

  <rect x="0.5" y="0.5" width="467" height="194" rx="12" fill="#0b1326" stroke="#26344c" stroke-width="1.2"/>
  <text x="22" y="31" font-size="14" font-weight="800" fill="#55e5ed" letter-spacing="0.4">PRANAV PUSHYA // STATS</text>
  <circle cx="436" cy="26" r="4" fill="#22c55e">
    <animate attributeName="opacity" values="1;0.25;1" dur="2.4s" repeatCount="indefinite"/>
  </circle>
  <line x1="22" y1="44" x2="446" y2="44" stroke="#1b2942" stroke-width="1"/>

  <!-- Left Metrics -->
  <g font-size="12.5">
    <circle cx="28" cy="70" r="3.5" fill="#55e5ed"/>
    <text x="42" y="74" fill="#aab8ce">Total Contributions (1Y):</text>
    <text x="305" y="74" text-anchor="end" fill="#f0f5ff" font-weight="700">{total:,}</text>

    <circle cx="28" cy="100" r="3.5" fill="#a692ff"/>
    <text x="42" y="104" fill="#aab8ce">{html.escape(row3_lbl)}:</text>
    <text x="305" y="104" text-anchor="end" fill="#f0f5ff" font-weight="700">{html.escape(row3_val)}</text>

    <circle cx="28" cy="130" r="3.5" fill="#22c55e"/>
    <text x="42" y="134" fill="#aab8ce">Public Repositories:</text>
    <text x="305" y="134" text-anchor="end" fill="#f0f5ff" font-weight="700">{repos}</text>

    <circle cx="28" cy="160" r="3.5" fill="#eab308"/>
    <text x="42" y="164" fill="#aab8ce">Stars / Followers:</text>
    <text x="305" y="164" text-anchor="end" fill="#f0f5ff" font-weight="700">{stars} ★ · {followers}</text>
  </g>

  <!-- Right Rank Gauge -->
  <g transform="translate(388, 114)">
    <circle r="42" fill="#070d1b" stroke="#1d2c44" stroke-width="6"/>
    <circle r="42" fill="none" stroke="url(#rankGrad)" stroke-width="6" stroke-dasharray="210 60" stroke-linecap="round">
      <animateTransform attributeName="transform" type="rotate" from="0" to="360" dur="14s" repeatCount="indefinite"/>
    </circle>
    <text x="0" y="6" text-anchor="middle" font-size="24" font-weight="800" fill="#f0f5ff">{rank}</text>
    <text x="0" y="24" text-anchor="middle" font-size="8.5" fill="#55e5ed" letter-spacing="1">RANK</text>
  </g>
</svg>'''


def render_github_streak(data, curr_streak, curr_range, longest_streak, longest_range):
    total = data["total_contributions"]
    first_dt = data["days"][0][0] if data["days"] else "2025-12-01"
    start_lbl = datetime.strptime(first_dt, "%Y-%m-%d").strftime("%b %d, %Y").replace(" 0", " ")

    return f'''<svg viewBox="0 0 468 195" width="468" height="195" xmlns="http://www.w3.org/2000/svg"
     role="img" aria-label="Pranav Pushya GitHub Streak">
  <title>Pranav Pushya — Contribution Streak</title>
  <defs>
    <style>
      @import url('https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;600;700;800&amp;display=swap');
      text {{ font-family: 'JetBrains Mono', -apple-system, BlinkMacSystemFont, monospace; }}
    </style>
  </defs>

  <rect x="0.5" y="0.5" width="467" height="194" rx="12" fill="#0b1326" stroke="#26344c" stroke-width="1.2"/>

  <!-- Column Dividers -->
  <line x1="156" y1="28" x2="156" y2="167" stroke="#26344c" stroke-width="1.2"/>
  <line x1="312" y1="28" x2="312" y2="167" stroke="#26344c" stroke-width="1.2"/>

  <!-- Left: Total Contributions -->
  <text x="78" y="84" text-anchor="middle" font-size="28" font-weight="800" fill="#f0f5ff">{total:,}</text>
  <text x="78" y="114" text-anchor="middle" font-size="11.5" font-weight="600" fill="#aab8ce">Total Contributions</text>
  <text x="78" y="146" text-anchor="middle" font-size="9.5" fill="#64748b">{html.escape(start_lbl)} – Present</text>

  <!-- Center: Current Streak Ring -->
  <g transform="translate(234, 70)">
    <circle r="38" fill="none" stroke="#1b2b44" stroke-width="4.5"/>
    <circle r="38" fill="none" stroke="#55e5ed" stroke-width="4.5" stroke-dasharray="195 55" stroke-linecap="round">
      <animateTransform attributeName="transform" type="rotate" from="-90" to="270" dur="12s" repeatCount="indefinite"/>
    </circle>
    <circle cx="0" cy="-38" r="6" fill="#0b1326"/>
    <path d="M0 -45 C3 -41 4 -38 2 -35 C1 -34 -1 -34 -2 -35 C-4 -38 -3 -41 0 -45 Z" fill="#55e5ed"/>
    <text x="0" y="9" text-anchor="middle" font-size="28" font-weight="800" fill="#f0f5ff">{curr_streak}</text>
  </g>
  <text x="234" y="132" text-anchor="middle" font-size="12" font-weight="700" fill="#55e5ed">Current Streak</text>
  <text x="234" y="156" text-anchor="middle" font-size="10" fill="#64748b">{html.escape(curr_range)}</text>

  <!-- Right: Longest Streak -->
  <text x="390" y="84" text-anchor="middle" font-size="28" font-weight="800" fill="#f0f5ff">{longest_streak}</text>
  <text x="390" y="114" text-anchor="middle" font-size="11.5" font-weight="600" fill="#aab8ce">Longest Streak</text>
  <text x="390" y="146" text-anchor="middle" font-size="10" fill="#64748b">{html.escape(longest_range)}</text>
</svg>'''


def render_top_langs(data):
    lang_bytes = data["lang_bytes"]
    total_bytes = sum(lang_bytes.values()) or 1
    sorted_langs = sorted(lang_bytes.items(), key=lambda x: x[1], reverse=True)

    top_items = sorted_langs[:5]
    other_bytes = sum(v for _, v in sorted_langs[5:])
    if other_bytes > 0:
        top_items.append(("Other", other_bytes))

    bar_w = 902
    bar_x = 22
    bar_y = 58
    cur_x = float(bar_x)
    segments = []
    legends = []

    for idx, (name, bcount) in enumerate(top_items):
        pct = (bcount / total_bytes) * 100.0
        seg_w = (bcount / total_bytes) * bar_w
        color = LANG_COLORS.get(name, "#8b949e")
        segments.append(f'<rect x="{cur_x:.2f}" y="{bar_y}" width="{seg_w:.2f}" height="10" fill="{color}"/>')
        cur_x += seg_w

        col = idx % 3
        row = idx // 3
        lx = 24 + col * 305
        ly = 98 + row * 28
        legends.append(f'''
    <circle cx="{lx}" cy="{ly - 4}" r="5" fill="{color}"/>
    <text x="{lx + 14}" y="{ly}" font-size="12" fill="#f0f5ff" font-weight="600">{html.escape(name)} <tspan fill="#8d9eb8" font-weight="400">{pct:.1f}%</tspan></text>''')

    return f'''<svg viewBox="0 0 946 146" width="946" height="146" xmlns="http://www.w3.org/2000/svg"
     role="img" aria-label="Top Repository Languages">
  <title>Top Repository Languages</title>
  <defs>
    <style>
      @import url('https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;600;700;800&amp;display=swap');
      text {{ font-family: 'JetBrains Mono', -apple-system, BlinkMacSystemFont, monospace; }}
    </style>
    <clipPath id="langBarClip">
      <rect x="{bar_x}" y="{bar_y}" width="{bar_w}" height="10" rx="5"/>
    </clipPath>
    <linearGradient id="langShimmer" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="#fff" stop-opacity="0"/>
      <stop offset="50%" stop-color="#fff" stop-opacity="0.45"/>
      <stop offset="100%" stop-color="#fff" stop-opacity="0"/>
    </linearGradient>
  </defs>

  <rect x="0.5" y="0.5" width="945" height="145" rx="12" fill="#0b1326" stroke="#26344c" stroke-width="1.2"/>
  <text x="22" y="34" font-size="14" font-weight="800" fill="#55e5ed" letter-spacing="0.4">MOST USED LANGUAGES (BYTE-WEIGHTED)</text>
  <text x="924" y="34" text-anchor="end" font-size="11" fill="#8d9eb8">{data['public_repos']} PUBLIC REPOSITORIES</text>

  <g clip-path="url(#langBarClip)">
    {"".join(segments)}
    <rect x="0" y="{bar_y}" width="120" height="10" fill="url(#langShimmer)">
      <animate attributeName="x" values="-120;960" dur="3.6s" repeatCount="indefinite"/>
    </rect>
  </g>

  {"".join(legends)}
</svg>'''


def render_activity_graph(data):
    days = data["days"][-30:] if len(data["days"]) >= 30 else data["days"]
    if not days:
        days = [("2026-12-11", 0)]

    max_c = max((c for _, c in days), default=1) or 1
    peak_dt, peak_c = max(days, key=lambda x: x[1])
    peak_lbl = datetime.strptime(peak_dt, "%Y-%m-%d").strftime("%b %d").replace(" 0", " ")

    gx0, gx1 = 56.0, 916.0
    gy0, gy1 = 58.0, 188.0
    gw = gx1 - gx0
    gh = gy1 - gy0

    pts = []
    dots = []
    x_labels = []
    n = max(1, len(days) - 1)

    for i, (dt, cnt) in enumerate(days):
        x = gx0 + (i / n) * gw
        y = gy1 - (cnt / max_c) * gh
        pts.append((x, y))
        if cnt > 0:
            dots.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.5" fill="#f0f5ff" stroke="#55e5ed" stroke-width="1.5"/>')
        if i % 5 == 0 or i == len(days) - 1:
            dlbl = datetime.strptime(dt, "%Y-%m-%d").strftime("%b %d").replace(" 0", " ")
            x_labels.append(f'<text x="{x:.1f}" y="210" text-anchor="middle" font-size="9.5" fill="#64748b">{dlbl}</text>')

    line_pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    path_d = f"M {pts[0][0]:.1f} {pts[0][1]:.1f} " + " ".join(f"L {x:.1f} {y:.1f}" for x, y in pts[1:])
    area_d = f"M {gx0:.1f} {gy1:.1f} " + " ".join(f"L {x:.1f} {y:.1f}" for x, y in pts) + f" L {gx1:.1f} {gy1:.1f} Z"

    mid_val = round(max_c / 2)
    mid_y = gy1 - (mid_val / max_c) * gh

    return f'''<svg viewBox="0 0 946 230" width="946" height="230" xmlns="http://www.w3.org/2000/svg"
     role="img" aria-label="30-Day Contribution Activity Graph">
  <title>30-Day Contribution Activity Graph</title>
  <defs>
    <style>
      @import url('https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;600;700;800&amp;display=swap');
      text {{ font-family: 'JetBrains Mono', -apple-system, BlinkMacSystemFont, monospace; }}
    </style>
    <linearGradient id="actArea" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#a692ff" stop-opacity="0.38"/>
      <stop offset="100%" stop-color="#55e5ed" stop-opacity="0.02"/>
    </linearGradient>
    <linearGradient id="actLine" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="#55e5ed"/><stop offset="100%" stop-color="#a692ff"/>
    </linearGradient>
  </defs>

  <rect x="0.5" y="0.5" width="945" height="229" rx="12" fill="#0b1326" stroke="#26344c" stroke-width="1.2"/>
  <text x="22" y="32" font-size="14" font-weight="800" fill="#55e5ed" letter-spacing="0.4">30-DAY CONTRIBUTION ACTIVITY</text>
  <text x="924" y="32" text-anchor="end" font-size="11" fill="#a692ff" font-weight="700">PEAK: {peak_c} ({peak_lbl})</text>

  <!-- Gridlines -->
  <line x1="{gx0}" y1="{gy0}" x2="{gx1}" y2="{gy0}" stroke="#1a273e" stroke-dasharray="3 4"/>
  <line x1="{gx0}" y1="{mid_y:.1f}" x2="{gx1}" y2="{mid_y:.1f}" stroke="#1a273e" stroke-dasharray="3 4"/>
  <line x1="{gx0}" y1="{gy1}" x2="{gx1}" y2="{gy1}" stroke="#26344c"/>

  <text x="44" y="{gy0 + 3}" text-anchor="end" font-size="9.5" fill="#64748b">{max_c}</text>
  <text x="44" y="{mid_y + 3:.1f}" text-anchor="end" font-size="9.5" fill="#64748b">{mid_val}</text>
  <text x="44" y="{gy1 + 3}" text-anchor="end" font-size="9.5" fill="#64748b">0</text>

  <path d="{area_d}" fill="url(#actArea)"/>
  <polyline points="{line_pts}" fill="none" stroke="url(#actLine)" stroke-width="2.4" stroke-linejoin="round"/>
  {"".join(dots)}
  {"".join(x_labels)}

  <!-- Animated Tracer Pulse -->
  <circle r="4.5" fill="#55e5ed">
    <animateMotion dur="5s" repeatCount="indefinite" path="{path_d}"/>
  </circle>
</svg>'''


def render_ekg_telemetry(public_repos):
    return f'''<svg viewBox="0 0 960 120" width="100%" height="auto" xmlns="http://www.w3.org/2000/svg"
     role="img" aria-label="Live EKG Repository Commit Pulse Monitor">
  <title>Repository Commit Pulse Telemetry</title>
  <defs>
    <style>
      @import url('https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;600;700&amp;display=swap');
      text {{ font-family: 'JetBrains Mono', monospace; }}
    </style>
    <linearGradient id="ekgGrad" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="#55e5ed" stop-opacity="0.3"/>
      <stop offset="50%" stop-color="#55e5ed"/>
      <stop offset="100%" stop-color="#a692ff"/>
    </linearGradient>
    <filter id="ekgGlow">
      <feGaussianBlur stdDeviation="2" result="b"/>
      <feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge>
    </filter>
  </defs>

  <rect x="0.5" y="0.5" width="959" height="119" rx="12" fill="#060a14" stroke="#22324d" stroke-width="1.2"/>
  <text x="20" y="24" font-size="11" font-weight="700" fill="#a692ff" letter-spacing="1">
    ⚡ REPOSITORY PULSE // ECG COMMIT TELEMETRY
  </text>
  <text x="940" y="24" text-anchor="end" font-size="11" font-weight="700" fill="#22c55e">
    ● {public_repos} PUBLIC REPOS · ACTIVE PIPELINE
  </text>

  <line x1="20" y1="74" x2="940" y2="74" stroke="#162236" stroke-dasharray="4 4"/>

  <path id="ekgWave" d="M 20 74 L 140 74 L 160 36 L 180 100 L 200 54 L 220 74 L 360 74 L 380 28 L 400 106 L 420 50 L 440 74 L 590 74 L 615 34 L 635 98 L 655 58 L 675 74 L 810 74 L 830 42 L 850 96 L 870 74 L 940 74"
        fill="none" stroke="url(#ekgGrad)" stroke-width="2.4" filter="url(#ekgGlow)"/>

  <circle r="4.5" fill="#ffffff" stroke="#55e5ed" stroke-width="2" filter="url(#ekgGlow)">
    <animateMotion dur="3.8s" repeatCount="indefinite"><mpath href="#ekgWave"/></animateMotion>
  </circle>
</svg>'''


def main():
    data = fetch_github_data()
    curr_streak, curr_range, longest_streak, longest_range, active_days = compute_streaks(data["days"])

    outputs = {
        "github-stats.svg": render_github_stats(data, active_days),
        "github-streak.svg": render_github_streak(data, curr_streak, curr_range, longest_streak, longest_range),
        "top-langs.svg": render_top_langs(data),
        "activity-graph.svg": render_activity_graph(data),
        "ekg-telemetry.svg": render_ekg_telemetry(data["public_repos"]),
    }

    script_dir = os.path.dirname(os.path.abspath(__file__))
    repo_root = os.path.dirname(script_dir)
    target_dirs = [os.path.join(repo_root, "assets")]
    workspace_assets = "D:/Coding/Pranav/assets"
    if os.path.isdir(workspace_assets) and os.path.normcase(workspace_assets) != os.path.normcase(target_dirs[0]):
        target_dirs.append(workspace_assets)

    for d in target_dirs:
        os.makedirs(d, exist_ok=True)
        for name, content in outputs.items():
            with open(os.path.join(d, name), "w", encoding="utf-8") as f:
                f.write(content)

    print(
        f"Stats generated: {data['total_contributions']} contribs | "
        f"{curr_streak}d current streak ({curr_range}) | "
        f"{longest_streak}d longest ({longest_range}) | "
        f"{data['public_repos']} repos | {data['total_stars']} stars"
    )


if __name__ == "__main__":
    main()
