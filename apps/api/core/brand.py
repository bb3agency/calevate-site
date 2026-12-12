"""The brand, in the one form an email client can read.

`apps/web/src/app/globals.css` is where these values live for every SCREEN, and no screen
hardcodes a hex. An email cannot read that file — it has no stylesheet, no cascade worth
relying on, and no build step — so the values are restated here, once, with the CSS
custom property each one mirrors named beside it. `tests/brand_tokens_test.py` reads both
files and fails if they drift, which is what keeps this from becoming the second palette.

**WHY NOT NILO.** The product's typeface is Nilo, a local font served by `next/font/local`.
Email clients do not load `@font-face` reliably (Gmail's web client strips it outright),
so the mail uses a system stack chosen to sit in the same place: a neutral geometric
grotesque, no serifs, no personality that fights the wordmark. A webfont link that
silently fails is worse than choosing the fallback deliberately.
"""

from __future__ import annotations

from typing import Final

from apps.api.core.console_links import DOMAIN as _DOMAIN

#: Mirrors `--brand` — the resting green.
BRAND: Final = "#1f8a4c"
#: Mirrors `--brand-strong` — the primary button.
BRAND_STRONG: Final = "#14683a"
#: Mirrors `--brand-soft` — the tint behind icon medallions and callouts.
BRAND_SOFT: Final = "#e5f1e0"
#: Mirrors `--app` — the page behind the cards.
APP: Final = "#f9f3e4"
#: Mirrors `--surface` — the card itself.
SURFACE: Final = "#fffcf4"
#: Mirrors `--line` — hairline borders.
LINE: Final = "#e6dbc2"
#: Mirrors `--text`, `--text-muted`, `--text-faint`. All three carry small text on the
#: web and are held to WCAG 1.4.3 AA against `--surface`; the same holds in mail, where
#: the card behind it is the same `SURFACE`.
TEXT: Final = "#1e2b3c"
TEXT_MUTED: Final = "#4d4a45"
TEXT_FAINT: Final = "#655f56"
#: Mirror `--danger`, `--danger-soft`, `--danger-line`: the state that needs action now.
DANGER: Final = "#a81e32"
DANGER_SOFT: Final = "#fbe9e6"
DANGER_LINE: Final = "#f0c3bd"
#: Mirror `--warn`, `--warn-soft`, `--warn-line`: a caution worth reading, not an outage.
WARN: Final = "#86500a"
WARN_SOFT: Final = "#fbf0d4"
WARN_LINE: Final = "#ecd59c"

#: The body stack. `-apple-system` and `BlinkMacSystemFont` resolve to SF/Segoe on the
#: two clients that render most of our mail; `Helvetica Neue` and `Arial` cover the rest
#: without reaching for a serif, which is what a bare `sans-serif` gets on some Windows
#: configurations.
FONT_STACK: Final = (
    "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, "
    "'Helvetica Neue', Helvetica, Arial, sans-serif"
)
#: For codes, tokens and anything a person retypes. Same reasoning as the console's
#: JetBrains Mono: the glyphs that collide (0/O, 1/l/I) must not.
FONT_MONO: Final = "ui-monospace, SFMono-Regular, Menlo, Consolas, 'Liberation Mono', monospace"

# --- The name, the domain and the company, ONE place each (D-933, docs/REBRAND-MAP.md) ---
#
# Every email names the product and links to its hosts through these, never through a
# literal: `tests/email_brand_guard_test.py` refuses "WHYB Voice" or "whybvoice.com" written
# into an email module, so a rename is these lines and `console_links.DOMAIN`.

#: The product name, as every email prints it.
PRODUCT: Final = "WHYB Voice"
#: The name a machine matches on, such as a mailbox filter reading an alarm's subject.
SLUG: Final = "whyb"
#: The name as a voice must be given it. A text-to-speech model reads "WHYB" as one word;
#: the founder says it letter by letter (12 Dec 2026).
SPOKEN_PRODUCT: Final = "W H Y B Voice"
#: The one-line description under the name in an email footer.
TAGLINE: Final = "We Help Your Business."
#: The registrable domain, defined in `core/console_links` with the hosts under it.
DOMAIN: Final = _DOMAIN
#: The logo an email header shows (served by the web app from `apps/web/public/brand/`).
#: Absolute, because a mail client has no base URL to resolve a relative one against.
LOGO_URL: Final = f"https://app.{DOMAIN}/brand/whyb-full-logo-without-tagline.png"

#: MIRROR `LEGAL_ENTITY_NAME` and `REGISTERED_ADDRESS` in
#: `apps/web/src/lib/legal/placeholders.ts`, the values the legal pages publish, so an email
#: footer and the Terms name the same supplier in the same words. `tests/brand_tokens_test.py`
#: reads both files and fails when they differ. City level only, never a street (4 Sep 2026).
LEGAL_ENTITY_NAME: Final = "WHYB Voice"
REGISTERED_ADDRESS: Final = "Guntur, Andhra Pradesh, India"

__all__ = [
    "APP",
    "BRAND",
    "BRAND_SOFT",
    "BRAND_STRONG",
    "DANGER",
    "DANGER_LINE",
    "DANGER_SOFT",
    "DOMAIN",
    "FONT_MONO",
    "FONT_STACK",
    "LEGAL_ENTITY_NAME",
    "LINE",
    "LOGO_URL",
    "PRODUCT",
    "REGISTERED_ADDRESS",
    "SLUG",
    "SPOKEN_PRODUCT",
    "SURFACE",
    "TAGLINE",
    "TEXT",
    "TEXT_FAINT",
    "TEXT_MUTED",
    "WARN",
    "WARN_LINE",
    "WARN_SOFT",
]
