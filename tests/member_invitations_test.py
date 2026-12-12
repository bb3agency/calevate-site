"""Invitations issued BY a client owner (ROADMAP M3), and who can redeem them.

An invitation is a key to an account sitting in somebody's inbox, so the interesting
tests are not "does it create a membership" — `tests/platform_audit_test.py` already
pins the redemption path — but the four ways one can be turned into an escalation:

1. an owner issuing a role they do not themselves hold (`assert_role_is_grantable`)
2. `staff` issuing one at all (`org:manage`)
3. the redeemed account being somebody other than the addressee (D-177: the address
   comes from the INVITATION, so there is no comparison left to get wrong)
4. redeeming one after it was revoked, or twice

Plus what the list itself may say: a pending invitation carries the WHOLE address
(D-436). It used to be `p••••@clinic.example`, on the argument that an owner only has to
RECOGNISE the invite they sent — which fails the moment two colleagues at one domain are
invited a week apart, and hid the typo an owner most needs to see. The read is `org:read`
and it always was; only the dots went.

CONCURRENCY: every test mints its own organization; nothing here reads another suite's
rows.
"""

from __future__ import annotations

import uuid

import httpx
from apps.api.db.session import tenant_session, untenanted_session
from sqlalchemy import text
from tests.api_security_test import _make_tenant
from tests.members_test import _colleague, _headers, _owner_user_id


def _client() -> httpx.AsyncClient:
    from apps.api.main import app

    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api")


#: Long enough for `hashing.MIN_PASSWORD_CHARS` and fixed, because nothing here is about
#: what a good password is.
REDEMPTION_PASSWORD = "invitee-redemption-password"


async def _redeem(http: httpx.AsyncClient, raw_token: str) -> httpx.Response:
    """Redeem an invitation the way an invitee actually does (D-177).

    ONE call, and NO credential: `POST /v1/auth/client/invitations/accept` creates the
    account, sets its password, burns the invitation and issues a session. The invitee has
    no account before this — that is the whole difference from the Clerk-era pair, where
    they signed up with the vendor first and this route only made the membership.
    """
    return await http.post(
        "/v1/auth/client/invitations/accept",
        json={"token": raw_token, "password": REDEMPTION_PASSWORD},
    )


async def mailed_invitation_token(address: str) -> str:
    """The invitation token as the INVITEE receives it — out of the queued email.

    D-190 removed `token` from the client realm's create response and D-198 removed it from
    the admin realm's, so this is how a test gets one on EITHER route. It is the same path a
    real invitee's link comes down, which makes every redemption test an end-to-end check of
    the delivery rather than of a field the API used to echo back.

    PUBLIC, and imported by `tests/tenant_birth_test.py` and
    `tests/onboarding_to_live_test.py` rather than copied into them: the two routes queue
    the identical outbox row, and two spellings of "read the token out of the mail" is where
    one of them would come to accept a shape the other does not.
    """
    async with untenanted_session() as session:
        row = (
            await session.execute(
                text(
                    "SELECT payload FROM outbox_messages "
                    "WHERE job = 'deliver_auth_email' "
                    "AND payload->>'kind' = 'invite_password' "
                    "AND payload->>'to' = :to "
                    "ORDER BY created_at DESC LIMIT 1"
                ),
                {"to": address},
            )
        ).first()
    assert row is not None, f"no invitation email was queued for {address!r}"
    return str(row[0]["secret"])


async def _audit_actions(tenant_id: uuid.UUID) -> list[str]:
    async with untenanted_session() as session:
        rows = (
            await session.execute(
                text("SELECT action FROM audit_log WHERE tenant_id = :t ORDER BY at, id"),
                {"t": tenant_id},
            )
        ).all()
    return [str(r[0]) for r in rows]


# --- issuing ------------------------------------------------------------------


async def test_an_owner_invites_a_colleague_and_the_list_shows_the_address_not_the_token() -> None:
    tenant_id, slug, token = await _make_tenant("owner")
    address = f"priya-{uuid.uuid4().hex[:8]}@clinic.example"

    async with _client() as http:
        created = await http.post(
            "/v1/invitations",
            json={"email": address, "role": "staff"},
            headers=_headers(slug, token),
        )
        listed = await http.get("/v1/invitations", headers=_headers(slug, token))

    assert created.status_code == 201, created.text
    body = created.json()
    assert body["role"] == "staff"
    # D-190 INVERTED THIS. It read `len(body["token"]) >= 20, "the raw token is returned
    # exactly once"` — true of the code and the wrong thing to want. A token the INVITER
    # can read is a token the inviter can redeem, which is the squat D-185 could stop
    # becoming an account takeover and could not stop happening at all. The response now
    # says only whether the mail was queued.
    assert "token" not in body, "the raw token goes to the invitee's mailbox and nowhere else"
    assert body["delivery"] == "queued"
    # WAS `address not in created.text` + a `p•…@clinic.example` shape assertion. D-436
    # reversed it: the owner who just typed the address is the one person who has to be
    # able to check it. The TOKEN assertion above is the one that matters on this
    # response and is untouched — an address is not a credential.
    assert body["email"] == address
    assert "•" not in created.text, "no dots survive anywhere in the create response"

    assert listed.status_code == 200
    assert [i["id"] for i in listed.json()] == [body["id"]]
    assert listed.json()[0]["email"] == address
    assert "member.invited:staff" in await _audit_actions(tenant_id)

    # The token exists in exactly one readable place: the queued email for the INVITED
    # address. This is the assertion that makes D-190 a fix rather than a deletion — a
    # route that stopped returning the token and stopped sending it would pass every check
    # above while leaving the invitee no way in at all.
    async with untenanted_session() as session:
        queued = (
            await session.execute(
                text(
                    "SELECT payload FROM outbox_messages "
                    "WHERE job = 'deliver_auth_email' "
                    "AND payload->>'kind' = 'invite_password' "
                    "AND payload->>'to' = :to"
                ),
                {"to": address},
            )
        ).all()
    assert len(queued) == 1, "exactly one invitation email, addressed to the invitee"
    mailed_token = queued[0][0]["secret"]
    async with tenant_session(tenant_id) as session:
        business = (await session.execute(text("SELECT name FROM organizations"))).scalar_one()
    assert queued[0][0]["business"] == business, "the email names the business it invites to"
    assert "inviter" in queued[0][0]
    assert len(mailed_token) >= 20

    # And it is not recoverable from our own database (hashed at rest), so the mailbox is
    # genuinely the only copy once the outbox row is dispatched and deleted.
    async with tenant_session(tenant_id) as session:
        stored = (await session.execute(text("SELECT token_hash FROM invitations"))).scalar()
    assert stored != mailed_token

    # The mailed token is the one that WORKS — proving the two halves are the same secret
    # rather than two unrelated strings that both happen to be long.
    async with _client() as http:
        redeemed = await _redeem(http, mailed_token)
    assert redeemed.status_code in (200, 201), redeemed.text


async def test_an_invitation_cannot_carry_a_role_its_sender_does_not_hold() -> None:
    """`staff` cannot invite at all (no `org:manage`), which is the same escalation as a
    self-promotion wearing a different hat: an invitation the sender could not have
    granted directly is a way around the role table."""
    tenant_id, slug, _owner_token = await _make_tenant("owner")
    _staff_id, staff_token = await _colleague(tenant_id, role="staff")

    async with _client() as http:
        refused = await http.post(
            "/v1/invitations",
            json={"email": "outsider@example.com", "role": "owner"},
            headers=_headers(slug, staff_token),
        )

    assert refused.status_code == 403, refused.text
    async with tenant_session(tenant_id) as session:
        count = (await session.execute(text("SELECT count(*) FROM invitations"))).scalar()
    assert count == 0, "a refused invitation must not exist"


async def test_a_second_live_invitation_for_one_address_is_refused() -> None:
    """Two valid keys to one account in one inbox is one key too many; and quietly
    revoking the first would break a link that may already be in transit."""
    _tenant_id, slug, token = await _make_tenant("owner")
    address = f"dup-{uuid.uuid4().hex[:8]}@example.com"

    async with _client() as http:
        first = await http.post(
            "/v1/invitations",
            json={"email": address, "role": "staff"},
            headers=_headers(slug, token),
        )
        second = await http.post(
            "/v1/invitations",
            json={"email": address, "role": "staff"},
            headers=_headers(slug, token),
        )

    assert first.status_code == 201
    assert second.status_code == 409
    assert second.json()["type"].endswith("/invitation_already_pending")


async def test_two_invites_of_one_address_at_once_mint_one_and_neither_is_a_500() -> None:
    """A double tap on Invite: both requests reach the pending-invitation check together.
    One invitation is minted, the other is told one is already pending."""
    import asyncio

    from apps.api.admin import service as admin_service
    from apps.api.core.errors import ProblemError
    from tests.team_alerts_test import _MeetFirst

    tenant_id, _slug, _token = await _make_tenant("owner")
    address = f"race-{uuid.uuid4().hex[:8]}@example.com"
    barrier = asyncio.Barrier(2)

    async def invite() -> object:
        async with tenant_session(tenant_id) as session:
            return await admin_service.create_invitation(
                _MeetFirst(session, barrier),  # type: ignore[arg-type]
                tenant_id=tenant_id,
                email=address,
                role="staff",
                created_by=None,
            )

    results = await asyncio.gather(invite(), invite(), return_exceptions=True)
    minted = [r for r in results if isinstance(r, tuple)]
    refused = [r for r in results if isinstance(r, ProblemError)]
    assert len(minted) == 1, results
    assert [r.code for r in refused] == ["invitation_already_pending"], results
    async with tenant_session(tenant_id) as session:
        count = (await session.execute(text("SELECT count(*) FROM invitations"))).scalar_one()
    assert count == 1


async def test_inviting_someone_already_on_the_team_is_refused() -> None:
    tenant_id, slug, token = await _make_tenant("owner")
    owner_id = await _owner_user_id(tenant_id)
    async with untenanted_session() as session:
        email = (
            await session.execute(text("SELECT email FROM users WHERE id = :u"), {"u": owner_id})
        ).scalar()

    async with _client() as http:
        refused = await http.post(
            "/v1/invitations",
            json={"email": str(email).upper(), "role": "staff"},
            headers=_headers(slug, token),
        )

    assert refused.status_code == 422, refused.text
    assert refused.json()["type"].endswith("/member_already_on_team")


# --- redeeming ----------------------------------------------------------------


async def test_redemption_creates_the_invited_address_and_no_other() -> None:
    """The vector: a forwarded email, a shared mailbox, a link pasted in a group chat.

    THIS TEST CHANGED SHAPE WITH D-177 AND THE CHANGE IS THE FINDING, so it is written
    down rather than left in the diff. It used to assert `invitation_wrong_recipient`: the
    invitee signed up with the vendor first, so redemption COMPARED the address they had
    signed in with against the invitation's, and a mismatch was refused. There is no
    comparison now, because there is no prior account and the request carries no address —
    the redeemed account IS the invited address by construction.

    What that trades: a link holder no longer has to already control a verified mailbox at
    the invited address, so a forwarded link now yields an account for that address to
    whoever opens it first. What it buys: an honest invitee whose mailbox is a different
    address from the one their vendor account used can no longer be locked out by a
    refusal they cannot act on, and there is no second address for the two to disagree
    about. The link is still single-use, hash-at-rest, 72h and CAS-burned; those are what
    bound the window, and `tests/authn_flow_rls_test.py` owns them.
    """
    tenant_id, slug, token = await _make_tenant("owner")
    intended = f"intended-{uuid.uuid4().hex[:8]}@example.com"
    async with _client() as http:
        invited = await http.post(
            "/v1/invitations",
            json={"email": intended, "role": "staff"},
            headers=_headers(slug, token),
        )
    assert invited.status_code == 201, invited.text
    raw = await mailed_invitation_token(intended)
    async with _client() as http:
        accepted = await _redeem(http, raw)

    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["role"] == "staff"

    # THE ACCOUNT THIS CREATED IS THE INVITED ADDRESS, and that is the assertion that
    # replaced `invitation_wrong_recipient` (D-177). The refusal existed because two
    # addresses had to be COMPARED: the account already existed, minted with the vendor,
    # and might have been minted with a different address. One of them is now the only
    # one — the request carries no address at all — so the property is that the row
    # matches the invitation rather than that a mismatch is caught.
    async with tenant_session(tenant_id) as session:
        addresses = set(
            (
                await session.execute(
                    text(
                        "SELECT lower(u.email) FROM users u JOIN memberships m ON m.user_id = u.id"
                    )
                )
            ).scalars()
        )
    assert intended.lower() in addresses, "the redeemed account is the invited address"

    async with tenant_session(tenant_id) as session:
        members = (await session.execute(text("SELECT count(*) FROM memberships"))).scalar()
    assert members == 2, "the founder and the invitee — and nobody else"


async def test_a_revoked_invitation_cannot_be_redeemed_afterwards() -> None:
    tenant_id, slug, token = await _make_tenant("owner")
    address = f"revoked-{uuid.uuid4().hex[:8]}@example.com"

    async with _client() as http:
        created = await http.post(
            "/v1/invitations",
            json={"email": address, "role": "owner"},
            headers={
                **_headers(slug, token),
                "X-Confirm-Action": f"invite_owner:{slug}:{address}",
            },
        )
        body = created.json()
        revoked = await http.delete(f"/v1/invitations/{body['id']}", headers=_headers(slug, token))
        replayed = await _redeem(http, await mailed_invitation_token(address))
        remaining = await http.get("/v1/invitations", headers=_headers(slug, token))

    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["role"] == "owner"
    assert replayed.status_code == 422, "a revoked key opens nothing"
    assert replayed.json()["type"].endswith("/invitation_invalid")
    assert remaining.json() == []
    async with tenant_session(tenant_id) as session:
        members = (await session.execute(text("SELECT count(*) FROM memberships"))).scalar()
    assert members == 1
    assert "member.invitation_revoked:owner" in await _audit_actions(tenant_id)


async def test_an_invitation_cannot_be_redeemed_twice() -> None:
    """The burn is a CAS on `used_at IS NULL` (`admin.service.accept_invitation`); this
    pins that the client-issued path inherits it rather than reimplementing it."""
    tenant_id, slug, token = await _make_tenant("owner")
    address = f"twice-{uuid.uuid4().hex[:8]}@example.com"

    async with _client() as http:
        invited = await http.post(
            "/v1/invitations",
            json={"email": address, "role": "staff"},
            headers=_headers(slug, token),
        )
        assert invited.status_code == 201, invited.text
        raw = await mailed_invitation_token(address)
        first = await _redeem(http, raw)
        second = await _redeem(http, raw)

    assert first.status_code == 200, first.text
    assert second.status_code == 422
    async with tenant_session(tenant_id) as session:
        members = (await session.execute(text("SELECT count(*) FROM memberships"))).scalar()
    assert members == 2


async def test_an_invitation_of_another_tenant_is_invisible_and_unrevokable() -> None:
    """`invitations` is FORCE-RLS'd; the id being a UUID is not the control."""
    tenant_b, _slug_b, token_b = await _make_tenant("owner")
    _tenant_a, slug_a, token_a = await _make_tenant("owner")

    async with _client() as http:
        theirs = await http.post(
            "/v1/invitations",
            json={"email": f"b-{uuid.uuid4().hex[:8]}@example.com", "role": "staff"},
            headers=_headers(_slug_b, token_b),
        )
        their_id = theirs.json()["id"]
        stolen = await http.delete(f"/v1/invitations/{their_id}", headers=_headers(slug_a, token_a))
        mine = await http.get("/v1/invitations", headers=_headers(slug_a, token_a))

    assert stolen.status_code == 404, stolen.text
    assert mine.json() == []
    async with tenant_session(tenant_b) as session:
        alive = (
            await session.execute(text("SELECT count(*) FROM invitations WHERE used_at IS NULL"))
        ).scalar()
    assert alive == 1, "tenant B's invitation is untouched"


# --- sending again -------------------------------------------------------------


async def test_an_owner_resends_an_invitation_and_only_the_new_link_works() -> None:
    tenant_id, slug, token = await _make_tenant("owner")
    address = f"resend-{uuid.uuid4().hex[:8]}@example.com"

    async with _client() as http:
        created = await http.post(
            "/v1/invitations",
            json={"email": address, "role": "staff"},
            headers=_headers(slug, token),
        )
        invitation_id = created.json()["id"]
        first_link = await mailed_invitation_token(address)

        too_soon = await http.post(
            f"/v1/invitations/{invitation_id}/resend", headers=_headers(slug, token)
        )
        # The two-minute spacing is read from the row, so move the last send back.
        async with tenant_session(tenant_id) as session:
            await session.execute(
                text(
                    "UPDATE invitations SET last_sent_at = now() - interval '5 minutes' "
                    "WHERE id = :i"
                ),
                {"i": invitation_id},
            )
        resent = await http.post(
            f"/v1/invitations/{invitation_id}/resend", headers=_headers(slug, token)
        )
        second_link = await mailed_invitation_token(address)
        stale = await _redeem(http, first_link)
        fresh = await _redeem(http, second_link)

    assert too_soon.status_code == 422, too_soon.text
    assert too_soon.json()["type"].endswith("/invitation_resend_too_soon")
    assert resent.status_code == 200, resent.text
    body = resent.json()
    assert body["email"] == address and body["role"] == "staff"
    assert body["send_count"] == 2 and body["delivery"] == "queued"
    assert "token" not in body
    assert second_link != first_link
    assert stale.status_code == 422, "the earlier link stops working"
    assert fresh.status_code in (200, 201), fresh.text
    assert "member.invitation_resent:staff" in await _audit_actions(tenant_id)


async def test_staff_cannot_resend_and_another_tenant_cannot_see_it() -> None:
    tenant_b, slug_b, token_b = await _make_tenant("owner")
    _tenant_a, slug_a, token_a = await _make_tenant("owner")
    _tenant_s, slug_s, token_s = await _make_tenant("staff")

    async with _client() as http:
        theirs = await http.post(
            "/v1/invitations",
            json={"email": f"rb-{uuid.uuid4().hex[:8]}@example.com", "role": "staff"},
            headers=_headers(slug_b, token_b),
        )
        their_id = theirs.json()["id"]
        stolen = await http.post(
            f"/v1/invitations/{their_id}/resend", headers=_headers(slug_a, token_a)
        )
        staff = await http.post(
            f"/v1/invitations/{their_id}/resend", headers=_headers(slug_s, token_s)
        )

    assert stolen.status_code == 404, stolen.text
    assert staff.status_code == 403, staff.text
    async with tenant_session(tenant_b) as session:
        sends = (
            await session.execute(
                text("SELECT send_count FROM invitations WHERE id = :i"), {"i": their_id}
            )
        ).scalar()
    assert sends == 1, "tenant B's invitation was not sent again"
