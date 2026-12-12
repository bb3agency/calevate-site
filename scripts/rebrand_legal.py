"""One-off: append the D-1127 revision to every legal document, in both mirrors.

The content hashes are pasted by hand afterwards from `pnpm -C apps/web legal:hashes`.
"""

from __future__ import annotations

import re
from pathlib import Path

MATERIAL = (
    "D-1127: the product and the supplier are named WHYB Voice, and every contact address is "
    "the one mailbox on the new domain. MATERIAL: who the client contracts with, and how to "
    "reach them, are named differently."
)
MINOR = (
    "D-1127: the product and the supplier are named WHYB Voice, with the one mailbox on the "
    "new domain. NOT MATERIAL: {why}"
)
DOCS = {
    "privacy": (True, ""),
    "terms": (True, ""),
    "acceptable-use": (True, ""),
    "dpa": (True, ""),
    "subprocessors": (False, "no company receives data it did not receive before."),
    "refunds": (False, "no term about money changes."),
    "grievance": (False, "the same officer answers, at a new address."),
    "cookies": (False, "the same cookies and stored items, under new names."),
}


def wrap(words: str, width: int) -> list[str]:
    lines, line = [], ""
    for word in words.split():
        if line and len(line) + len(word) + 1 > width:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    return [*lines, line]


def main() -> None:
    py, ts = Path("apps/api/legal/catalogue.py"), Path("apps/web/src/lib/legal/versions.ts")
    a = py.read_bytes().decode("utf-8").replace("\r\n", "\n")
    b = ts.read_bytes().decode("utf-8").replace("\r\n", "\n")
    for slug, (material, why) in DOCS.items():
        note = MATERIAL if material else MINOR.format(why=why)
        start = a.index(f'slug="{slug}"')
        end = a.index("        effective_date=", start)
        block = a[start:end]
        last = max(int(n) for n in re.findall(r'Revision\(\s*"(\d+)"', block))
        lines = wrap(note, 78)
        body = "\n".join(
            f'                "{x}{" " if i < len(lines) - 1 else ""}"' for i, x in enumerate(lines)
        )
        assert block.endswith("            ),\n        ),\n"), slug
        block = block[: -len("        ),\n")] + (
            f'            Revision(\n                "{last + 1}",\n                {material},\n'
            f"{body},\n            ),\n        ),\n"
        )
        a = a[:start] + block + a[end:]

        key = f'"{slug}"' if "-" in slug else slug
        at = re.search(rf"^  {re.escape(key)}: \{{", b, re.M)
        assert at, slug
        stop = b.index("    ],\n    effectiveDate", at.start())
        comment = "\n".join(f"      // {x}" for x in wrap(note, 88))
        b = (
            b[:stop]
            + (
                f'{comment}\n      {{\n        revision: "{last + 1}",\n'
                f"        material: {str(material).lower()},\n"
                f'        contentHash: "sha256:TODO-{slug}",\n      }},\n'
            )
            + b[stop:]
        )
    py.write_bytes(a.encode("utf-8"))
    ts.write_bytes(b.encode("utf-8"))


if __name__ == "__main__":
    main()
