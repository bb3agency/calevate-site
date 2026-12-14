# ruff: noqa: E501
"""The WHYB Voice logo set, as vector files. Letters are outlined from Nilo (SIL OFL 1.1).

uv run --with fonttools python docs/design/whyb-logo/build.py apps/web/src/fonts <output folder>
"""

import pathlib
import sys

from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont

FONTS, OUT = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
OUT.mkdir(parents=True, exist_ok=True)
DEEP, GREEN, BRIGHT, PALE = "#00603B", "#1FAE63", "#37D67A", "#6FE3A1"
INK, MUTED, NIGHT, PAPER, MIST = "#0B0F0D", "#4A524D", "#06130D", "#FFFFFF", "#B9C4BD"


class Face:
    def __init__(self, name):
        self.font = TTFont(FONTS / name)
        self.glyphs, self.cmap = self.font.getGlyphSet(), self.font.getBestCmap()
        box = BoundsPen(self.glyphs)
        self.glyphs[self.cmap[ord("H")]].draw(box)
        self.cap = box.bounds[3]

    def line(self, text, x, base, cap, track=0.0):
        """(path, left ink, right ink) of `text`, `cap` px tall."""
        k, left, right = cap / self.cap, None, x
        pen = SVGPathPen(self.glyphs, ntos=lambda v: f"{v:.2f}".rstrip("0").rstrip("."))
        for ch in text:
            glyph = self.glyphs[self.cmap[ord(ch)]]
            glyph.draw(TransformPen(pen, (k, 0, 0, -k, x, base)))
            box = BoundsPen(self.glyphs)
            glyph.draw(box)
            if box.bounds:
                left = x + box.bounds[0] * k if left is None else left
                right = x + box.bounds[2] * k
            x += glyph.width * k + track * cap
        return pen.getCommands(), left, right


BOLD, PLAIN = Face("Nilo-SemiBold.otf"), Face("Nilo-Regular.otf")

# The symbol fills 0..920 by 0..780: a caller, and the agent in front answering aloud.
CALLER = "M250 0H480A250 250 0 0 1 728 220H550A260 260 0 0 0 290 480V550H0V250A250 250 0 0 1 250 0z"
AGENT = (
    "M570 280H690A230 230 0 0 1 920 510V780H570A220 220 0 0 1 350 560V500A220 220 0 0 1 570 280z"
)
WIDE, TALL = 920, 780


def bar(x, w, h, y=530):
    return f"M{x - w / 2} {y - h / 2 + w / 2}a{w / 2} {w / 2} 0 0 1 {w} 0v{h - w}a{w / 2} {w / 2} 0 0 1 {-w} 0z"


BARS = bar(526, 72, 110) + bar(640, 72, 270) + bar(754, 72, 180)
#: Under 48 px the three bars close up, so the small symbol speaks with two thicker ones.
SMALL_BARS = bar(572, 104, 190) + bar(722, 104, 330)


def symbol(caller, agent, small=False):
    """The bars are holes, so whatever is behind shows through them."""
    voice = SMALL_BARS if small else BARS
    return (
        f'<path fill="{caller}" d="{CALLER}"/>'
        f'<path fill="{agent}" fill-rule="evenodd" d="{AGENT}{voice}"/>'
    )


def svg(w, h, body):
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
        f'viewBox="0 0 {w} {h}">{body}</svg>\n'
    )


def lockup(tagline, caller, agent, ink, muted):
    """3:1, the margins of the Calevate files: ink from 88 to 2084."""
    high = 372
    k = high / TALL
    top = (724 - high) / 2
    begin, end = 88 + WIDE * k + 66, 2084
    cap = 100.0
    for _ in range(6):  # the size at which the name fills the width
        _, left, right = BOLD.line("WHYB", 0, 0, cap, 0.0)
        gap = cap * 0.30
        _, a, b = PLAIN.line("Voice", 0, 0, cap)
        cap *= (end - begin) / ((right - left) + gap + (b - a))
    _, left, _ = BOLD.line("WHYB", 0, 0, cap)
    words = 62  # cap height of the tagline
    space = 74
    block = cap + (space + words if tagline else 0)
    base = 362 - block / 2 + cap
    name, _, right = BOLD.line("WHYB", begin - left, base, cap)
    _, a, _ = PLAIN.line("Voice", 0, 0, cap)
    voice, _, _ = PLAIN.line("Voice", right + cap * 0.30 - a, base, cap)
    body = (
        f'<g transform="translate(88 {top:.1f}) scale({k:.5f})">{symbol(caller, agent)}</g>'
        f'<path fill="{ink}" d="{name}{voice}"/>'
    )
    if tagline:
        _, left, _ = PLAIN.line("We Help Your Business", 0, 0, words)
        text, _, _ = PLAIN.line(
            "We Help Your Business", begin - left, base + space + words, words, 0.02
        )
        body += f'<path fill="{muted}" d="{text}"/>'
    return svg(2172, 724, body)


def icon(caller, agent, width, ground=None, small=False, radius=0):
    k = width / WIDE
    x, y = (1024 - width) / 2, (1024 - TALL * k) / 2
    tile = f'<rect width="1024" height="1024" rx="{radius}" fill="{ground}"/>' if ground else ""
    return svg(
        1024,
        1024,
        f'{tile}<g transform="translate({x:.1f} {y:.1f}) scale({k:.5f})">'
        f"{symbol(caller, agent, small)}</g>",
    )


FILES = {
    "whyb-full-logo-with-tagline": lockup(True, DEEP, GREEN, INK, MUTED),
    "whyb-full-logo-without-tagline": lockup(False, DEEP, GREEN, INK, MUTED),
    "whyb-full-logo-with-tagline-on-dark": lockup(True, PAPER, BRIGHT, PAPER, MIST),
    "whyb-full-logo-without-tagline-on-dark": lockup(False, PAPER, BRIGHT, PAPER, MIST),
    "whyb-full-logo-with-tagline-black": lockup(True, "#000", "#000", "#000", "#000"),
    "whyb-full-logo-with-tagline-white": lockup(True, "#FFF", "#FFF", "#FFF", "#FFF"),
    "whyb-icon-logo-no-text": icon(DEEP, GREEN, 984),
    "whyb-icon-logo-no-text-on-dark": icon(PAPER, BRIGHT, 984),
    "whyb-icon-small-sizes": icon(DEEP, GREEN, 984, small=True),
    "whyb-app-icon-square": icon(PAPER, PALE, 640, ground=DEEP),
    "whyb-app-icon-small-sizes": icon(PAPER, PALE, 720, ground=DEEP, small=True),
}
for name, body in FILES.items():
    (OUT / f"{name}.svg").write_text(body, encoding="utf-8")
print(len(FILES), "files")
