"""One-off: rewrite the tracked tree from Calevate to WHYB Voice (docs/REBRAND-MAP.md).

Mechanical half of the rename, kept as a script so it can be re-applied to a newer base
instead of hand-merging two thousand files. Run from the repository root on a clean tree:

    python scripts/rebrand_apply.py            # the whole tree, once
    python scripts/rebrand_apply.py PATH ...   # only these, after merging newer work

What must survive with the old name is listed in KEEP (a value inside a file) and
KEEP_PATHS (a whole file that is a record of the past). Everything else changes.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

#: Records of what was true then, vendor mirrors, the rename map itself, and lockfiles that
#: are regenerated rather than edited.
KEEP_PATHS = re.compile(
    r"^(docs/evidence/|docs/vendor/|docs/research/|docs/rebrand/|docs/REBRAND-MAP\.md|"
    r"docs/BUILD-LOG\.md|docs/ux-audit/|docs/legal/comet-|docs/legal/phone-number-research|"
    r"own-loop-findings/|bolna-findings/|CHANGELOG\.md|incident_report\.md|"
    r"runbooks/call-loop-progress\.md|infra/cloudflare/legacy-hooks-worker\.js|scripts/rebrand_|uv\.lock|apps/voice-worker/uv\.lock|pnpm-lock\.yaml)"
)

#: Inputs to a key or a hash already stored (every password, invite, session and remembered
#: caller), outside names that did not change, and paths of records kept above.
KEEP = re.compile(
    r"calevate/(?:password-pepper|auth-code-key|auth-otp|auth-email-token|auth-session|"
    r"caller-memory-subject|platform-kek-id|engine-intake-kek-id|engine-callback-secret|"
    r"call-claim-numbers|call-claim|number-line-type|timing-equalisation)"
    r"|bb3agency/calevate[a-z-]*"
    r"|Agency[\\/]+calevate"
    r"|claude/calevate[a-z0-9-]*"
    r"|calevate-(?:call-recordings|db-backups|pip-uploads)"
    # Names our code finds its own things by at Plivo and Bolna.
    r"|calevate-(?:calls|hold|placed|<(?:tenant|client) id>|\{tenant)"
    r"|outpero-vs-calevate-[0-9-]*"
    # Spellings older payments, receivers and databases still use (rename_compatibility_test).
    r"|calevate_(?:tenant_id|pack_id|app)\b|\"calevate_\"|\"X-Calevate-\"|x-calevate-\{|Calevate-Version"
    r"|current_database\(\) = 'calevate'"
    r"|that Calevate will ask me to accept"
    r"|X-Calevate-(?:Signature|Timestamp|Event|Delivery)|pg_has_role\('whyb_app', 'calevate_app'"
    r"|calevate_call_id|\"Calevate call\"|-t calevate\.(?:alert|backup)"
    r"|(?:docs/research/[^`\n]*?/)Calevate[^`\n/]*"
    r"|project calevate-prod"
    # The founder's own words, quoted.
    r"|(?:stopped by|all across) calevate"
    r"|Project name here: `calevate`"
    r"|project\n`calevate` so the new code"
)

DECISION = re.compile(r"\| [~*]*D-\d")

RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"calevate\.voice@gmail\.com"), "support@whybvoice.com"),
    (re.compile(r"calevate\.tech", re.I), "whybvoice.com"),
    (re.compile(r"calevate\\\.tech", re.I), r"whybvoice\\.com"),
    # MinIO refuses a root password under eight characters, so the short form cannot follow.
    (re.compile(r"calevate123"), "whybvoice123"),
    (re.compile(r"why-calevate"), "why-whyb-voice"),
    # Shouted prose, as against a SHOUTED_NAME.
    (re.compile(r"(?<![A-Za-z0-9_$@/])CALEVATE(?![A-Z0-9_/-])"), "WHYB VOICE"),
    (re.compile(r"CALEVATE"), "WHYB"),
    # Headers, user agents and CamelCase names: a name a machine reads takes no space.
    (re.compile(r"(?<=[A-Za-z0-9_]-)Calevate(?=-)"), "Whyb"),
    (re.compile(r"Calevate(?=-[A-Z])|Calevate(?=/[0-9])|Calevate(?=[A-Z0-9_])"), "Whyb"),
    (re.compile(r"(?<![\\][nrt])(?<=[a-z0-9_])Calevate(?=[A-Z]|\b)"), "Whyb"),
    (re.compile(r"Calevate"), "WHYB Voice"),
    (re.compile(r"calevate"), "whyb"),
]


def rename_text(text: str) -> str:
    kept: list[str] = []

    def hide(match: re.Match[str]) -> str:
        kept.append(match.group(0))
        return f"\x00{len(kept) - 1}\x00"

    text = KEEP.sub(hide, text)
    for pattern, replacement in RULES:
        text = pattern.sub(replacement, text)
    return re.sub(r"\x00(\d+)\x00", lambda m: kept[int(m.group(1))], text)


def tracked() -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], check=True, capture_output=True).stdout
    return [p for p in out.decode("utf-8").split("\x00") if p]


def main() -> None:
    changed = moved = 0
    for name in sys.argv[1:] or tracked():
        if KEEP_PATHS.match(name):
            continue
        path = Path(name)
        raw = path.read_bytes()
        if b"\x00" not in raw:
            old = raw.decode("utf-8")
            if name == "docs/ROADMAP.md":
                # A decision row records what was decided then, in the words of then.
                lines = old.split("\n")
                new = "\n".join(x if DECISION.match(x) else rename_text(x) for x in lines)
            else:
                new = rename_text(old)
            if new != old:
                path.write_bytes(new.encode("utf-8"))
                changed += 1
        target = name.replace("why-calevate", "why-whyb-voice").replace("calevate", "whyb")
        if target != name:
            Path(target).parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(["git", "mv", name, target], check=True)
            moved += 1
    print(f"{changed} files rewritten, {moved} files moved")


if __name__ == "__main__":
    main()
