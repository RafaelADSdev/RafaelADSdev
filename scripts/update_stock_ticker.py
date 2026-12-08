"""Render the profile's Stock Ticker in Glisse Liquid Glass SVG from public GitHub activity."""

import base64
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from html import escape
from io import BytesIO
import json
import math
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from PIL import Image, ImageOps

from liquid_glass_icons import (
    AZURE,
    CORAL,
    CORAL_BRIGHT,
    FG,
    GOLD,
    LANGUAGE_STYLE,
    MINT,
    MINT_BRIGHT,
    MUTED,
    SECONDARY,
    SUBTLE,
    SYMBOL_STYLE,
    base_style,
    glass_card_header,
    glass_defs,
    glass_icon_tile,
    glass_pill,
    glass_window_shell,
    render_icon,
)


DAY = timedelta(days=1)
WINDOW = 26 * 7
OWNER = "RafaelADSdev"
ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "assets" / "stock-ticker"
ZONA = "America/Sao_Paulo"
MONTHS = ("JAN", "FEV", "MAR", "ABR", "MAI", "JUN", "JUL", "AGO", "SET", "OUT", "NOV", "DEZ")

PROJECTS = (
    ("Vercuno", "Vercuno", "VERC", "TS"),
    ("Prumo", "prumo", "PRUM", "TS"),
    ("Bloco", "notionREA", "BLOC", "TS"),
    ("Zelo", "Zelo", "ZELO", "JS"),
    ("Cifrio", "Cifrio", "CIFR", "TS"),
    ("Portfólio", "Site-curriculo-", "SITE", "HTML"),
)
PROJECT_KEYS = tuple(f"repo{index}" for index in range(len(PROJECTS)))

LINK_BUTTONS = (
    ("link-portfolio.svg", "Portfólio", "portfolio", MINT, 128),
    ("link-linkedin.svg", "LinkedIn", "linkedin", "#38BDF8", 124),
    ("link-projetos.svg", "Projetos", "github", "#F1F5F9", 122),
    ("link-steam.svg", "Steam", "steam", "#60A5FA", 108),
)

USER_QUERY = """
query StockTicker(
  $owner: String!, $from: DateTime!, $to: DateTime!, $since: GitTimestamp!, $until: GitTimestamp!
) {
  user(login: $owner) {
    avatarUrl(size: 320)
    followers { totalCount }
    contributionsCollection(from: $from, to: $to) {
      contributionCalendar {
        weeks { contributionDays { date contributionCount } }
      }
    }
  }
"""
REPO_QUERY = """
  {key}: repository(owner: $owner, name: "{repo}") {{
    visibility
    stargazerCount
    defaultBranchRef {{
      target {{ ... on Commit {{ history(first: 1, since: $since, until: $until) {{ totalCount }} }} }}
    }}
  }}
"""
QUERY = USER_QUERY + "".join(
    REPO_QUERY.format(key=key, repo=repo)
    for key, (_, repo, _, _) in zip(PROJECT_KEYS, PROJECTS)
) + "}"
REPOSITORIES_QUERY = """
query StockTickerRepositories($owner: String!, $after: String) {
  user(login: $owner) {
    repositories(first: 100, after: $after, privacy: PUBLIC, ownerAffiliations: OWNER) {
      totalCount
      pageInfo { hasNextPage endCursor }
      nodes {
        stargazerCount
        isFork
        languages(first: 100, orderBy: {field: SIZE, direction: DESC}) {
          totalSize
          edges { size node { name color } }
        }
      }
    }
  }
}
"""


@dataclass(frozen=True)
class Project:
    name: str
    ticker: str
    symbol: str
    stars: int | None
    commits: int | None


@dataclass(frozen=True)
class Language:
    name: str
    color: str
    share: float


@dataclass(frozen=True)
class Profile:
    followers: int
    repositories: int
    stars: int
    languages: tuple[Language, ...]


@dataclass(frozen=True)
class Activity:
    day: date
    counts: dict[date, int]
    projects: tuple[Project, ...]
    profile: Profile

    @property
    def start(self):
        return self.day - (WINDOW - 1) * DAY

    @property
    def year_start(self):
        return self.day.replace(month=1, day=1)

    def calendar(self):
        return [self.counts[self.start + index * DAY] for index in range(WINDOW)]

    def moving_total(self, day):
        return sum(self.counts[day - offset * DAY] for offset in range(30))

    def weekly_candles(self):
        for index in range(26):
            first = self.start + index * 7 * DAY
            values = [self.moving_total(first + offset * DAY) for offset in range(-1, 7)]
            volume = sum(self.counts[first + offset * DAY] for offset in range(7))
            yield values[0], max(values), min(values), values[-1], volume

    def summary(self):
        calendar = self.calendar()
        longest = run = 0
        for count in calendar:
            run = run + 1 if count else 0
            longest = max(longest, run)
        latest_days = calendar if calendar[-1] else calendar[:-1]
        current = 0
        for count in reversed(latest_days):
            if count == 0:
                break
            current += 1
        year = sum(value for day, value in self.counts.items() if self.year_start <= day <= self.day)
        return current, longest, year

    def latest(self):
        return self.moving_total(self.day), self.moving_total(self.day - 28 * DAY)


def github_graphql(query, variables, token):
    request = Request(
        "https://api.github.com/graphql",
        data=json.dumps({"query": query, "variables": variables}).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "rafael-stock-ticker",
        },
    )
    with urlopen(request, timeout=30) as response:
        payload = json.load(response)
    errors = []
    for error in payload.get("errors", []):
        path = error.get("path") or []
        if error.get("type") == "NOT_FOUND" and len(path) == 1 and path[0] in PROJECT_KEYS:
            continue
        errors.append(error["message"])
    if errors:
        raise RuntimeError("Erro na consulta ao GitHub: " + " ".join(errors))
    return payload["data"]


def get_profile(followers, token):
    cursor = None
    stars = total_size = 0
    sizes = Counter()
    colors = {}
    while True:
        data = github_graphql(REPOSITORIES_QUERY, {"owner": OWNER, "after": cursor}, token)
        repos = data["user"]["repositories"]
        for repo in repos["nodes"]:
            stars += repo["stargazerCount"]
            if repo["isFork"] or not repo["languages"]:
                continue
            total_size += repo["languages"]["totalSize"]
            for edge in repo["languages"]["edges"]:
                language = edge["node"]
                name = language["name"]
                sizes[name] += edge["size"]
                colors[name] = language["color"] or MUTED

        page = repos["pageInfo"]
        if not page["hasNextPage"]:
            break
        cursor = page["endCursor"]

    languages = tuple(
        Language(name, colors[name], size / total_size)
        for name, size in sizes.most_common(5)
        if size
    )
    return Profile(followers, repos["totalCount"], stars, languages)


def encode_avatar_data_uri(raw_bytes: bytes) -> str:
    """Deterministically resize avatar to 192x192 JPEG data URI for universal SVG <img> support."""
    with Image.open(BytesIO(raw_bytes)) as img:
        rgb = ImageOps.fit(img.convert("RGB"), (192, 192), method=Image.Resampling.LANCZOS)
        buf = BytesIO()
        rgb.save(buf, format="JPEG", quality=92, subsampling=0)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


def get_activity(now, token):
    day = now.date()
    first_day = min(day.replace(month=1, day=1), day - (WINDOW + 29) * DAY)
    until = now.astimezone(timezone.utc).isoformat()
    variables = {
        "owner": OWNER,
        "from": datetime.combine(first_day, time.min, timezone.utc).isoformat(),
        "to": until,
        "since": (now - 30 * DAY).astimezone(timezone.utc).isoformat(),
        "until": until,
    }
    data = github_graphql(QUERY, variables, token)
    user = data.get("user")
    if not user or not user.get("contributionsCollection"):
        raise RuntimeError("O GitHub não retornou o calendário de contribuições.")

    calendar = user["contributionsCollection"]["contributionCalendar"]
    counts = {
        date.fromisoformat(entry["date"]): entry["contributionCount"]
        for week in calendar["weeks"]
        for entry in week["contributionDays"]
    }
    missing = set(first_day + offset * DAY for offset in range((day - first_day).days)) - counts.keys()
    if missing:
        raise RuntimeError(f"O calendário chegou incompleto. Primeira data ausente: {min(missing)}")
    counts.setdefault(day, 0)

    projects = []
    for key, (label, _, ticker_symbol, symbol) in zip(PROJECT_KEYS, PROJECTS):
        repo = data.get(key)
        if not repo or repo["visibility"] != "PUBLIC":
            projects.append(Project(label, ticker_symbol, symbol, None, None))
            continue
        branch = repo["defaultBranchRef"]
        commits = branch["target"]["history"]["totalCount"] if branch else 0
        projects.append(Project(label, ticker_symbol, symbol, repo["stargazerCount"], commits))

    profile = get_profile(user["followers"]["totalCount"], token)

    avatar_url = user["avatarUrl"]
    url = urlsplit(avatar_url)
    if url.scheme != "https" or url.hostname != "avatars.githubusercontent.com":
        raise RuntimeError("O GitHub retornou um endereço de avatar inesperado.")
    with urlopen(avatar_url, timeout=15) as response:
        encoded_avatar = response.read()
    avatar_uri = encode_avatar_data_uri(encoded_avatar)
    return Activity(day, counts, tuple(projects), profile), avatar_uri


def asset_name(section, mobile):
    if section == "painel":
        return "mobile.svg" if mobile else "painel.svg"
    return f"{section}-mobile.svg" if mobile else f"{section}.svg"


def svg_doc(width: int, height: int, body: str) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" fill="none">'
        f"{base_style()}{body}</svg>\n"
    )


def avatar_lens(
    prefix: str,
    clip_id: str,
    x: float,
    y: float,
    size: float,
    avatar_uri: str,
    live_dot: bool = True,
) -> str:
    """Encase circular portrait inside a double-bezel Glisse Liquid Glass lens."""
    cx = x + size / 2.0
    cy = y + size / 2.0
    outer_r = size / 2.0
    inner_pad = 4.0 if size < 80 else 5.5
    inner_r = outer_r - inner_pad
    ix = cx - inner_r
    iy = cy - inner_r
    iw = inner_r * 2.0
    parts = [
        f'<clipPath id="{clip_id}"><circle cx="{cx:.1f}" cy="{cy:.1f}" r="{inner_r:.1f}"/></clipPath>',
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{outer_r:.1f}" fill="#080B11" fill-opacity="0.72"/>',
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{outer_r:.1f}" fill="url(#{prefix}-pill)" stroke="url(#{prefix}-rim)" stroke-width="1.35"/>',
        f'<image x="{ix:.1f}" y="{iy:.1f}" width="{iw:.1f}" height="{iw:.1f}" href="{avatar_uri}" clip-path="url(#{clip_id})" preserveAspectRatio="xMidYMid slice"/>',
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{inner_r:.1f}" stroke="#FFFFFF" stroke-opacity="0.22" stroke-width="1"/>',
    ]
    if live_dot:
        dr = 5.5 if size < 80 else 7.5
        rim_offset = (outer_r - 2.0) * 0.70710678
        dx = cx + rim_offset
        dy = cy + rim_offset
        parts.append(
            f'<circle cx="{dx:.1f}" cy="{dy:.1f}" r="{dr + 2.4:.1f}" fill="#0B0E14"/>'
            f'<circle cx="{dx:.1f}" cy="{dy:.1f}" r="{dr:.1f}" fill="{MINT}" stroke="#BBF7D0" stroke-opacity="0.75" stroke-width="1"/>'
        )
    return "".join(parts)


def tech_glass_badge(prefix: str, x: float, y: float, size: float, symbol: str, rx: float = 6.5) -> str:
    """Render an authentic vector brand emblem inside a tinted Glisse Liquid Glass squircle."""
    icon_key, primary, _ = SYMBOL_STYLE.get(symbol, ("code", AZURE, "#BAE6FD"))
    # TypeScript and JavaScript are full square logos; give them snug framing inside a glass rim
    pad = size * (0.16 if icon_key in ("typescript", "javascript") else 0.19)
    inner = size - 2.0 * pad
    return (
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{size:.1f}" height="{size:.1f}" rx="{rx:.1f}" fill="{primary}" fill-opacity="0.16"/>'
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{size:.1f}" height="{size:.1f}" rx="{rx:.1f}" fill="url(#{prefix}-pill)" stroke="url(#{prefix}-pill-rim)" stroke-width="0.9"/>'
        + render_icon(icon_key, x + pad, y + pad, inner, primary)
    )


def ticker(activity: Activity, avatar_uri: str, mobile: bool, directory: Path) -> None:
    width, height = (640, 526) if mobile else (1000, 570)
    margin = 24 if mobile else 28
    right = width - margin
    prefix = "tkm" if mobile else "tk"

    current, previous = activity.latest()
    change = current - previous
    bullish_overall = change >= 0
    glow_color = MINT if bullish_overall else CORAL

    extra_defs = f"""
  <linearGradient id="{prefix}-bull-candle" x1="0%" y1="0%" x2="0%" y2="100%">
    <stop offset="0%" stop-color="{MINT_BRIGHT}" stop-opacity="0.95"/>
    <stop offset="55%" stop-color="{MINT}" stop-opacity="0.80"/>
    <stop offset="100%" stop-color="#1E9E40" stop-opacity="0.64"/>
  </linearGradient>
  <linearGradient id="{prefix}-bear-candle" x1="0%" y1="0%" x2="0%" y2="100%">
    <stop offset="0%" stop-color="{CORAL_BRIGHT}" stop-opacity="0.92"/>
    <stop offset="55%" stop-color="{CORAL}" stop-opacity="0.78"/>
    <stop offset="100%" stop-color="#C82921" stop-opacity="0.62"/>
  </linearGradient>
  <linearGradient id="{prefix}-coral-pill" x1="0%" y1="0%" x2="0%" y2="100%">
    <stop offset="0%" stop-color="{CORAL_BRIGHT}" stop-opacity="0.22"/>
    <stop offset="100%" stop-color="{CORAL}" stop-opacity="0.13"/>
  </linearGradient>
  <linearGradient id="{prefix}-coral-rim" x1="0%" y1="0%" x2="100%" y2="100%">
    <stop offset="0%" stop-color="#FECDD3" stop-opacity="0.58"/>
    <stop offset="45%" stop-color="{CORAL}" stop-opacity="0.16"/>
    <stop offset="100%" stop-color="#FDA4AF" stop-opacity="0.34"/>
  </linearGradient>"""

    parts = [
        glass_defs(
            prefix,
            glow1=("84%", "24%", glow_color, 0.16),
            glow2=("16%", "14%", AZURE, 0.11),
            extra=extra_defs,
        ),
        glass_window_shell(prefix, width, height, radius=22),
    ]

    # Header section
    avatar_size = 52 if mobile else 60
    parts.append(avatar_lens(prefix, f"{prefix}-av", margin, 22, avatar_size, avatar_uri, live_dot=True))
    text_x = margin + avatar_size + 16
    parts.append(
        f'<text x="{text_x}" y="{53 if not mobile else 50}" class="sans" font-size="{38 if not mobile else 34}" '
        f'font-weight="750" letter-spacing="-0.03em" fill="url(#{prefix}-wordmark)">$RAFAE</text>'
    )
    if not mobile:
        pill_x = text_x + 158
        pill_y = 25
        pill_w = 216
        pill_h = 30
        parts.append(glass_pill(prefix, pill_x, pill_y, pill_w, pill_h, variant="azure"))
        parts.append(render_icon("typescript", pill_x + 12, pill_y + 7.5, 15, "#3898FF"))
        parts.append(
            f'<text x="{pill_x + 35}" y="{pill_y + 19.5}" class="mono" font-size="12.5" font-weight="600" '
            f'letter-spacing="0.06em" fill="#9AD0FF">SETOR · TYPESCRIPT</text>'
        )

    subtitle = (
        "Rafael Arcanjo · GitHub · últimos 30 dias"
        if mobile
        else "Rafael Arcanjo · GitHub · contribuições nos últimos 30 dias"
    )
    parts.append(
        f'<text x="{text_x}" y="{78 if not mobile else 73}" class="sans" font-size="{15.5 if not mobile else 14.5}" '
        f'font-weight="450" fill="{MUTED}">{escape(subtitle)}</text>'
    )

    # Price + Delta Liquid Glass Pill
    price = "$" + f"{current * 0.30:.2f}"
    parts.append(
        f'<text x="{right}" y="{52 if not mobile else 49}" text-anchor="end" class="sans" '
        f'font-size="{40 if not mobile else 34}" font-weight="750" letter-spacing="-0.03em" '
        f'fill="url(#{prefix}-wordmark)">{price}</text>'
    )

    delta_str = f"{abs(change) / previous:.1%}".replace(".", ",") if previous else f"{abs(change)}"
    delta_label = f"{delta_str} · 4 SEMANAS"
    pill_w = len(delta_label) * 7.8 + 34
    pill_h = 25.0
    pill_x = right - pill_w
    pill_y = 61.0 if not mobile else 58.0
    if change > 0:
        parts.append(glass_pill(prefix, pill_x, pill_y, pill_w, pill_h, variant="mint"))
        t_icon, t_color = "trend_up", MINT_BRIGHT
    elif change < 0:
        parts.append(
            f'<rect x="{pill_x:.1f}" y="{pill_y:.1f}" width="{pill_w:.1f}" height="{pill_h:.1f}" rx="{pill_h/2:.1f}" '
            f'fill="url(#{prefix}-coral-pill)" stroke="url(#{prefix}-coral-rim)" stroke-width="1"/>'
        )
        t_icon, t_color = "trend_down", CORAL_BRIGHT
    else:
        parts.append(glass_pill(prefix, pill_x, pill_y, pill_w, pill_h, variant="neutral"))
        t_icon, t_color = "trend_flat", SECONDARY

    parts.append(render_icon(t_icon, pill_x + 9, pill_y + 5.5, 14, t_color, stroke_width=2.4))
    parts.append(
        f'<text x="{pill_x + 26:.1f}" y="{pill_y + 16.8:.1f}" class="mono" font-size="12" font-weight="600" '
        f'letter-spacing="0.04em" fill="{t_color}">{escape(delta_label)}</text>'
    )

    # Recessed Chart Glass Arena
    well_top = 100 if not mobile else 94
    well_bottom = height - (74 if not mobile else 68)
    well_h = well_bottom - well_top
    parts.append(
        f'<rect x="{margin}" y="{well_top}" width="{right - margin}" height="{well_h}" rx="16" '
        f'fill="#06080D" fill-opacity="0.48" stroke="#FFFFFF" stroke-opacity="0.07" stroke-width="1"/>'
    )

    candles = list(activity.weekly_candles())
    pad_x = 16 if mobile else 20
    axis_reserve = 0 if mobile else 36
    chart_left = margin + pad_x
    chart_right = right - pad_x - axis_reserve
    plot_top = well_top + 22
    plot_bottom = well_top + (242 if mobile else 274)
    volume_end = well_bottom - 34

    peak_volume = max(max(row[4] for row in candles), 1)
    roof = max(20, math.ceil(max(row[1] for row in candles) / 20) * 20)
    slot = (chart_right - chart_left) / len(candles)
    bar_width = slot * 0.58

    def spot(count: float) -> float:
        return plot_bottom - count * (plot_bottom - plot_top) / roof

    # Dashed horizontal grid + Y-axis labels
    for step in range(5):
        val = round(roof * (4 - step) / 4)
        yy = plot_top + step * (plot_bottom - plot_top) / 4.0
        parts.append(
            f'<line x1="{chart_left:.1f}" y1="{yy:.1f}" x2="{chart_right:.1f}" y2="{yy:.1f}" '
            f'stroke="#FFFFFF" stroke-opacity="0.06" stroke-width="1" stroke-dasharray="3 6"/>'
        )
        if not mobile:
            parts.append(
                f'<text x="{right - pad_x:.1f}" y="{yy + 3.8:.1f}" text-anchor="end" class="mono" '
                f'font-size="10.5" fill="{SUBTLE}">{val}</text>'
            )

    # Current close laser line
    latest_close = candles[-1][3]
    ly = spot(latest_close)
    laser_color = MINT if bullish_overall else CORAL
    parts.append(
        f'<line x1="{chart_left:.1f}" y1="{ly:.1f}" x2="{chart_right:.1f}" y2="{ly:.1f}" '
        f'stroke="{laser_color}" stroke-opacity="0.30" stroke-width="1" stroke-dasharray="4 4"/>'
    )

    # Liquid Glass Candlesticks + Frosted Volume Bars
    vol_max_h = volume_end - plot_bottom - 14
    for index, (opened, high, low, closed, vol) in enumerate(candles):
        xx = chart_left + (index + 0.5) * slot
        if closed > opened:
            wick_c = MINT_BRIGHT
            fill_ref = f"url(#{prefix}-bull-candle)"
            rim_ref = f"url(#{prefix}-mint-rim)"
            vol_c, vol_op = MINT, "0.22"
        elif closed < opened:
            wick_c = CORAL_BRIGHT
            fill_ref = f"url(#{prefix}-bear-candle)"
            rim_ref = f"url(#{prefix}-coral-rim)"
            vol_c, vol_op = CORAL, "0.20"
        else:
            wick_c = "#8A94A6"
            fill_ref = f"url(#{prefix}-pill)"
            rim_ref = f"url(#{prefix}-pill-rim)"
            vol_c, vol_op = "#FFFFFF", "0.10"

        parts.append(
            f'<line x1="{xx:.1f}" y1="{spot(high):.1f}" x2="{xx:.1f}" y2="{spot(low):.1f}" '
            f'stroke="{wick_c}" stroke-opacity="0.82" stroke-width="1.75" stroke-linecap="round"/>'
        )
        top, bottom = sorted((spot(opened), spot(closed)))
        body_h = max(3.2, bottom - top)
        bx = xx - bar_width / 2.0
        rx = min(3.8, bar_width / 2.0, body_h / 2.0)
        parts.append(
            f'<rect x="{bx:.1f}" y="{top:.1f}" width="{bar_width:.1f}" height="{body_h:.1f}" rx="{rx:.1f}" '
            f'fill="{fill_ref}" stroke="{rim_ref}" stroke-width="0.95"/>'
        )
        if vol > 0:
            vh = max(2.5, (vol / peak_volume) * vol_max_h)
            vy = volume_end - vh
            parts.append(
                f'<rect x="{bx:.1f}" y="{vy:.1f}" width="{bar_width:.1f}" height="{vh:.1f}" rx="2.2" '
                f'fill="{vol_c}" fill-opacity="{vol_op}" stroke="#FFFFFF" stroke-opacity="0.14" stroke-width="0.7"/>'
            )

    # Arena footer caption
    collected = activity.day
    stamp = f"{collected.day:02d} {MONTHS[collected.month - 1]} {collected.year}"
    cap_y = well_bottom - 12
    parts.append(
        f'<text x="{chart_left:.1f}" y="{cap_y:.1f}" class="mono" font-size="11.5" font-weight="500" '
        f'letter-spacing="0.07em" fill="{MUTED}">VOLUME SEMANAL · 26 SEMANAS</text>'
        f'<text x="{right - pad_x:.1f}" y="{cap_y:.1f}" text-anchor="end" class="mono" font-size="11.5" '
        f'font-weight="500" letter-spacing="0.06em" fill="{MUTED}">{stamp}</text>'
    )

    # Bottom Glisse Floating Dock: 4 individual Liquid Glass capsules
    dock_y = height - (56 if not mobile else 52)
    dock_h = 38 if not mobile else 34
    gap = 8 if mobile else 10
    count_items = 4
    item_w = (right - margin - gap * (count_items - 1)) / count_items

    for index, project in enumerate(activity.projects[:count_items]):
        ix = margin + index * (item_w + gap)
        parts.append(glass_pill(prefix, ix, dock_y, item_w, dock_h, variant="neutral", rx=11.0))
        cy = dock_y + dock_h / 2.0
        badge_s = 20.0 if not mobile else 18.0
        parts.append(tech_glass_badge(prefix, ix + 10, cy - badge_s / 2.0, badge_s, project.symbol, rx=5.5))
        parts.append(
            f'<text x="{ix + 10 + badge_s + 8:.1f}" y="{cy + 4.5:.1f}" class="mono" '
            f'font-size="{13.5 if not mobile else 12.5}" font-weight="600" letter-spacing="0.03em" '
            f'fill="{FG}">{escape(project.name.upper())}</text>'
        )
        active = bool(project.commits)
        if not mobile:
            stars_val = "–" if project.stars is None else str(project.stars)
            star_c = GOLD if (project.stars or 0) > 0 else SUBTLE
            star_txt_c = FG if (project.stars or 0) > 0 else MUTED
            parts.append(render_icon("star", ix + item_w - 64, cy - 6.5, 13, star_c))
            parts.append(
                f'<text x="{ix + item_w - 46:.1f}" y="{cy + 4.5:.1f}" class="mono" font-size="12.5" '
                f'font-weight="600" fill="{star_txt_c}">{stars_val}</text>'
            )
            st_icon = "trend_up" if active else "trend_flat"
            st_color = MINT_BRIGHT if active else SUBTLE
            parts.append(render_icon(st_icon, ix + item_w - 24, cy - 7, 14, st_color, stroke_width=2.4))
        else:
            dot_c = MINT if active else SUBTLE
            parts.append(f'<circle cx="{ix + item_w - 13:.1f}" cy="{cy:.1f}" r="3.5" fill="{dot_c}"/>')

    (directory / asset_name("painel", mobile)).write_text(svg_doc(width, height, "".join(parts)), encoding="utf-8")


def profile_labels(profile: Profile) -> tuple[str, str, str]:
    return (
        f"{profile.followers} seguidor{'es' if profile.followers != 1 else ''}",
        f"{profile.repositories} repositório{'s públicos' if profile.repositories != 1 else ' público'}",
        f"{profile.stars} estrela{'s' if profile.stars != 1 else ''}",
    )


def profile_card(profile: Profile, avatar_uri: str, mobile: bool, directory: Path) -> None:
    width, height = (640, 262) if mobile else (1000, 252)
    inset = 24 if mobile else 34
    header_h = 56 if mobile else 64
    prefix = "pfm" if mobile else "pf"

    parts = [
        glass_defs(prefix, glow1=("88%", "45%", AZURE, 0.13), glow2=("14%", "18%", MINT, 0.09)),
        glass_window_shell(prefix, width, height, radius=20),
        glass_card_header(prefix, width, inset, header_h, "user", "PERFIL", "GITHUB · PORTFÓLIO", mobile=mobile),
    ]

    portrait_size = 96 if mobile else 136
    px = width - inset - portrait_size
    py = header_h + (22 if mobile else 26)
    parts.append(avatar_lens(prefix, f"{prefix}-av", px, py, portrait_size, avatar_uri, live_dot=True))

    parts.append(
        f'<text x="{inset}" y="{header_h + (44 if mobile else 52)}" class="sans" '
        f'font-size="{28 if mobile else 33}" font-weight="750" letter-spacing="-0.025em" '
        f'fill="url(#{prefix}-wordmark)">Rafael Arcanjo</text>'
    )

    followers_lbl, repos_lbl, stars_lbl = profile_labels(profile)

    if mobile:
        parts.append(
            f'<text x="{inset}" y="{header_h + 74}" class="sans" font-size="17" font-weight="500" fill="{SECONDARY}">'
            f"Desenvolvedor web e mobile</text>"
            f'<text x="{inset}" y="{header_h + 98}" class="sans" font-size="15" fill="{MUTED}">'
            f"TypeScript · React · React Native</text>"
        )
        pills = (
            ("pin", "Recife, PE", MINT),
            ("users", followers_lbl, AZURE),
            ("repos", f"{profile.repositories} repos", "#A78BFA"),
            ("star", stars_lbl, GOLD if profile.stars > 0 else MUTED),
        )
        cur_x = float(inset)
        pill_y = height - 46.0
        for icon_key, lbl, ic_color in pills:
            pw = len(lbl) * 7.4 + 34.0
            parts.append(glass_pill(prefix, cur_x, pill_y, pw, 27.0, variant="neutral"))
            parts.append(render_icon(icon_key, cur_x + 9, pill_y + 6.8, 13.5, ic_color))
            parts.append(
                f'<text x="{cur_x + 26.5:.1f}" y="{pill_y + 17.8:.1f}" class="mono" font-size="12" '
                f'font-weight="500" fill="{SECONDARY}">{escape(lbl)}</text>'
            )
            cur_x += pw + 8.0
    else:
        parts.append(
            f'<text x="{inset}" y="{header_h + 86}" class="sans" font-size="18" font-weight="450" fill="{SECONDARY}">'
            f"Desenvolvedor web e mobile · TypeScript, React e React Native.</text>"
        )
        pills = (
            ("pin", "Recife, PE", MINT),
            ("users", followers_lbl, "#60A5FA"),
            ("repos", repos_lbl, "#C084FC"),
            ("star", stars_lbl, GOLD if profile.stars > 0 else MUTED),
        )
        cur_x = float(inset)
        pill_y = height - 54.0
        for icon_key, lbl, ic_color in pills:
            pw = len(lbl) * 7.7 + 38.0
            parts.append(glass_pill(prefix, cur_x, pill_y, pw, 29.0, variant="neutral"))
            parts.append(render_icon(icon_key, cur_x + 10.5, pill_y + 7.5, 14.0, ic_color))
            parts.append(
                f'<text x="{cur_x + 29:.1f}" y="{pill_y + 19:.1f}" class="mono" font-size="12.5" '
                f'font-weight="500" fill="{SECONDARY}">{escape(lbl)}</text>'
            )
            cur_x += pw + 10.0

    (directory / asset_name("perfil", mobile)).write_text(svg_doc(width, height, "".join(parts)), encoding="utf-8")


def projects_card(projects: tuple[Project, ...], mobile: bool, directory: Path) -> None:
    width = 640 if mobile else 1000
    header_h = 56 if mobile else 64
    row_h = 58
    height = header_h + 20 + len(projects) * row_h
    inset = 24 if mobile else 34
    prefix = "ctm" if mobile else "ct"

    parts = [
        glass_defs(prefix, glow1=("85%", "16%", MINT, 0.12), glow2=("12%", "80%", AZURE, 0.09)),
        glass_window_shell(prefix, width, height, radius=20),
        glass_card_header(
            prefix,
            width,
            inset,
            header_h,
            "candlestick",
            "CARTEIRA DE PROJETOS",
            "30 DIAS · BRANCH PRINCIPAL",
            mobile=mobile,
        ),
    ]

    peak_commits = max([p.commits or 0 for p in projects] + [1])

    for index, project in enumerate(projects):
        cy = header_h + 10 + (index + 0.5) * row_h

        # Ticker mono glass pill
        tk_w = 56.0 if mobile else 62.0
        tk_h = 25.0
        parts.append(glass_pill(prefix, inset, cy - tk_h / 2.0, tk_w, tk_h, variant="neutral", rx=7.5))
        parts.append(
            f'<text x="{inset + tk_w / 2:.1f}" y="{cy + 4.3:.1f}" text-anchor="middle" class="mono" '
            f'font-size="12.5" font-weight="700" letter-spacing="0.05em" fill="{FG}">{escape(project.ticker)}</text>'
        )

        # Official vector brand icon in tinted glass squircle
        icon_x = inset + tk_w + (12 if mobile else 18)
        icon_s = 26.0 if mobile else 28.0
        parts.append(tech_glass_badge(prefix, icon_x, cy - icon_s / 2.0, icon_s, project.symbol, rx=7.5))

        # Project Name
        name_x = icon_x + icon_s + (10 if mobile else 14)
        parts.append(
            f'<text x="{name_x:.1f}" y="{cy + 5.5:.1f}" class="sans" font-size="{16 if mobile else 17}" '
            f'font-weight="600" fill="{FG}">{escape(project.name)}</text>'
        )

        status_w = 84.0 if mobile else 92.0
        status_h = 26.0
        status_x = width - inset - status_w

        if project.commits is None:
            parts.append(glass_pill(prefix, status_x, cy - status_h / 2.0, status_w, status_h, variant="neutral"))
            parts.append(
                f'<text x="{status_x + status_w / 2:.1f}" y="{cy + 4.2:.1f}" text-anchor="middle" class="mono" '
                f'font-size="11.5" fill="{MUTED}">sem dados</text>'
            )
        else:
            # Desktop Liquid Glass capillary volume bar
            if not mobile:
                bar_x = 430.0
                bar_w = 190.0
                bar_h = 8.0
                by = cy - bar_h / 2.0
                parts.append(
                    f'<rect x="{bar_x:.1f}" y="{by:.1f}" width="{bar_w:.1f}" height="{bar_h:.1f}" rx="4" '
                    f'fill="#FFFFFF" fill-opacity="0.055" stroke="#FFFFFF" stroke-opacity="0.08" stroke-width="0.8"/>'
                )
                if project.commits > 0:
                    fw = max(10.0, bar_w * (project.commits / peak_commits))
                    parts.append(
                        f'<rect x="{bar_x:.1f}" y="{by:.1f}" width="{fw:.1f}" height="{bar_h:.1f}" rx="4" '
                        f'fill="{MINT}" fill-opacity="0.78" stroke="#BBF7D0" stroke-opacity="0.55" stroke-width="0.8"/>'
                    )

            vol_x = 400.0 if mobile else 705.0
            parts.append(
                f'<text x="{vol_x:.1f}" y="{cy + 4.5:.1f}" text-anchor="end" class="mono" font-size="13.5" '
                f'font-weight="500" fill="{MUTED}">vol {project.commits}</text>'
            )

            # Star vector icon + count
            star_val = project.stars or 0
            star_c = GOLD if star_val > 0 else SUBTLE
            star_txt = FG if star_val > 0 else MUTED
            star_x = 456.0 if mobile else 795.0
            parts.append(render_icon("star", star_x, cy - 6.8, 13.5, star_c))
            parts.append(
                f'<text x="{star_x + 19:.1f}" y="{cy + 4.5:.1f}" class="mono" font-size="13.5" '
                f'font-weight="600" fill="{star_txt}">{star_val}</text>'
            )

            # Status Liquid Glass Capsule Pill
            if project.commits > 0:
                parts.append(glass_pill(prefix, status_x, cy - status_h / 2.0, status_w, status_h, variant="mint"))
                parts.append(render_icon("trend_up", status_x + 11, cy - 6.5, 13, MINT_BRIGHT, stroke_width=2.4))
                parts.append(
                    f'<text x="{status_x + 29:.1f}" y="{cy + 4.3:.1f}" class="mono" font-size="12.5" '
                    f'font-weight="600" fill="{MINT_BRIGHT}">ativo</text>'
                )
            else:
                parts.append(glass_pill(prefix, status_x, cy - status_h / 2.0, status_w, status_h, variant="neutral"))
                parts.append(render_icon("trend_flat", status_x + 10, cy - 6.5, 13, MUTED, stroke_width=2.2))
                parts.append(
                    f'<text x="{status_x + 26:.1f}" y="{cy + 4.3:.1f}" class="mono" font-size="12.5" '
                    f'font-weight="500" fill="{MUTED}">quieto</text>'
                )

        if index < len(projects) - 1:
            dy = cy + row_h / 2.0
            parts.append(
                f'<line x1="{inset}" y1="{dy:.1f}" x2="{width - inset}" y2="{dy:.1f}" '
                f'stroke="#FFFFFF" stroke-opacity="0.06" stroke-width="1"/>'
            )

    (directory / asset_name("carteira", mobile)).write_text(svg_doc(width, height, "".join(parts)), encoding="utf-8")


def languages_card(languages: tuple[Language, ...], mobile: bool, directory: Path) -> None:
    width = 640 if mobile else 1000
    header_h = 56 if mobile else 64
    rows = max(len(languages), 1)
    row_h = 48
    height = header_h + 26 + rows * row_h
    inset = 24 if mobile else 34
    prefix = "lgm" if mobile else "lg"

    extra_grads = []
    for idx, lang in enumerate(languages):
        _, primary, highlight = LANGUAGE_STYLE.get(lang.name, ("code", lang.color or AZURE, "#E2E8F0"))
        extra_grads.append(
            f'<linearGradient id="{prefix}-bar-{idx}" x1="0%" y1="0%" x2="100%" y2="0%">'
            f'<stop offset="0%" stop-color="{primary}" stop-opacity="0.86"/>'
            f'<stop offset="100%" stop-color="{highlight}" stop-opacity="0.95"/>'
            f"</linearGradient>"
        )

    parts = [
        glass_defs(
            prefix,
            glow1=("22%", "30%", AZURE, 0.13),
            glow2=("82%", "75%", "#A855F7", 0.10),
            extra="".join(extra_grads),
        ),
        glass_window_shell(prefix, width, height, radius=20),
        glass_card_header(
            prefix,
            width,
            inset,
            header_h,
            "code",
            "ALOCAÇÃO POR LINGUAGEM",
            "SEM FORKS · PÚBLICOS",
            mobile=mobile,
        ),
    ]

    if not languages:
        parts.append(
            f'<text x="{inset}" y="{header_h + 44}" class="sans" font-size="16" fill="{MUTED}">'
            f"Nenhuma linguagem detectada.</text>"
        )
    else:
        track_start, track_end = (214.0, 536.0) if mobile else (256.0, 882.0)
        track_w = track_end - track_start
        top_share = languages[0].share

        for idx, language in enumerate(languages):
            cy = header_h + 13 + (idx + 0.5) * row_h
            icon_key, primary, _ = LANGUAGE_STYLE.get(language.name, ("code", language.color or AZURE, "#E2E8F0"))

            # Tinted Liquid Glass Squircle Icon
            tile_s = 28.0 if mobile else 30.0
            pad = tile_s * (0.16 if icon_key in ("typescript", "javascript", "css", "swift") else 0.19)
            parts.append(
                f'<rect x="{inset:.1f}" y="{cy - tile_s / 2:.1f}" width="{tile_s:.1f}" height="{tile_s:.1f}" rx="8" '
                f'fill="{primary}" fill-opacity="0.16"/>'
                f'<rect x="{inset:.1f}" y="{cy - tile_s / 2:.1f}" width="{tile_s:.1f}" height="{tile_s:.1f}" rx="8" '
                f'fill="url(#{prefix}-pill)" stroke="url(#{prefix}-pill-rim)" stroke-width="0.95"/>'
                + render_icon(icon_key, inset + pad, cy - tile_s / 2 + pad, tile_s - 2 * pad, primary)
            )

            parts.append(
                f'<text x="{inset + tile_s + 13:.1f}" y="{cy + 5.5:.1f}" class="sans" '
                f'font-size="{16 if mobile else 16.5}" font-weight="650" fill="{FG}">{escape(language.name)}</text>'
            )

            # Recessed Liquid Glass Capillary Tube
            bar_h = 12.0
            by = cy - bar_h / 2.0
            parts.append(
                f'<rect x="{track_start:.1f}" y="{by:.1f}" width="{track_w:.1f}" height="{bar_h:.1f}" rx="6" '
                f'fill="#FFFFFF" fill-opacity="0.055" stroke="#FFFFFF" stroke-opacity="0.09" stroke-width="0.9"/>'
            )

            fill_w = max(12.0, track_w * (language.share / top_share))
            parts.append(
                f'<rect x="{track_start:.1f}" y="{by:.1f}" width="{fill_w:.1f}" height="{bar_h:.1f}" rx="6" '
                f'fill="url(#{prefix}-bar-{idx})" stroke="#FFFFFF" stroke-opacity="0.38" stroke-width="0.85"/>'
                f'<line x1="{track_start + 5:.1f}" y1="{by + 2.3:.1f}" x2="{track_start + fill_w - 5:.1f}" y2="{by + 2.3:.1f}" '
                f'stroke="#FFFFFF" stroke-opacity="0.45" stroke-width="1" stroke-linecap="round"/>'
            )

            parts.append(
                f'<text x="{width - inset:.1f}" y="{cy + 5:.1f}" text-anchor="end" class="mono" '
                f'font-size="14" font-weight="600" fill="{SECONDARY}">{language.share:.0%}</text>'
            )

    (directory / asset_name("linguagens", mobile)).write_text(svg_doc(width, height, "".join(parts)), encoding="utf-8")


def days_label(count: int) -> str:
    return f"{count} {'dia' if count == 1 else 'dias'}"


def volume(activity: Activity, mobile: bool, directory: Path) -> None:
    width, height = (640, 368) if mobile else (1000, 298)
    inset = 24 if mobile else 34
    header_h = 56 if mobile else 64
    prefix = "vlm" if mobile else "vl"

    parts = [
        glass_defs(prefix, glow1=("32%", "52%", MINT, 0.14), glow2=("85%", "30%", AZURE, 0.09)),
        glass_window_shell(prefix, width, height, radius=20),
        glass_card_header(
            prefix,
            width,
            inset,
            header_h,
            "activity",
            "VOLUME · 26 SEMANAS",
            "MAPA DE ATIVIDADE DIÁRIA",
            mobile=mobile,
        ),
    ]

    y_start = header_h + (22 if mobile else 26)
    pitch = 22.4 if mobile else 19.0
    square = 18.0 if mobile else 15.2
    opacities = (0.04, 0.24, 0.46, 0.70, 0.94)
    levels = (0, 1, 3, 6, 10)

    for index, count in enumerate(activity.calendar()):
        column, row = divmod(index, 7)
        tier = sum(count >= min_count for min_count in levels) - 1
        xx = inset + column * pitch
        yy = y_start + row * pitch
        if tier == 0:
            parts.append(
                f'<rect x="{xx:.1f}" y="{yy:.1f}" width="{square:.1f}" height="{square:.1f}" rx="4" '
                f'fill="#FFFFFF" fill-opacity="0.038" stroke="#FFFFFF" stroke-opacity="0.07" stroke-width="0.8"/>'
            )
        else:
            op = opacities[tier]
            parts.append(
                f'<rect x="{xx:.1f}" y="{yy:.1f}" width="{square:.1f}" height="{square:.1f}" rx="4" '
                f'fill="{MINT}" fill-opacity="{op:.2f}" stroke="url(#{prefix}-mint-rim)" stroke-width="0.9"/>'
            )

    if not mobile:
        leg_y = y_start + 7 * pitch + 18
        parts.append(
            f'<text x="{inset}" y="{leg_y:.1f}" class="mono" font-size="11" letter-spacing="0.06em" fill="{SUBTLE}">MENOS</text>'
        )
        lx = inset + 48.0
        for tier in range(5):
            if tier == 0:
                parts.append(
                    f'<rect x="{lx:.1f}" y="{leg_y - 9.5:.1f}" width="11" height="11" rx="2.8" '
                    f'fill="#FFFFFF" fill-opacity="0.04" stroke="#FFFFFF" stroke-opacity="0.08" stroke-width="0.8"/>'
                )
            else:
                parts.append(
                    f'<rect x="{lx:.1f}" y="{leg_y - 9.5:.1f}" width="11" height="11" rx="2.8" '
                    f'fill="{MINT}" fill-opacity="{opacities[tier]:.2f}" stroke="url(#{prefix}-mint-rim)" stroke-width="0.8"/>'
                )
            lx += 15.0
        parts.append(
            f'<text x="{lx + 4:.1f}" y="{leg_y:.1f}" class="mono" font-size="11" letter-spacing="0.06em" fill="{SUBTLE}">MAIS</text>'
        )

    current, longest, total = activity.summary()
    stats = (
        ("SEQUÊNCIA ATUAL", days_label(current)),
        ("MELHOR SEQUÊNCIA", days_label(longest)),
        ("VOLUME NO ANO", str(total)),
    )

    if mobile:
        pod_gap = 12.0
        pod_w = (width - 2 * inset - 2 * pod_gap) / 3.0
        pod_h = 80.0
        pod_y = height - pod_h - 20.0
        for idx, (label, value) in enumerate(stats):
            px = inset + idx * (pod_w + pod_gap)
            parts.append(glass_pill(prefix, px, pod_y, pod_w, pod_h, variant="neutral", rx=14.0))
            parts.append(
                f'<text x="{px + 14:.1f}" y="{pod_y + 25:.1f}" class="mono" font-size="11" font-weight="500" '
                f'letter-spacing="0.05em" fill="{MUTED}">{escape(label)}</text>'
                f'<text x="{px + 14:.1f}" y="{pod_y + 58:.1f}" class="sans" font-size="25" font-weight="750" '
                f'letter-spacing="-0.02em" fill="url(#{prefix}-wordmark)">{escape(value)}</text>'
            )
    else:
        grid_right_x = 560.0
        pod_w = width - inset - grid_right_x
        pod_h = 54.0
        pod_gap = 10.0
        for idx, (label, value) in enumerate(stats):
            py = y_start - 4.0 + idx * (pod_h + pod_gap)
            parts.append(glass_pill(prefix, grid_right_x, py, pod_w, pod_h, variant="neutral", rx=14.0))
            cy = py + pod_h / 2.0
            parts.append(
                f'<text x="{grid_right_x + 18:.1f}" y="{cy + 4.5:.1f}" class="mono" font-size="12" font-weight="500" '
                f'letter-spacing="0.07em" fill="{MUTED}">{escape(label)}</text>'
                f'<text x="{grid_right_x + pod_w - 18:.1f}" y="{cy + 8.5:.1f}" text-anchor="end" class="sans" '
                f'font-size="25" font-weight="750" letter-spacing="-0.02em" fill="url(#{prefix}-wordmark)">{escape(value)}</text>'
            )

    (directory / asset_name("volume", mobile)).write_text(svg_doc(width, height, "".join(parts)), encoding="utf-8")


def link_buttons(directory: Path) -> None:
    """Render the 4 Glisse Liquid Glass action link capsule buttons."""
    height = 38
    for idx, (filename, label, icon_name, accent, width) in enumerate(LINK_BUTTONS):
        prefix = f"lnk{idx}"
        parts = [
            glass_defs(prefix, glow1=("20%", "50%", accent, 0.20), glow2=("85%", "50%", "#FFFFFF", 0.06)),
            glass_window_shell(prefix, width, height, radius=19),
        ]
        cy = height / 2.0
        parts.append(
            f'<circle cx="20" cy="{cy:.1f}" r="11.5" fill="{accent}" fill-opacity="0.16" '
            f'stroke="url(#{prefix}-pill-rim)" stroke-width="0.85"/>'
        )
        parts.append(render_icon(icon_name, 13.0, cy - 7.0, 14.0, accent, stroke_width=2.3))
        parts.append(
            f'<text x="39" y="{cy + 4.8:.1f}" class="sans" font-size="13.5" font-weight="600" '
            f'letter-spacing="-0.01em" fill="{FG}">{escape(label)}</text>'
        )
        (directory / filename).write_text(svg_doc(width, height, "".join(parts)), encoding="utf-8")


def update_alt(readme: str, name: str, description: str) -> str:
    image = re.compile(rf'<img\b[^>]*\bsrc="(?:\./)?assets/stock-ticker/{name}\.(?:svg|webp)"[^>]*>')
    escaped = escape(description, quote=True)
    return image.sub(
        lambda match: re.sub(r'\balt="[^"]*"', lambda _: f'alt="{escaped}"', match[0], count=1),
        readme,
        count=1,
    )


def user_facing_readme(readme: str, activity: Activity) -> str:
    current, previous = activity.latest()
    price = f"{current * 0.30:.2f}".replace(".", ",")
    change_text = f"Há quatro semanas, o total em 30 dias era de {previous}."
    hero_alt = (
        f"$RAFAE. Gráfico de velas das últimas 26 semanas. Cotação visual de US$ {price} "
        f"para {current} contribuições nos últimos 30 dias. {change_text} "
        f"Dados até {activity.day:%d/%m/%Y}."
    )
    current_streak, longest, year = activity.summary()
    heatmap_alt = (
        "Mapa de contribuições das últimas 26 semanas. "
        f"Sequência atual de {days_label(current_streak)}, melhor sequência de {days_label(longest)} no período "
        f"e {year} contribuições no ano. Dados até {activity.day:%d/%m/%Y}."
    )
    profile_alt = (
        "Perfil de Rafael Arcanjo, desenvolvedor web e mobile de Recife, PE. "
        + ", ".join(profile_labels(activity.profile)) + "."
    )
    projects_alt = "Carteira de projetos. Commits na branch principal nos últimos 30 dias. " + "; ".join(
        f"{project.name}: {project.commits} commits e {project.stars} estrelas"
        if project.commits is not None else f"{project.name}: dados indisponíveis"
        for project in activity.projects
    ) + "."
    languages_alt = "Nenhuma linguagem detectada nos repositórios públicos."
    if activity.profile.languages:
        breakdown = ", ".join(
            f"{language.name} " + f"{language.share:.2%}".replace(".", ",")
            for language in activity.profile.languages
        )
        languages_alt = f"Linguagens nos repositórios públicos (sem forks). {breakdown}."
    for name, description in (
        ("painel", hero_alt),
        ("perfil", profile_alt),
        ("carteira", projects_alt),
        ("linguagens", languages_alt),
        ("volume", heatmap_alt),
    ):
        readme = update_alt(readme, name, description)
    return readme


def render(activity: Activity, avatar_uri: str, directory: Path) -> None:
    for mobile in (False, True):
        ticker(activity, avatar_uri, mobile, directory)
        profile_card(activity.profile, avatar_uri, mobile, directory)
        projects_card(activity.projects, mobile, directory)
        languages_card(activity.profile.languages, mobile, directory)
        volume(activity, mobile, directory)
    link_buttons(directory)


def current_time() -> datetime:
    try:
        tz = ZoneInfo(ZONA)
    except ZoneInfoNotFoundError:
        tz = timezone(timedelta(hours=-3))
    return datetime.now(tz)


def main() -> None:
    activity, avatar_uri = get_activity(current_time(), os.environ["GITHUB_TOKEN"])
    readme = ROOT / "README.md"
    updated_readme = user_facing_readme(readme.read_text(encoding="utf-8"), activity)
    with TemporaryDirectory(dir=OUT.parent) as temp:
        directory = Path(temp)
        render(activity, avatar_uri, directory)
        for asset in directory.iterdir():
            asset.replace(OUT / asset.name)
    readme.write_text(updated_readme, encoding="utf-8")
    print(f"Dados até {activity.day:%d/%m/%Y}. Contribuições em 30 dias: {activity.latest()[0]}.")


if __name__ == "__main__":
    main()
