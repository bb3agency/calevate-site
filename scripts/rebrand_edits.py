"""One-off: the edits the renamer cannot make, because each needs a decision (D-1127).

Run once, straight after `rebrand_apply.py` and the formatter. Each replacement must match
exactly once, so a moved base fails loudly instead of skipping an edit.
"""

from __future__ import annotations

import re
from pathlib import Path


def edit(path: str, *pairs: tuple[str, str]) -> None:
    file = Path(path)
    text = file.read_bytes().decode("utf-8").replace("\r\n", "\n")
    for old, new in pairs:
        if text.count(old) != 1:
            raise SystemExit(f"{path}: {text.count(old)} matches for {old[:70]!r}")
        text = text.replace(old, new)
    file.write_bytes(text.encode("utf-8"))


def swap(pattern: str, new: str, *paths: str) -> None:
    for path in paths:
        file = Path(path)
        text = file.read_bytes().decode("utf-8").replace("\r\n", "\n")
        out, n = re.subn(pattern, new, text)
        if not n:
            raise SystemExit(f"{path}: nothing matches {pattern!r}")
        file.write_bytes(out.encode("utf-8"))


# --- the tagline ---------------------------------------------------------------------
edit(
    "apps/api/core/brand.py",
    (
        'TAGLINE: Final = "AI voice agents for Indian businesses."',
        'TAGLINE: Final = "We Help Your Business."',
    ),
)
swap(
    "WHYB Voice — AI voice calling agents",
    "WHYB Voice — We Help Your Business",
    "apps/web/src/components/brand.tsx",
    "apps/web/tests/brand.test.tsx",
)
edit(
    "apps/web/src/components/brand.tsx",
    (
        """/**
 * The WHYB Voice logo, in the three forms the founder supplied — and ONE definition of each.
""",
        """/**
 * The WHYB Voice logo, in three forms — and ONE definition of each.
 *
 * THE WORDMARK AND LOCKUP ARE PLACEHOLDERS (D-1127): the mark with the name set in Nilo, on
 * the canvases the previous artwork used, so the founder's artwork drops in with no layout
 * change. Replace the two `whyb-full-logo-*` masters and run
 * `scripts/generate_brand_assets.py`.
""",
    ),
    (
        """ * Measured from the masters rather than guessed, and RE-MEASURED when the founder
 * replaced the two lockups on 5 Sep 2026 — these numbers describe the artwork that is
 * actually in the repository, so they are re-taken whenever it changes rather than
 * carried forward:
 *
 *   - wordmark master (without tagline), 2171x724: ink rows 140..536 — 397px, 54.8% of
 *     the height — and cols 88..2106.
 *   - lockup master (with tagline), 2172x724: ink rows 143..544 — 402px, 55.5% — and
 *     cols 87..2095.
""",
        """ * Measured from the masters, and re-measured whenever the artwork changes:
 *
 *   - wordmark master (without tagline), 2171x724: ink rows 162..561 — 400px, 55% of the
 *     height — and cols 88..2094.
 *   - lockup master (with tagline), 2172x724: the same.
""",
    ),
    ("THE TWO LOCKUPS ARE NOT THE SAME CANVAS.", "The two lockups are not the same canvas."),
    (' * Mark + "whyb". Replaces', " * Mark + the name. Replaces"),
    ('/** Mark + "whyb" + the tagline.', "/** Mark + the name + the tagline."),
)

# --- words nobody may take or use as a password: the new name AND the old one ----------
edit(
    "apps/api/authn/policy.py",
    (
        'SERVICE_WORDS: Final[frozenset[str]] = frozenset({"whyb", "whybvoice.com"})',
        """#: The product was called Calevate until D-1127, so people still try that name too.
SERVICE_WORDS: Final[frozenset[str]] = frozenset(
    {"whyb", "whybvoice", "whyb voice", "whyb-voice", "whybvoice.com", "calevate", "calevate.tech"}
)""",
    ),
)
edit(
    "scripts/seed.py",
    (
        '    "whyb",\n',
        '    "whyb",\n    "whybvoice",\n    "whyb-voice",\n    # The name until D-1127: an account holding it could pass for us.\n    "calevate",\n',
    ),
)

# --- wording stored rows point at: a new version, never an edit in place ---------------
edit(
    "apps/api/legal/statements.py",
    ("I understand that WHYB Voice will ask me", "I understand that Calevate will ask me"),
    (
        "and must still be producible years later, which is the whole reason this module exists.\n",
        "and must still be producible years later, which is the whole reason this module exists. It\n"
        "keeps the product's earlier name (D-1127) for the same reason.\n",
    ),
)
edit(
    "apps/api/compliance/whatsapp_optin.py",
    (
        '''# alerts it agreed to are the same kind, so it stays a valid opt-in.
ALERT_NOTICE_VERSION = "whatsapp-alerts-v2"''',
        '''# alerts it agreed to are the same kind, so it stays a valid opt-in.
# v3 (D-1127): the product's new name. v1 and v2 rows named it Calevate.
ALERT_NOTICE_VERSION = "whatsapp-alerts-v3"''',
    ),
)
edit(
    "apps/api/compliance/outbound_pledge.py",
    ("PLEDGE_VERSION: Final = 2\n", "PLEDGE_VERSION: Final = 3\n"),
    (
        "VERSIONED, AND A NEW VERSION RE-OPENS THE GATE.",
        "VERSION 3 is version 2 under the product's new name (D-1127).\n\n"
        "VERSIONED, AND A NEW VERSION RE-OPENS THE GATE.",
    ),
)
edit(
    "apps/api/compliance/autodialer.py",
    (
        "#: Version 1 had the client swear it had declared the numbers itself; see the module note.\n"
        "DECLARATION_VERSION: Final = 2\n",
        "#: Version 1 had the client swear it had declared the numbers itself; see the module note.\n"
        "#: Version 3 is version 2 under the product's new name (D-1127).\n"
        "DECLARATION_VERSION: Final = 3\n",
    ),
)

# --- spoken: letter by letter, or a voice reads WHYB as a word --------------------------
edit(
    "apps/api/core/brand.py",
    (
        "#: The one-line description under the name in an email footer.\n",
        '#: The name as a voice must be given it. A text-to-speech model reads "WHYB" as one word;\n'
        "#: the founder says it letter by letter (12 Dec 2026).\n"
        'SPOKEN_PRODUCT: Final = "W H Y B Voice"\n'
        "#: The one-line description under the name in an email footer.\n",
    ),
    ('    "REGISTERED_ADDRESS",\n', '    "REGISTERED_ADDRESS",\n    "SPOKEN_PRODUCT",\n'),
)
edit(
    "apps/api/engine/own_stack.py",
    (
        'greeting.replace("{business}", "WHYB Voice")',
        'greeting.replace("{business}", SPOKEN_PRODUCT)',
    ),
)
edit(
    "apps/api/campaigns/platform_line_answer.py",
    (
        """_SCRIPT: Final = (
    "You answer a phone number that only places automated test calls for businesses trying "
    "WHYB Voice. Nobody""",
        """_SCRIPT: Final = (
    "You answer a phone number that only places automated test calls for businesses trying "
    f"{SPOKEN_PRODUCT}. Nobody""",
    ),
)
swap(
    "for businesses trying WHYB Voice, so no one",
    "for businesses trying W H Y B Voice, so no one",
    "packages/shared/src/whyb_shared/spoken_lines.json",
)

# --- references people quote: invoice serials (16 characters at most) and receipts ------
for path in (
    "apps/api/billing/invoice.py",
    "apps/api/billing/routes.py",
    "apps/web/src/lib/api/invoice.ts",
    "apps/web/tests/a11y.test.tsx",
    "apps/web/tests/adminInvoice.test.tsx",
    "apps/web/tests/billingDocuments.test.tsx",
    "apps/web/tests/billingShortCopy.test.tsx",
    "apps/web/tests/billingViews.test.tsx",
    "apps/web/tests/clientInvoice.test.tsx",
    "apps/web/tests/credits.test.tsx",
    "docs/DATA-MODEL.md",
    "tests/breach_notification_test.py",
    "tests/invoice_gst_test.py",
    "tests/invoice_test.py",
    "tests/response_shape_test.py",
):
    swap(r"\bCAL(?=[-{`]|\d)", "WHV", path)
for path in (
    "apps/api/billing/auto_recharge.py",
    "apps/api/billing/payments.py",
    "apps/api/billing/platform_fee_routes.py",
    "apps/api/compliance/kyc_providers/cashfree.py",
    "apps/web/tests/a11y.test.tsx",
    "apps/web/tests/topup.test.tsx",
    "tests/kyc_and_gate_edges_test.py",
    "tests/kyc_two_paths_test.py",
    "tests/payment_order_test.py",
    "tests/razorpay_api_adapter_test.py",
    "tests/razorpay_payments_e2e_test.py",
):
    swap(r"\bclv", "whv", path)

# --- the supplier's identity: what is true about the certificate today -------------------
PUBLISHED = re.compile(
    r'"PUBLISHED ADDRESS: currently a Gmail mailbox.*?Change both together or a reply goes nowhere again\.",',
    re.S,
)
file = Path("apps/web/src/lib/legal/placeholders.ts")
text = file.read_bytes().decode("utf-8").replace("\r\n", "\n")
text, n = PUBLISHED.subn(
    '"The founder\'s decision, 12 Dec 2026 (D-1127): one mailbox for every published " +\n'
    '      "contact, forwarded to the mailbox the founder reads. `notifications_reply_to` " +\n'
    '      "carries the same address, so a reply reaches it too. Change them together.",',
    text,
)
assert n == 4, n
file.write_bytes(text.encode("utf-8"))
edit(
    "apps/web/src/lib/legal/placeholders.ts",
    (
        """      "PRIMARY SOURCE — the Udyam Registration Certificate, printed from " +
      "udyamregistration.gov.in on 25 Aug 2026 and read by the founder, which carries " +
      "the enterprise name WHYB VOICE. Rendered here in the case the prose uses.",
""",
        """      "The founder's decision, 12 Dec 2026 (D-1127). THE CERTIFICATE STILL CARRIES THE " +
      "EARLIER NAME, CALEVATE (printed from udyamregistration.gov.in on 25 Aug 2026), " +
      "until the registration is updated, which is why `ENTITY_REGISTRATION_CONFIRMED` " +
      "below is false and a deploy build refuses.",
""",
    ),
    (
        "export const PENDING_LEGAL_REVIEW = false;\n",
        """export const PENDING_LEGAL_REVIEW = false;

/**
 * Does the Udyam certificate show the enterprise name and number the documents publish?
 *
 * The documents identify the supplier by that name AND that number, so publishing them while
 * the register says something else names a supplier that does not exist. Turn it to `true`
 * only with the updated certificate in hand, after checking `LEGAL_ENTITY_NAME`,
 * `ENTITY_REGISTRATION_NUMBER` and `REGISTERED_ADDRESS` against it. `next.config.ts` refuses
 * a deploy build while it is false.
 */
export const ENTITY_REGISTRATION_CONFIRMED = false;
""",
    ),
)

edit(
    "apps/web/next.config.ts",
    (
        'import packageJson from "./package.json";\n',
        'import packageJson from "./package.json";\nimport { ENTITY_REGISTRATION_CONFIRMED } from "./src/lib/legal/placeholders";\n',
    ),
    (
        """if (DEPLOY_BUILD) {
  const missing""",
        """if (DEPLOY_BUILD) {
  if (!ENTITY_REGISTRATION_CONFIRMED) {
    throw new Error(
      "This is a deploy build and ENTITY_REGISTRATION_CONFIRMED is false " +
        "(src/lib/legal/placeholders.ts): the legal pages would name an enterprise the Udyam " +
        "certificate does not show. Check the updated certificate, correct the values beside " +
        "it, set it to true and rebuild (docs/rebrand/MANUAL-TASKS.md A4).",
    );
  }
  const missing""",
    ),
)
for path, after in (
    ("apps/api/engine/own_stack.py", "from apps.api.core.errors import ProblemError\n"),
    (
        "apps/api/campaigns/platform_line_answer.py",
        "from apps.api.core.errors import ProblemError\n",
    ),
):
    edit(path, (after, "from apps.api.core.brand import SPOKEN_PRODUCT\n" + after))
