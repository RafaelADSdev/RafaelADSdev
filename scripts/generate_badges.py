"""Generate self-hosted Glisse Liquid Glass SVG capsule badges for README tech stacks."""

from html import escape
from pathlib import Path

from liquid_glass_icons import FG, base_style, glass_defs, glass_window_shell, render_icon

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "assets" / "badges"

# (slug_filename, label, icon_key, accent_color)
BADGES: tuple[tuple[str, str, str, str], ...] = (
    # Mobile main row
    ("ios", "iOS", "apple", "#F5F7FA"),
    ("android", "Android", "android", "#3DDC84"),
    ("react-native", "React Native", "react", "#61DAFB"),
    ("expo", "Expo", "expo", "#F1F5F9"),
    # Web
    ("typescript", "TypeScript", "typescript", "#3178C6"),
    ("javascript", "JavaScript", "javascript", "#FACC15"),
    ("html5", "HTML5", "html5", "#F97316"),
    ("css", "CSS", "css", "#A855F7"),
    ("react", "React", "react", "#61DAFB"),
    ("nextjs", "Next.js", "nextdotjs", "#F8FAFC"),
    ("astro", "Astro", "astro", "#FF7E33"),
    ("tailwindcss", "Tailwind CSS", "tailwindcss", "#38BDF8"),
    ("threejs", "Three.js", "threedotjs", "#F8FAFC"),
    ("lucide", "Lucide", "lucide", "#FB7185"),
    ("recharts", "Recharts", "recharts", "#22D3EE"),
    ("tiptap", "Tiptap", "tiptap", "#E2E8F0"),
    ("yjs", "Yjs", "yjs", "#F59E0B"),
    # Mobile details
    ("kotlin", "Kotlin", "kotlin", "#A855F7"),
    ("expo-router", "Expo Router", "expo", "#E2E8F0"),
    ("reanimated", "React Native Reanimated", "react", "#7DD3FC"),
    # Back-end & data
    ("nodejs", "Node.js", "nodedotjs", "#4ADE80"),
    ("rust", "Rust", "rust", "#FB923C"),
    ("supabase", "Supabase", "supabase", "#3ECF8E"),
    ("postgresql", "PostgreSQL", "postgresql", "#93C5FD"),
    ("prisma", "Prisma", "prisma", "#C4B5FD"),
    ("sqlite", "SQLite", "sqlite", "#38BDF8"),
    ("zod", "Zod", "zod", "#60A5FA"),
    ("dbeaver", "DBeaver", "dbeaver", "#FCD34D"),
    ("indexeddb", "IndexedDB", "indexeddb", "#93C5FD"),
    # Integrations & content
    ("bitrix24", "Bitrix24", "bitrix24", "#38BDF8"),
    ("n8n", "n8n", "n8n", "#FB7185"),
    ("sanity", "Sanity", "sanity", "#F97316"),
    ("whatsapp", "WhatsApp Cloud API", "whatsapp", "#30D158"),
    # Testing & delivery
    ("vitest", "Vitest", "vitest", "#A3E635"),
    ("playwright", "Playwright", "playwright", "#4ADE80"),
    ("biome", "Biome", "biome", "#60A5FA"),
    ("prettier", "Prettier", "prettier", "#FBBF24"),
    ("esbuild", "esbuild", "esbuild", "#FACC15"),
    ("npm", "npm", "npm", "#EF4444"),
    ("git", "Git", "git", "#F97316"),
    ("github-actions", "GitHub Actions", "githubactions", "#60A5FA"),
    ("vercel", "Vercel", "vercel", "#F8FAFC"),
)


def estimate_text_width(label: str) -> float:
    narrow = set("iIlj1.,'·!|tf ")
    wide = set("MWm@%GOQCDRUw")
    total = 0.0
    for ch in label:
        if ch in narrow:
            total += 4.3
        elif ch in wide:
            total += 8.7
        elif ch.isupper():
            total += 7.8
        else:
            total += 6.85
    return total


def make_badge(idx: int, slug: str, label: str, icon_key: str, accent: str) -> None:
    height = 30
    width = round(40 + estimate_text_width(label) + 14)
    prefix = f"bd{idx}"
    cy = height / 2.0

    parts = [
        glass_defs(prefix, glow1=("18%", "50%", accent, 0.24), glow2=("85%", "50%", "#FFFFFF", 0.06)),
        glass_window_shell(prefix, width, height, radius=15),
        f'<circle cx="17" cy="{cy:.1f}" r="10.2" fill="{accent}" fill-opacity="0.16" '
        f'stroke="url(#{prefix}-pill-rim)" stroke-width="0.85"/>',
        render_icon(icon_key, 10.2, cy - 6.8, 13.6, accent, stroke_width=2.25),
        f'<text x="33.5" y="{cy + 4.3:.1f}" class="sans" font-size="12.5" font-weight="580" '
        f'letter-spacing="-0.01em" fill="{FG}">{escape(label)}</text>',
    ]
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" fill="none">'
        f"{base_style()}{''.join(parts)}</svg>\n"
    )
    (OUT / f"{slug}.svg").write_text(svg, encoding="utf-8")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for idx, (slug, label, icon_key, accent) in enumerate(BADGES):
        make_badge(idx, slug, label, icon_key, accent)
    print(f"Generated {len(BADGES)} Liquid Glass badges in {OUT}")


if __name__ == "__main__":
    main()
