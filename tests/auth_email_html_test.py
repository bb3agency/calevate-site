"""The branded half of every auth email — and the properties that make it safe to send.

WHY THIS EXISTS. These mails arrive before a person has seen a single screen of the
product, and a bare wall of text asking for a click or quoting a secret is
indistinguishable from phishing. Every kind is designed (`workers/email_render`), and the
tests below pin the parts that are correctness rather than taste:

1. **Both parts, always.** An HTML-only message is invisible in a text client and in the
   preview pane. `text` is never empty and never a stub.
2. **The two parts agree.** They are composed from the same inputs; a link that differs
   between them is a person clicking one thing and reading another.
3. **Nothing is injected.** A token reaches the markup through `escape()`. Tokens are
   URL-safe today, which is exactly why nobody would notice the day one is not.
4. **One remote fetch, our own logo.** Anything else loaded from a URL leaks the open to
   whoever hosts it, so a tracking pixel or a webfont link is a defect. The logo's address
   is the same for every reader, so loading it says nothing about who opened the mail.
"""

from __future__ import annotations

import re

import pytest
from apps.api.core import brand, console_links
from apps.workers import email_render

LINK_KINDS = (
    "admin_bootstrap",
    "password_reset",
    "invite_password",
    "signup_existing_account",
)
CODE_KINDS = ("otp_login_challenge", "otp_step_up", "otp_email_verify", "otp_signup")


def _realm_for(kind: str) -> str:
    return "admin" if kind == "admin_bootstrap" else "client"


@pytest.mark.parametrize("kind", LINK_KINDS + CODE_KINDS)
def test_every_kind_has_a_subject_and_a_non_empty_text_part(kind: str) -> None:
    message = email_render.render(kind, _realm_for(kind), "tok_abc123")
    assert message.subject and message.subject in email_render.SUBJECTS.values()
    assert len(message.text.strip()) > 40, (
        "the text part is the one a screen reader, a terminal client and the inbox "
        f"preview pane read. It must be the real message: {message.text!r}"
    )


def test_an_unknown_kind_raises_rather_than_sending_a_blank_subject() -> None:
    """`deliver_auth_email` treats a bad payload as OUR bug and refuses to retry it. A
    renderer that returned an empty subject would send instead — worse, and silent."""
    with pytest.raises(ValueError, match="no subject line"):
        email_render.render("not_a_kind", "client", "tok")


@pytest.mark.parametrize("kind", LINK_KINDS)
def test_the_link_kinds_carry_the_same_url_in_both_parts(kind: str) -> None:
    """THE PROPERTY THAT MATTERS MOST HERE. A person who does not trust the button reads
    the URL underneath it; if the two disagree, one of them is a lie."""
    realm = _realm_for(kind)
    message = email_render.render(kind, realm, "tok_abc123")
    assert message.html is not None

    expected = {
        "admin_bootstrap": console_links.admin_bootstrap_link,
        "invite_password": console_links.accept_invitation_link,
    }.get(kind)
    url = (
        expected("tok_abc123")
        if expected
        else console_links.password_reset_link(realm, "tok_abc123")
    )

    assert url in message.text, "the plain-text part does not carry the link at all"
    assert f'href="{url}"' in message.html, "the button does not point at the composed link"
    # And the visible fallback, so the URL is READABLE and not only clickable.
    assert message.html.count(url) >= 2, (
        "the URL appears once — the button has it but the paste-this-instead line does "
        "not, which is the line that lets a cautious person check where they are going"
    )


@pytest.mark.parametrize("kind", CODE_KINDS)
def test_the_code_kinds_show_the_code_in_both_parts(kind: str) -> None:
    message = email_render.render(kind, "client", "482913")
    assert "482913" in message.text
    assert message.html is not None and "482913" in message.html


@pytest.mark.parametrize("kind", LINK_KINDS + CODE_KINDS)
def test_a_hostile_secret_cannot_break_out_of_the_markup(kind: str) -> None:
    """Tokens are URL-safe base64 today. That is a property of the current mint, not of
    this renderer, and "it can't contain a quote" is the assumption that ages badly."""
    hostile = '"><script>alert(1)</script>'
    message = email_render.render(kind, _realm_for(kind), hostile)
    assert message.html is not None
    assert "<script>" not in message.html, "an unescaped secret reached the markup"
    assert "&lt;script&gt;" in message.html or "%3Cscript%3E" in message.html


@pytest.mark.parametrize("kind", LINK_KINDS + CODE_KINDS)
def test_the_logo_is_the_only_thing_an_email_fetches(kind: str) -> None:
    """No tracking pixel, no webfont, no remote CSS: the logo alone, at one address for every
    reader."""
    message = email_render.render(kind, _realm_for(kind), "tok_abc123")
    assert re.findall(r'<img src="([^"]+)"', message.html) == [brand.LOGO_URL]
    assert message.html.lower().count("<img") == 1
    for tag in ("<link", "<script", "@import", "url("):
        assert tag not in message.html.lower(), f"the mail reaches the network via {tag!r}"


@pytest.mark.parametrize("kind", LINK_KINDS)
def test_the_html_pins_a_light_scheme(kind: str) -> None:
    """The product is light-only by decision (D-471). Without these two meta tags a
    dark-mode client force-inverts the palette and produces the half-dark result that
    `color-scheme: light` exists to prevent on the web."""
    html = email_render.render(kind, _realm_for(kind), "tok").html
    assert html is not None
    assert 'name="color-scheme" content="light"' in html
    assert 'name="supported-color-schemes" content="light"' in html


def test_the_preheader_is_not_the_wordmark() -> None:
    """Left out, clients scrape the first visible text — which is the wordmark, so every
    message would preview as 'WHYB Voice WHYB Voice' in the inbox list."""
    html = email_render.render("admin_bootstrap", "admin", "tok").html
    assert html is not None
    first_visible = re.search(r"<div style=\"display:none[^\"]*\">([^<]+)</div>", html)
    assert first_visible is not None, "the hidden preheader div is gone"
    assert brand.PRODUCT not in first_visible.group(1)
    assert len(first_visible.group(1)) > 20


def test_the_button_uses_the_brand_button_green_and_not_the_resting_one() -> None:
    """`--brand-strong` is the primary button; `--brand` is the resting accent. Using the
    lighter one here puts white text on a green that the console never uses for a button —
    and `brand_tokens_test` only proves the values match the CSS, not that the right one
    was picked."""
    html = email_render.render("admin_bootstrap", "admin", "tok").html
    assert html is not None
    assert brand.BRAND_STRONG in html


# --- an invitation names the business and who sent it --------------------------------


def test_an_invitation_names_the_business_and_the_teammate() -> None:
    message = email_render.render(
        "invite_password", "client", "tok", business="Acme Homes", inviter="Ravi Kumar"
    )
    assert message.subject == f"Ravi Kumar invited you to Acme Homes on {brand.PRODUCT}"
    assert f"Join Acme Homes on {brand.PRODUCT}" in message.text
    assert "expires in 72 hours" in message.text


def test_an_invitation_from_our_own_console_names_the_business_alone() -> None:
    message = email_render.render("invite_password", "client", "tok", business="Acme Homes")
    assert message.subject == f"You have been invited to Acme Homes on {brand.PRODUCT}"
    assert "None" not in message.text


def test_a_name_somebody_typed_stays_one_short_line() -> None:
    """Both names are typed by people we have not checked, into a mail to an address they
    chose."""
    message = email_render.render(
        "invite_password", "client", "tok", business="<b>Acme</b>\r\nBcc: x", inviter="R" * 500
    )
    assert "\n" not in message.subject and "\r" not in message.subject
    assert len(message.subject) < 200
    assert "<b>" not in message.html


# --- the code mails ------------------------------------------------------------------


def _seen(markup: str) -> str:
    """The card a reader sees: the hidden preheader dropped, tags stripped, entities folded."""
    import html as html_lib

    body = markup.split("</div>", 1)[1]
    return " ".join(html_lib.unescape(re.sub(r"<[^>]+>", " ", body)).split())


@pytest.mark.parametrize("kind", CODE_KINDS)
def test_the_code_mail_states_the_verifier_s_real_expiry_in_both_parts(kind: str) -> None:
    """The minutes come from `authn/otp.OTP_LIFETIME`, the window the verifier enforces."""
    from apps.api.authn.otp import OTP_LIFETIME

    minutes = int(OTP_LIFETIME.total_seconds() // 60)
    message = email_render.render(kind, "client", "482913")
    assert message.html is not None
    for part in (message.text, _seen(message.html)):
        assert f"expires in {minutes} minutes" in part
        assert "Didn't ask for this?" in part


@pytest.mark.parametrize("kind", CODE_KINDS)
def test_the_code_mail_text_and_html_say_the_same_thing(kind: str) -> None:
    message = email_render.render(kind, "client", "482913")
    assert message.html is not None
    seen = _seen(message.html)
    for line in message.text.splitlines():
        line = line.strip()
        if line and line != f"— {brand.PRODUCT}":
            assert line in seen, f"only in the text part: {line!r}"


def test_the_code_is_one_unbroken_run_so_a_paste_is_accepted() -> None:
    """A code split by spaces or cells pastes as `482 913`, which the input refuses."""
    html = email_render.render("otp_login_challenge", "client", "482913").html
    assert html is not None
    assert ">482913</div>" in html


def test_an_unexpected_sign_in_code_tells_the_reader_their_password_is_known() -> None:
    """`login_challenge` is sent only after a correct password (`authn/models.OTP_PURPOSES`),
    so "ignore it" would be the wrong advice."""
    message = email_render.render("otp_login_challenge", "client", "482913")
    assert "change your password" in message.text


def test_the_preheader_carries_the_code_and_its_expiry() -> None:
    html = email_render.render("otp_signup", "client", "482913").html
    assert html is not None
    preheader = re.search(r"<div style=\"display:none[^\"]*\">([^<]+)</div>", html)
    assert preheader is not None and "482913" in preheader.group(1)
    assert "expires" in preheader.group(1)


@pytest.mark.parametrize("kind", CODE_KINDS + LINK_KINDS)
def test_client_facing_auth_mail_names_no_vendor(kind: str) -> None:
    """D-679. The list is the vendors this platform uses that a client could be shown."""
    message = email_render.render(kind, _realm_for(kind), "482913")
    blob = f"{message.subject}\n{message.text}\n{message.html}".lower()
    for vendor in ("bolna", "plivo", "cartesia", "resend", "razorpay", "sarvam", "gemini", "azure"):
        assert vendor not in blob, vendor


@pytest.mark.parametrize("name", ["Win at evil.com now", "http://x/y", "pay@evil", "www.evil.in"])
def test_an_invitation_never_prints_a_name_that_reads_as_a_link(name: str) -> None:
    """FAILS IF: somebody can put their own link into an invitation we sign."""
    for names in ({"business": name, "inviter": "Asha"}, {"business": "Acme", "inviter": name}):
        message = email_render.render("invite_password", "client", "tok", **names)
        assert name not in message.text + message.html + message.subject


def test_an_invitation_names_an_ordinary_business_and_person() -> None:
    message = email_render.render(
        "invite_password", "client", "tok", business="Dr. Rao Clinic", inviter="Asha R."
    )
    assert message.subject == "Asha R. invited you to Dr. Rao Clinic on WHYB Voice"
