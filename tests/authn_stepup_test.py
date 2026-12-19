"""Step-up re-authentication (C-09, D-178) — the half that was `X-Confirm-Action` only.

Two obligations, two kinds of evidence, and this file's job is to prove that a dangerous
mutation cannot be reached by satisfying one of them:

    X-Confirm-Action                       INTENT   — this screen meant to send THIS action
    a second factor proved recently        PRESENCE — the person at the keyboard is still them

`core/auth.py` records why freshness was NOT enforced before: Clerk models it as
"reverification", this repo had no browser flow to raise the prompt, and gating an incident
lever on a flow that does not exist is a control that gets switched off. D-170's emailed OTP
IS that flow, so the objection is spent — and `POST /v1/auth/admin/step-up` is the endpoint
the refusal below points an operator at.

SHARED DATABASE DISCIPLINE: every row hangs off ids this module mints, the fixture deletes
exactly those, and nothing counts globally.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from apps.api.authn import otp, service
from apps.api.authn.cookies import COOKIE_NAMES, cookie_name
from apps.api.authn.credentials import set_password
from apps.api.authn.models import OTP_PURPOSES
from apps.api.authn.sessions import IssuedSession, issue_session, verify_session
from apps.api.authn.stepup import REAUTH_MAX_AGE, current_admin_session, is_fresh
from apps.api.authn.throttle import KEY_PREFIX
from apps.api.core import auth as auth_module
from apps.api.core.errors import ProblemError
from apps.api.core.redis import get_redis
from apps.api.core.stepup import step_up_gate
from apps.api.db.session import credential_session, untenanted_session
from apps.api.main import app
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from starlette.requests import Request

PASSWORD = "operator-console-passphrase"
ACTION = "halt_outbound"


@pytest_asyncio.fixture
async def operator() -> AsyncIterator[uuid.UUID]:
    """One admin-realm operator with a password. Sessions are minted per test."""
    admin_id = uuid.uuid4()
    email = f"stepup-{admin_id.hex[:10]}@whyb-test.example"
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, clerk_user_id, email, name, role, "
                "created_at, updated_at) "
                "VALUES (:id, NULL, :email, 'Step Up Probe', 'superadmin', now(), now())"
            ),
            {"id": admin_id, "email": email},
        )
    async with credential_session() as session:
        await set_password(session, realm="admin", subject_id=admin_id, password=PASSWORD)
    try:
        yield admin_id
    finally:
        async with credential_session() as session:
            for table in ("auth_otp_challenges", "auth_sessions", "auth_credentials"):
                await session.execute(
                    text(f"DELETE FROM {table} WHERE subject_id = :s"), {"s": admin_id}
                )
        async with untenanted_session() as session:
            await session.execute(
                text("DELETE FROM outbox_messages WHERE payload->>'to' = :to"), {"to": email}
            )
            await session.execute(text("DELETE FROM admin_users WHERE id = :s"), {"s": admin_id})
        redis = get_redis()
        for budget in ("password", "otp"):
            await redis.delete(f"{KEY_PREFIX}:{budget}:admin:{admin_id}")


async def _session_with_factor_aged(admin_id: uuid.UUID, age: timedelta) -> IssuedSession:
    """A live admin session whose second factor was proved `age` ago.

    The column is written directly rather than by winding a clock, because what is under
    test is the READ — whether the gate compares `mfa_verified_at` to now correctly — and
    driving it through `sign_in` plus a code would test the sign-in flow a second time.
    """
    at = datetime.now(UTC)
    async with credential_session() as session:
        issued = await issue_session(session, realm="admin", subject_id=admin_id, now=at)
        await session.execute(
            text("UPDATE auth_sessions SET mfa_verified_at = :when WHERE id = :id"),
            {"when": at - age, "id": issued.session_id},
        )
    return issued


def _request(cookies: dict[str, str] | None = None) -> Request:
    raw = [(b"host", b"api")]
    if cookies:
        raw.append((b"cookie", "; ".join(f"{k}={v}" for k, v in cookies.items()).encode()))
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/v1/ops/platform",
            "raw_path": b"/v1/ops/platform",
            "query_string": b"",
            "headers": raw,
            "scheme": "http",
            "server": ("api", 80),
            "client": ("203.0.113.9", 5000),
            "root_path": "",
        }
    )


# ═══════════════ the schema and the vocabulary ═══════════════


@pytest.mark.asyncio
async def test_the_step_up_purpose_is_admissible_in_the_database_not_only_in_python() -> None:
    """`OTP_PURPOSES` and the CHECK constraint migration `c7a1e93d40b8` rewrote have to
    agree; a purpose Python allows and Postgres rejects is a challenge that cannot be
    minted, discovered at the worst moment."""
    assert service.STEP_UP == "step_up"
    assert service.STEP_UP in OTP_PURPOSES
    async with credential_session() as session:
        definition = (
            await session.execute(
                text(
                    "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                    "WHERE conname = 'ck_auth_otp_challenges_purpose_enum'"
                )
            )
        ).scalar()
    assert definition is not None
    for purpose in OTP_PURPOSES:
        assert f"'{purpose}'" in definition, f"{purpose} is not admissible in the database"


# ═══════════════ the gate ═══════════════


@pytest.mark.asyncio
async def test_a_stale_second_factor_refuses_the_mutation_and_names_the_way_out(
    operator: uuid.UUID,
) -> None:
    issued = await _session_with_factor_aged(operator, REAUTH_MAX_AGE + timedelta(minutes=1))
    request = _request({cookie_name("admin", secure=False): issued.token})

    with pytest.raises(ProblemError) as caught:
        (await step_up_gate(request)).require(ACTION, ACTION)

    problem = caught.value
    assert problem.code == "reauthentication_required"
    assert problem.status == 403
    # An operator mid-incident must not have to read the source to get past this.
    assert "/v1/auth/admin/step-up" in (problem.remediation or "")
    assert ACTION in (problem.remediation or "")


@pytest.mark.asyncio
async def test_a_fresh_second_factor_passes(operator: uuid.UUID) -> None:
    issued = await _session_with_factor_aged(operator, timedelta(seconds=30))
    gate = await step_up_gate(_request({cookie_name("admin", secure=False): issued.token}))
    gate.require(ACTION, ACTION)


@pytest.mark.asyncio
async def test_a_session_that_never_proved_a_factor_is_refused(operator: uuid.UUID) -> None:
    """A half-authenticated admin session — password accepted, code unanswered — has a NULL
    `mfa_verified_at`, and "never" must not read as "just now"."""
    at = datetime.now(UTC)
    async with credential_session() as session:
        issued = await issue_session(session, realm="admin", subject_id=operator, now=at)
    gate = await step_up_gate(_request({cookie_name("admin", secure=False): issued.token}))
    assert gate.present and gate.verified_at is None
    with pytest.raises(ProblemError) as caught:
        gate.require(ACTION, ACTION)
    assert caught.value.code == "reauthentication_required"


@pytest.mark.asyncio
async def test_a_request_with_no_first_party_session_is_refused_off_a_dev_deployment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The branch that used to return unconditionally, pinned from both sides.

    It returned because a caller with no first-party session had presented a Clerk token —
    a real credential with its own gates — and freshness is a property OF A CREDENTIAL.
    D-177 deleted that credential, so the only thing left that reaches an admin route
    without our cookie is the local `dev:admin:<uuid>` token. On a deployment that will not
    honour one, `present=False` is now a refusal rather than a pass, because a returning
    branch whose reason has expired is a gate with a hole in it.

    Both directions are asserted from the SAME call, so the test fails if the branch is
    made unconditional in either direction.
    """
    for keyless, refuses in ((True, False), (False, True)):
        settings = auth_module.get_settings().model_copy(
            update={
                "app_env": "local" if keyless else "prod",
                "platform_kek": None if keyless else "a-real-looking-key-0000000000000000",
            }
        )
        monkeypatch.setattr(auth_module, "get_settings", lambda s=settings: s)
        gate = await step_up_gate(_request())
        assert gate.present is False
        if refuses:
            with pytest.raises(ProblemError) as exc:
                gate.require(ACTION, ACTION)
            assert exc.value.code == "reauthentication_required"
        else:
            gate.require(ACTION, ACTION)
            (await step_up_gate(_request({"unrelated": "x"}))).require(ACTION, ACTION)


@pytest.mark.asyncio
async def test_a_dead_cookie_is_treated_as_no_session_rather_than_as_a_fresh_one() -> None:
    assert await current_admin_session(_request({cookie_name("admin"): "not-a-token"})) is None


@pytest.mark.asyncio
async def test_a_client_realm_cookie_does_not_satisfy_the_admin_gate(
    operator: uuid.UUID,
) -> None:
    """The realm is inside the token's hash domain, so a client token presented under the
    admin cookie name verifies as nothing at all."""
    at = datetime.now(UTC)
    async with credential_session() as session:
        client_side = await issue_session(session, realm="client", subject_id=operator, now=at)
        await session.execute(
            text("UPDATE auth_sessions SET mfa_verified_at = :when WHERE id = :id"),
            {"when": at, "id": client_side.session_id},
        )
    assert (
        await current_admin_session(
            _request({cookie_name("admin", secure=False): client_side.token})
        )
        is None
    )
    async with credential_session() as session:
        await session.execute(
            text("DELETE FROM auth_sessions WHERE id = :id"), {"id": client_side.session_id}
        )


# ═══════════════ both halves, together ═══════════════


@pytest.mark.asyncio
async def test_the_echo_check_still_fires_first_and_alone(operator: uuid.UUID) -> None:
    """A caller who forgot the header is told so without a round trip to the session
    store, and the refusal still prints the exact string to send."""
    issued = await _session_with_factor_aged(operator, timedelta(seconds=5))
    request = _request({cookie_name("admin", secure=False): issued.token})
    with pytest.raises(ProblemError) as caught:
        (await step_up_gate(request)).require(None, ACTION)
    assert caught.value.code == "step_up_required"
    assert f"X-Confirm-Action: {ACTION}" in (caught.value.remediation or "")


@pytest.mark.asyncio
async def test_the_right_header_is_not_enough_on_a_stale_session(operator: uuid.UUID) -> None:
    """THE GAP C-09 NAMED. Before D-178 this call returned `None` and the mutation went
    ahead on the strength of a header anybody holding the cookie can send."""
    issued = await _session_with_factor_aged(operator, REAUTH_MAX_AGE + timedelta(seconds=1))
    request = _request({cookie_name("admin", secure=False): issued.token})
    with pytest.raises(ProblemError) as caught:
        (await step_up_gate(request)).require(ACTION, ACTION)
    assert caught.value.code == "reauthentication_required"


@pytest.mark.asyncio
async def test_both_halves_satisfied_passes(operator: uuid.UUID) -> None:
    issued = await _session_with_factor_aged(operator, timedelta(seconds=5))
    gate = await step_up_gate(_request({cookie_name("admin", secure=False): issued.token}))
    gate.require(ACTION, ACTION)


@pytest.mark.asyncio
async def test_the_boundary_is_checked_from_both_sides(operator: uuid.UUID) -> None:
    """One second inside the window passes and one second outside it does not — the two
    assertions a `<=` comparison can get wrong in opposite directions."""
    at = datetime.now(UTC)
    async with credential_session() as session:
        issued = await issue_session(session, realm="admin", subject_id=operator, now=at)
    assert (await verify_session(token=issued.token, realm="admin")).live
    assert is_fresh(at - REAUTH_MAX_AGE + timedelta(seconds=1), now=at)
    assert not is_fresh(at - REAUTH_MAX_AGE - timedelta(seconds=1), now=at)
    assert not is_fresh(None, now=at), "never proved is not recently proved"


def test_every_dangerous_mutation_takes_the_composed_gate_rather_than_half_of_it() -> None:
    """The census, so a new dangerous route cannot take the echo check alone.

    `StepUp.require` is the ONLY way to spell either half, and the pairing is STRUCTURAL
    rather than remembered: the method cannot be called without a `StepUp`, and the only
    source of one is `Depends(step_up_gate)` — which FastAPI resolves before the handler
    body runs, so the session read never happens inside an open transaction
    (`core/stepup.py` on `max_overflow=0`). What this walk adds is the COUNT: a route that
    quietly stopped taking the gate would shrink it.
    """
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "apps" / "api"
    sites = 0
    for path in sorted(root.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(source)):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "require"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "step_up"
            ):
                sites += 1
                assert "StepUpGate" in source, f"{path} calls the gate without declaring it"
    # Every site is a dangerous mutation. Entering a client account
    # (`admin/routes.py::mint_impersonation_grant`) is not gated since D-791.
    #
    # THE SIXTEENTH MUTATION CHANGED IDENTITY WITHOUT CHANGING THE COUNT (D-546), and the
    # seat is worth reading rather than the number.
    #
    # It WAS `admin/routes.py::set_tenant_status`, gated on the terminal `churned`
    # transition only — the one irreversible action on the operator console reachable with
    # nothing but a live session, while three reversible ones beside it each demanded a
    # code. That transition is gone: closing a client now goes through
    # `closure_routes.close` (already the twenty-fifth entry below, with its own
    # confirmation string), because it mails the client, sets the date their records are
    # destroyed and can be undone — none of which a status flip did. What is left on that
    # route is a reversible pair, and ceremony on a reversible act teaches an operator to
    # type past ceremony.
    #
    # The seat is now `admin/routes.py::edit_tenant`, on the NOTICE-ADDRESS change alone.
    # It guards a change that grants nobody access — `users.email` is the credential — and
    # it is here because it moves a CHANNEL: every notice this account is owed is addressed
    # from `billing_email` at delivery time, so an unattended console could redirect a
    # business's mail, including a closure notice carrying a destruction date, without
    # touching a credential. The other two editable fields take no gate.
    #
    # Both were found by walking the console rather than the code, because
    # `test_no_ops_console_write_can_ship_without_the_gate` below scopes itself to
    # `apps/api/ops/` and neither route is there.
    #
    # FOUR OF THE TWENTY ARE THE OPERATOR ALLOWLIST (`admin/operator_routes.py`): adding an
    # administrator, promoting or demoting one, revoking one, and re-issuing a setup link.
    # They are on this list for a reason none of the others has — their effect OUTLIVES the
    # session that performed it, so a stolen console session that adds an administrator
    # keeps a way in after the session it was stolen from has been revoked.
    #
    # THE TWENTY-FIRST MUTATION is `ops/model_price_routes.py::attest_price` (D-459):
    # a super-admin writes the per-model price that billing reads for
    # `unit_cost_paid`. Its effect OUTLIVES the session for the operator-allowlist
    # reason — a wrong or malicious price keeps charging every client on that model
    # long after the session that set it is gone — so it takes the composed gate too.
    #
    # THE TWENTY-SECOND is `ops/dashboard_data_use_routes.py::attest_provider_data_use`
    # (D-477): a super-admin attests that a vendor's terms for OUR account permit the
    # dashboard assistant to send a client's screen content to that vendor. Same
    # outlives-the-session ground and a worse blast radius than a price — a false
    # attestation keeps routing other businesses' data to a provider on terms nobody
    # checked, and unlike a wrong price nothing downstream would ever notice.
    # THE TWENTY-THIRD is `billing/credit_routes.py::grant_credit` (D-535): the founder
    # puts credit on a client's wallet out of nothing. Its effect outlives the session for
    # the same reason a price does — the client calls on that credit long after whoever
    # granted it has signed out — and it is money, so hard rule 7's surface takes the
    # composed gate like the two attestations above it.
    #
    # THE TWENTY-FOURTH is `billing/trial_routes.py::start_trial` (D-536): N days on us,
    # double-keyed on the DAYS as well as the tenant, because the number is the whole
    # liability and a confirmation captured for a week must not authorise a quarter.
    #
    # THE TWENTY-FIFTH is `admin/closure_routes.py::close` (D-538): closing a client and
    # setting the date their records are destroyed. It is on this list rather than beside
    # the plain status close because it does something that one does not — it starts a
    # clock that ends in destruction — and its confirmation string is deliberately its own
    # (`close_and_schedule_erasure:<id>`, not `close_account:<id>`), so a confirmation
    # captured for ending a relationship cannot be replayed as an erasure. Its UNDO takes
    # no step-up at all and is not on this list: it destroys nothing and is the recovery
    # path from the exact mistake the gate is guarding against.
    #
    # THE TWENTY-SIXTH THROUGH TWENTY-NINTH ARE PLANNED MAINTENANCE
    # (`ops/maintenance_routes.py`, D-544): scheduling a window, amending one, calling one
    # off and ending one. All four, because the whole surface is dangerous in both
    # directions and in a way none of the entries above is — scheduling takes the platform
    # away from EVERY client at a time of our choosing, and ending one early hands it back
    # in the middle of whatever the window was opened for, which on a schema migration is
    # the worse of the two. A stolen console session must be able to do neither.
    #
    # Each confirmation carries the window id EXCEPT `schedule_maintenance`, which has no
    # target yet — the window it creates does not exist when the header is typed. The
    # suffix is what stops a confirmation captured for the Tuesday window ending the one
    # that replaced it, and `maintenance_confirmation` builds all four in one place so
    # `runbooks/maintenance-window.md` and the API cannot drift apart.
    # THE THIRTY-FIRST IS RE-PRICING ONE CREDIT LOT (`billing/credit_routes.py`, D-547 Q6):
    # selling credit a client ALREADY HOLDS at another pack's per-minute rates. It is on
    # this list because it changes a term the client was sold and the freeze trigger
    # otherwise makes unwritable, and because it is UNCONDITIONAL — unlike the top-up's
    # purchase-time override beside it, every call to this route departs from the card, so
    # there is no ordinary path for the confirmation to get in the way of. Its
    # confirmation carries the LOT id, not the pack's: the lot is the whole content of the
    # decision, and a header captured while looking at a ₹2,000 lot must not be replayable
    # against the ₹50,000 one beside it (`lot_reprice_confirmation`).
    #
    # THE THIRTY-SECOND AND THIRTY-THIRD ARE THE RATE CARD (`ops/config_routes.py`, D-550):
    # recording a new twelve-cell card, and WITHDRAWING one that is scheduled. Recording is
    # the obvious half — it sets what every future purchase will freeze onto its lot, for
    # every prepaid client at once, and it emails all of them. The WITHDRAWAL is on this
    # list for the less obvious reason: a stolen console session that cannot raise prices
    # can still cancel the cut a client was told about, and the notice already went out, so
    # the damage is a promise broken rather than a number changed.
    #
    # Both confirmations carry the card's `effective_from`, which is what identifies a card
    # — twelve rows share it, and it is half the primary key — so a header captured while
    # looking at the card scheduled for October cannot be replayed against the one
    # scheduled for November. They are DIFFERENT strings (`record_rate_card:` /
    # `cancel_rate_card:`) for `close_and_schedule_erasure`'s reason one entry up: a
    # confirmation captured to schedule a change must not be replayable to withdraw one.
    #
    # THE THIRTY-SEVENTH IS TAKING ONE PERSON'S ACCESS TO ONE CLIENT ACCOUNT AWAY
    # (`admin/members_routes.py::remove_tenant_member`, D-602). It is the only entry whose
    # ground is neither "it outlives the session" nor "it destroys data": the membership
    # row is small and the person's user account, leads and timeline entries all survive
    # it. What puts it here is that WE CANNOT PUT IT BACK. Every other reversible act on
    # this console is undone by the same operator on the same screen — which is exactly why
    # the reversible half of `set_tenant_status` LOST its gate, three entries up — and the
    # repair for this one is a fresh invitation that the removed person must themselves
    # receive and redeem. An operator who removes the wrong owner has handed the fix to
    # somebody who can no longer sign in.
    #
    # Its SIBLING on the same router takes no gate and that asymmetry is the argument:
    # `set_tenant_member_role` moves somebody between owner and staff, which is one click
    # back on the screen they are already looking at, and ceremony there would teach an
    # operator to type past ceremony on the route where it matters.
    #
    # The confirmation carries BOTH ids (`remove_member_access:<tenant>:<user>`). The
    # tenant alone would let a header captured for the departed receptionist be replayed
    # against the owner listed above them — one row's distance on that screen.
    #
    # THE THIRTY-EIGHTH IS PUTTING A PRICE ON THE ENCODER THAT INDEXES EVERY CLIENT'S
    # KNOWLEDGE (`ops/model_price_routes.py::attest_embedding_model_price`, D-608). It is
    # the encoder twin of the model and voice attestations already on this list, and it
    # belongs here for the reason they do: the figure it writes is append-only, it is what
    # `unit_cost_paid` is computed from, and a correction is a NEW dated row rather than an
    # edit — so a wrong figure is not removed, it is superseded, and every row metered in
    # between keeps the wrong number for ever.
    #
    # It carries its OWN prefix (`attest_embedding_price:<model>`) rather than the model
    # one, so a header captured while pricing a chat model cannot be replayed against the
    # encoder that decides how every published knowledge pack is built.
    #
    # THE THIRTY-NINTH AND FORTIETH are the two remaining price attestations, for the same
    # reason: `ops/engine_minute_routes.py` prices a voice platform's minute per rate key
    # (D-678/D-681, prefix carries engine and key), and `campaigns/number_pricing_routes.py`
    # prices the client's monthly number rental (D-681). Both write append-only figures that
    # reach `unit_cost_paid` or a client's bill.
    #
    # THE FORTY-FIFTH is the ADMIN ASSISTANT'S CONFIRM DOOR
    # (`copilot/admin_routes.py::confirm_admin_copilot_proposal`, D-694): an operator
    # confirming an action the admin assistant proposed. It demands the SAME confirmation
    # string the console button for that action demands (`AdminActionTool.confirm_action`;
    # the outbound halt is `halt_outbound`), so a proposal cannot be a way around a gate.
    # THE FORTY-SIXTH TO FORTY-EIGHTH move money at Razorpay and cannot be undone (D-699): a
    # refund (`billing/payment_routes.py::issue_tenant_refund`, bound to the payment), and
    # accepting or contesting a chargeback (`billing/payment_admin_routes.py`, bound to the
    # dispute). Accepting refunds the customer and is irreversible at Razorpay.
    # THE FORTY-NINTH TO FIFTY-FIRST are the healer's operator controls (D-701,
    # `healer/routes.py`): resolving an incident gives back every line it held, and putting
    # an incident on the public status page, or posting one by hand, says something in
    # public that every client and caller can read. Resolving is bound to the incident;
    # the two status writes share `status_confirmation`, bound to the incident or to none.
    # THE FIFTY-SECOND attests an INR price for a language model
    # (`ops/model_price_routes.py`, `inr_llm_attest_confirmation`, bound to the model):
    # an attested figure is what `unit_cost_paid` is struck at (hard rule 7).
    # THE FIFTY-THIRD removes a stored platform secret (`ops/secret_routes.py::
    # remove_secret_route`, `secret_removal_confirmation`, bound to the key): the leg that
    # key serves stops working the moment it is gone.
    # THE FIFTY-FOURTH AND FIFTY-FIFTH are a cloned voice of a real person (D-721,
    # `ops/hosted_voice_routes.py`): recording the speaker's consent is a legal attestation
    # about one voice, and unmarking a voice deletes that record. Both bound to the voice.
    # THE NEXT FIFTEEN are D-731's operator writes, each bound to the tenant
    # (and to the member, flag, charge, outcome, number or action it changes), and each
    # pinned by `tests/security_gates_test.py`: creating a client, inviting into one,
    # changing a member's role, recording a number, recording KYC, a feature flag, a fee
    # waiver, a fee paid offline, a payment recorded onto the wallet, ending a trial,
    # reconciling payments, buying and releasing a number, and undoing an admin assistant action.
    # ONE MORE publishes a language's reviewed spoken style (D-744,
    # `ops/spoken_style_routes.py`, `publish_confirmation`, bound to the language): it
    # republishes every live agent with the new words.
    # ONE MORE sets how many calls one client may have at once
    # (`tenancy/call_lines_routes.py`, `call_lines_confirmation`, bound to the client): more
    # lines is more calls billed at the same moment.
    # ONE MORE switches another operator's "Stay signed in" off (D-766,
    # `admin/operator_routes.py`, `operator_stay_signed_in_confirmation`, bound to the
    # operator): it ends that person's long sessions on their devices.
    # ONE MORE sets which language model one client's agents follow (D-794,
    # `agents/llm_routes.py`, `llm_default_confirmation`, bound to the client): it changes
    # what their calls cost and republishes every following live agent.
    # ONE MORE attests a cost input (D-840, `ops/engine_minute_routes.py::attest_cost_input`,
    # `cost_confirmation`, bound to the subject): a rented number's rent reaches
    # `unit_cost_paid`, the gateway fee the cost floor.
    # ONE MORE attests a provider's data-use terms for callers' speech (D-839,
    # `ops/in_call_data_use_routes.py`, `attest_confirmation`, bound to the provider): our own
    # model is switched on on the strength of it.
    # ONE MORE makes a client account paid without a payment (D-890,
    # `billing/comp_routes.py::make_paid`, `make_paid_confirmation`, bound to the client and
    # the credit added with it).
    # ONE MORE re-points an unredeemed invitation at a corrected address
    # (`admin/routes.py::resend_tenant_invitation`, `readdress_invitation_confirmation`,
    # bound to client and invitation): it mails a live owner key, as issuing one does.
    # THREE MORE on the KYC and number-handle writes (`tests/security_gates_test.py`):
    # deciding a KYC review (`compliance/kyc_admin_routes.py`, `kyc_review_confirmation`,
    # bound to client and decision) unlocks outbound and deletes the owner's ID file, as
    # `record_kyc` beside it already demanded; clearing a DigiLocker requirement
    # (`clear_digilocker_confirmation`) lifts an outbound block; recording a number's voice
    # platform handle (`admin/number_routes.py::set_engine_ref`, `engine_ref_confirmation`,
    # bound to client and number) decides which line rings the client's agent.
    # TWO MORE archive and delete a client's campaign from the console (F-10,
    # `campaigns/archive_admin_routes.py`, `archive_confirmation` / `delete_confirmation`,
    # bound to the campaign): each takes something away from the client and tells them.
    # Restoring beside them gives back, and takes no gate.
    # ONE MORE saves one list of the words the call checks listen for (G-C2,
    # `ops/call_words_routes.py`, `change_confirmation`, bound to the entry): it reaches every
    # check within a minute, and the do-not-call phrases decide which numbers can be dialled.
    # ONE MORE saves one line our own call loop says (D-1119, `ops/voice_lines_routes.py`,
    # `change_confirmation`, bound to the line and the language): a caller hears it word for word.
    # ONE MORE runs the adoption job for a client (D-1019,
    # `admin/engine_retirement_routes.py::run_retirement`, `retirement_confirmation`, bound to
    # the client; a dry run takes no gate): it changes what answers the client's numbers.
    # SIX MORE are the engine switch (D-1097). Three on the run itself
    # (`ops/engine_switch_routes.py`): start, pause and resume decide where every client's
    # calls run. Three on an engine's set-up page (`ops/engine_setup_routes.py`): making the
    # answer address changes what our phone carrier calls, trying one agent moves a client's
    # agent to another engine, and "This engine is gone" closes its records for good.
    # TWO MORE are on the new-numbers board (D-1117, `campaigns/new_number_routes.py`): sending a
    # business's papers to a phone company, and giving up a client's old number.
    # TWO MORE answer a phone company's complaint about a client's call (TRAI's UCC process,
    # `compliance/carrier_complaint_routes.py`): sending the opt-in proof
    # (`complaint_proof_confirmation`, bound to the complaint) speaks for the client to the
    # carrier and cannot be taken back; showing the callback address
    # (`COMPLAINT_ADDRESS_CONFIRMATION`) reveals the secret that proves a complaint came from
    # our carrier account.
    # ONE MORE deletes a recording held at our phone carrier
    # (`ops/carrier_recordings_routes.py`, `delete_confirmation`, bound to the recording): it is
    # gone at the carrier for good.
    # FIVE MORE act on our call loop on Pipecat Cloud (`ops/pipecat_cloud_routes.py`): creating
    # its agent, setting its instances (each warm one is billed all day), making our region the
    # organisation's default, stopping a session (`stop_confirmation`, bound to it: a call on it
    # ends with no goodbye), and syncing the loop's secret, which redeploys it.
    # ONE MORE makes or repairs our webhook at Resend and installs the signing secret it
    # answers with (`ops/webhook_routes.connect_resend`): a credential change, as `set_secret`.
    # ONE MORE sends every client's new calls to the call loop's other place
    # (`ops/loop_place_routes._ready_to_move`, `move_confirmation`, bound to the place).
    assert sites == 98, f"found {sites} step-up call sites, expected 98; the census went stale"


#: Mutating handlers under `apps/api/ops/` that deliberately take NO step-up, and why.
#:
#: One entry, and its asymmetry is the argument the route's own docstring makes: every
#: other write on that router changes what the platform authenticates with, and this one
#: STORES NOTHING — it is a read against a vendor with a value the caller already holds.
#: Demanding a typed confirmation to run a check is how operators learn to skip the check.
_OPS_WRITES_WITHOUT_STEP_UP = {
    # The four below: founder, 3 Dec 2026, "Yes, no code needed" (D-1098). Each is audited.
    ("apps/api/ops/engine_setup_routes.py", "refresh_setup_voices"): (
        "reads one engine's own voice list again into the catalogue. It changes no agent, and a "
        "voice the engine stopped listing is undone by the next reading that names it."
    ),
    ("apps/api/ops/engine_setup_routes.py", "offer_setup_voice"): (
        "puts ONE voice in the clients' picker or takes it out. An agent already on it keeps it, "
        "and the same press undoes it."
    ),
    ("apps/api/ops/engine_setup_routes.py", "check_engine_setup"): (
        "asks each account whether it answers. It places no call and stores nothing but its "
        "audit row."
    ),
    ("apps/api/ops/engine_switch_routes.py", "retry_engine_switch"): (
        "tries again the agents that a switch could not move. The switch itself took the code, "
        "and this moves no agent that was not in it."
    ),
    ("apps/api/ops/secret_routes.py", "test_secret"): (
        "probes a candidate credential against the vendor and stores nothing"
    ),
    ("apps/api/ops/routes.py", "refresh_voice_catalogue_route"): (
        "re-reads the engine account's own voice list into a cache (D-585). It sends "
        "nothing, changes no agent row and cannot move an agent off the voice it is "
        "speaking — a published agent carries its voice id on the engine. Its worst "
        "outcome is a voice leaving the picker, which is the VENDOR's statement about "
        "their account rather than ours, and is undone by pressing it again; an empty "
        "read is refused outright (`voice_catalogue_empty`) so a bad credential cannot "
        "empty it. Gating a read-and-cache would train operators to type confirmations "
        "on a harmless lever, which is what makes them worthless on `outbox/replay`, "
        "where the blast radius is other people's customer data arriving twice."
    ),
    ("apps/api/ops/routes.py", "recopy_call_recording_route"): (
        "queues the pipeline's own copy of ONE call's recording into our bucket (D-808), "
        "under the key the pipeline would have used, writing the pointer only while it is "
        "empty. It sends nothing a person did not already expect and refuses a call that is "
        "copied, erased, deleted on the platform or never connected; the hourly sweep queues "
        "the same job unprompted."
    ),
    ("apps/api/ops/hosted_voice_routes.py", "add_hosted"): (
        "marks ONE voice the sync already read as added (D-687). It arrives DISABLED, so it "
        "reaches no picker and no agent; it calls no vendor and is reversible by archiving."
    ),
    ("apps/api/ops/hosted_voice_routes.py", "set_hosted_state"): (
        "moves ONE engine-hosted voice between enabled, disabled and archived (D-687). It "
        "moves no agent off the voice it speaks, calls no vendor, and cannot bypass a price "
        "(an unattested minute is still refused by the offer seam)."
    ),
    ("apps/api/ops/hosted_voice_routes.py", "set_hosted_display_name"): (
        "renames a voice for clients (D-721). It moves no agent, calls no vendor, and is undone "
        "by renaming it back; for a cloned voice it may not contain the speaker's name."
    ),
    ("apps/api/ops/hosted_voice_routes.py", "set_hosted_voice_tags"): (
        "tags a voice's tone and gender for the clients' shelf filters (D-1053). It moves no "
        "agent, calls no vendor, is audited with the previous tags, and is undone by tagging "
        "it back."
    ),
    ("apps/api/ops/hosted_voice_routes.py", "upload_preview"): (
        "stores a short preview clip for a voice (D-687). It changes what a picker can PLAY, "
        "not what any call speaks, and a new upload replaces it."
    ),
    ("apps/api/ops/hosted_voice_routes.py", "fetch_preview"): (
        "stores the voice platform's own preview of a voice (D-687): a read from the vendor "
        "and one stored clip. A Studio preview costs a line's characters on our key, capped "
        "at 200, which is the cost of an operator listening to a voice once."
    ),
    ("apps/api/ops/spoken_style_routes.py", "change_entry"): (
        "approves, edits, adds or retires ONE spoken-style entry in the working copy (D-744). "
        "It reaches no agent and no call: only the step-up-gated publish does. It is the "
        "screen's primary action, repeated entry by entry through a review of a hundred-odd "
        "words, and it is audited and undone by the next change."
    ),
    ("apps/api/ops/speak_review_routes.py", "decide_item"): (
        "keeps, changes, removes or undoes ONE item of a language's review (D-1137), in the same "
        "working copy as `change_entry` above and for its reason: it reaches no agent and no "
        "call until the step-up-gated publish, and it is audited and undone with one press."
    ),
    ("apps/api/ops/speak_review_routes.py", "hear_line"): (
        "speaks one line of at most 200 characters on our own voice key and keeps the clip, so "
        "the same words are paid for once (D-1137). It saves nothing and reaches no agent or call."
    ),
    ("apps/api/ops/speak_review_routes.py", "suggest_item"): (
        "asks our own model for other wordings of one platform line (D-1137), bounded by the "
        "platform AI brake and metered to us. It saves nothing and reaches no agent or call."
    ),
    # The blind voice comparison (D-946).
    ("apps/api/ops/voice_comparison_routes.py", "post_round"): (
        "starts a listening round: rows in two platform tables of our own, read by operators "
        "only. It reaches no agent, call, client or price, sends nothing and speaks nothing "
        "(a clip is spoken when it is first played), and it is audited."
    ),
    ("apps/api/ops/webhook_routes.py", "test_webhook"): (
        "sends one signed, empty report to our own public address, which our receiver answers "
        "and drops. It changes nothing and is audited."
    ),
    ("apps/api/ops/loop_place_routes.py", "check_loop_place"): (
        "opens a call nobody is on at one of our own two addresses. It rings nobody, changes no "
        "setting and is audited."
    ),
    ("apps/api/ops/call_service_routes.py", "run_call_service_test"): (
        "wakes one copy of our own call loop and asks it whether our API answers. It rings "
        "nobody, changes no setting and is audited; Pipecat Cloud bills the minute it runs."
    ),
    ("apps/api/ops/loop_place_routes.py", "move_loop"): (
        "GATED, in the dependency it cannot run without: `_ready_to_move` takes the gate and asks "
        "it first, because the check after it may take a minute and must not hold a session. "
        "`loop_places_test.test_a_move_is_confirmed_checked_and_never_half_made` drives it."
    ),
    ("apps/api/ops/voice_comparison_routes.py", "post_finish"): (
        "closes a round once every pair is rated, which unlocks its reveal and CSV. It reaches "
        "no agent, call, client or price, and it is audited."
    ),
    ("apps/api/ops/voice_comparison_routes.py", "put_rating"): (
        "records one operator's rating of one pair, the screen's primary action repeated up to "
        "120 times a round. It reaches no agent, call, client or price, is audited, and a "
        "pair can be rated again until the round is finished."
    ),
}


def test_no_ops_console_write_can_ship_without_the_gate() -> None:
    """THE OTHER DIRECTION, which the census above cannot see.

    The census above catches a route that STOPS taking the gate — the count shrinks. It
    cannot catch a route that never took it: a new `POST /v1/ops/...` with no `step_up`
    parameter adds no call site, so the count is unchanged and the census stays green while
    an unconfirmed lever ships on the incident surface. That is the half of scope this
    file's title promises and did not cover.

    Scoped to `apps/api/ops/` rather than to the whole app on purpose. Step-up is not the
    right control for every mutation — a client adding a number to their OWN DNC list is
    a tenant-scoped write in the safe direction, and gating it would be theatre. What
    makes `ops/` different is that everything on it is platform-wide and operator-only:
    the big red switch, load-shed, config, secrets, the KEK re-wrap, outbox replay. An
    exemption there has to be argued in `_OPS_WRITES_WITHOUT_STEP_UP` rather than
    remembered, and adding one is a visible diff on this file.
    """
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    mutating = {"post", "put", "patch", "delete"}
    ungated: list[str] = []
    seen = 0
    for path in sorted((root / "apps" / "api" / "ops").rglob("*.py")):
        # `.as_posix()`: `_OPS_WRITES_WITHOUT_STEP_UP` is keyed on forward slashes, so a
        # `str()` here made every exemption unmatchable on Windows and the census
        # reported argued-for handlers as ungated. It failed SAFE -- over-reporting,
        # not under -- but a guard that cries wolf on a clean tree stops being read.
        rel = path.relative_to(root).as_posix()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            decorators = [
                dec.func if isinstance(dec, ast.Call) else dec for dec in node.decorator_list
            ]
            if not any(
                isinstance(dec, ast.Attribute) and dec.attr in mutating for dec in decorators
            ):
                continue
            seen += 1
            if "StepUpGate" in ast.unparse(node.args):
                continue
            if (rel, node.name) in _OPS_WRITES_WITHOUT_STEP_UP:
                continue
            ungated.append(f"{rel}::{node.name}")
    # Refuses on an empty scan for `check_wiring`'s reason: a walk that stopped matching
    # would otherwise report a clean sweep of nothing, which is how a guard dies quietly.
    assert seen, "found no mutating handlers under apps/api/ops — this walk sees nothing"
    assert not ungated, (
        "these operator-console writes take no step-up gate, so an admin session alone "
        f"can throw them: {ungated}. Add the gate, or argue the exemption in "
        "_OPS_WRITES_WITHOUT_STEP_UP with the reason."
    )


# ═══════════════ the flow that clears the refusal ═══════════════


@pytest.mark.asyncio
async def test_the_step_up_flow_restamps_the_factor_without_extending_the_session(
    operator: uuid.UUID,
) -> None:
    """The whole point: an operator refused at 3am can clear it from the screen they were
    refused on. And re-proving a factor must not become a session-renewal loop, so
    `absolute_expires_at` is carried forward rather than recomputed."""
    issued = await _session_with_factor_aged(operator, REAUTH_MAX_AGE + timedelta(minutes=5))
    stale = (await verify_session(token=issued.token, realm="admin")).require_live()

    await service.request_step_up(verified=stale, ip=None)
    async with credential_session() as session:
        code = (
            await otp.issue_challenge(
                session, purpose=service.STEP_UP, realm="admin", subject_id=operator
            )
        ).code

    rotated = await service.complete_step_up(verified=stale, code=code, ip=None)
    fresh = (await verify_session(token=rotated.token, realm="admin")).require_live()

    assert fresh.mfa_verified_at is not None
    assert datetime.now(UTC) - fresh.mfa_verified_at < timedelta(seconds=30)
    assert fresh.absolute_expires_at == stale.absolute_expires_at, (
        "re-proving a factor extended the session's absolute bound"
    )
    gate = await step_up_gate(_request({cookie_name("admin", secure=False): rotated.token}))
    gate.require(ACTION, ACTION)


@pytest.mark.asyncio
async def test_a_sign_in_code_does_not_answer_a_step_up_prompt(operator: uuid.UUID) -> None:
    """Why the purpose is separate. The purpose is inside the code's HMAC domain, so a
    `login_challenge` code presented to the step-up verifier matches no row — and the
    reverse would mean a code minted to finish signing in could lift the big red switch."""
    issued = await _session_with_factor_aged(operator, REAUTH_MAX_AGE + timedelta(minutes=1))
    stale = (await verify_session(token=issued.token, realm="admin")).require_live()
    async with credential_session() as session:
        login_code = (
            await otp.issue_challenge(
                session, purpose=service.LOGIN_CHALLENGE, realm="admin", subject_id=operator
            )
        ).code
        await otp.issue_challenge(
            session, purpose=service.STEP_UP, realm="admin", subject_id=operator
        )

    with pytest.raises(ProblemError) as caught:
        await service.complete_step_up(verified=stale, code=login_code, ip=None)
    assert caught.value.code == "invalid_second_factor"


@pytest.mark.asyncio
async def test_requesting_a_step_up_code_does_not_retire_a_pending_sign_in_code(
    operator: uuid.UUID,
) -> None:
    """The other direction of the same separation, and the one that would have been a live
    bug: an operator mid-way through typing their sign-in code must not have it silently
    retired by a step-up request from another tab."""
    issued = await _session_with_factor_aged(operator, timedelta(seconds=5))
    live = (await verify_session(token=issued.token, realm="admin")).require_live()
    async with credential_session() as session:
        await otp.issue_challenge(
            session, purpose=service.LOGIN_CHALLENGE, realm="admin", subject_id=operator
        )

    await service.request_step_up(verified=live, ip=None)

    async with credential_session() as session:
        still_live = (
            await session.execute(
                text(
                    "SELECT count(*) FROM auth_otp_challenges WHERE subject_id = :s "
                    "AND purpose = :p AND consumed_at IS NULL"
                ),
                {"s": operator, "p": service.LOGIN_CHALLENGE},
            )
        ).scalar()
    assert still_live == 1


@pytest.mark.asyncio
async def test_a_step_up_request_records_where_it_came_from(operator: uuid.UUID) -> None:
    """SEC-COMP §5 asks every audit row for "actor, tenant, at, ip". The service used to
    hand the authentication ledger `ip=None` although its route held the request, so every
    `auth.step_up_requested` row -- the first half of lifting the big red switch -- placed
    the operator nowhere."""
    issued = await _session_with_factor_aged(operator, REAUTH_MAX_AGE + timedelta(minutes=5))
    peer = f"2001:db8:{uuid.uuid4().hex[:4]}:{uuid.uuid4().hex[:4]}::1"
    async with AsyncClient(
        transport=ASGITransport(app=app, client=(peer, 12345)),
        base_url="https://api.whybvoice.com",
    ) as http:
        response = await http.post(
            "/v1/auth/admin/step-up",
            cookies={cookie_name("admin", secure=True): issued.token},
        )
    assert response.status_code == 202, response.text
    async with untenanted_session() as session:
        recorded = (
            await session.execute(
                text(
                    "SELECT ip FROM audit_log WHERE action = 'auth.step_up_requested' "
                    "AND object_id = :s"
                ),
                {"s": str(operator)},
            )
        ).scalar_one()
    assert recorded == peer


def test_the_window_is_never_the_loosest_clock_in_the_request() -> None:
    """Step-up may equal the idle bound (D-473) but must never exceed either session bound.

    THIS TEST USED TO ASSERT A STRICT `>`, on the reasoning that a window "at or above the
    idle bound would be satisfied by every session that is live at all — a control that
    never fires". That reasoning is wrong and D-473 records why: `mfa_verified_at` is
    stamped when a factor is PROVED and is never refreshed by activity, so a session in
    its fourth hour carries a four-hour-old stamp and is challenged by any window shorter
    than four hours. Equality with the idle bound costs the first half hour after each
    proof, not the control's ability to fire.

    What genuinely must hold is the weaker statement the old one was reaching for: a
    step-up window LONGER than a session bound would be a gate the session outlives, i.e.
    a per-action control that no living session could ever fail. `<=` on idle, and
    strictly `<` on absolute, is exactly that line — and it is what would fail if somebody
    widened this constant again without weighing it against the session it guards.
    """
    from apps.api.authn.sessions import REALM_TIMEOUTS

    assert REALM_TIMEOUTS["admin"].idle >= REAUTH_MAX_AGE
    assert REALM_TIMEOUTS["admin"].absolute > REAUTH_MAX_AGE
    assert COOKIE_NAMES["admin"].startswith("__Host-")


def test_a_route_that_declares_the_gate_cannot_forget_to_ask_it_anything() -> None:
    """The census above runs one way only, and this is the other way.

    `test_every_dangerous_mutation_takes_the_composed_gate_rather_than_half_of_it` walks
    from each `step_up.require(...)` CALL to the declaration and counts the sites. What it
    cannot see is the opposite mistake: a handler that takes `StepUpGate` in its signature
    and never calls `.require()` on it. The count does not move — the declaration is still
    there and the other twenty-nine calls are still there — the route still resolves the
    admin session before the body runs, and NOTHING gates the mutation. Reading the
    handler is the only way to tell, which is exactly the shape `core/rbac.py` refuses to
    rely on for permissions: "declaring is not enforcing. `permission_meta()` writes a
    string; the lock is `requires()`."

    So the parameter has to be USED. Walked over the whole of `apps/api` rather than a
    list of route modules, because a seventh module taking the gate is precisely the case
    a hand-maintained list misses.
    """
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "apps" / "api"
    checked = 0
    unasked: list[str] = []
    for path in sorted(root.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        if "StepUpGate" not in source:
            continue
        tree = ast.parse(source, filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            gated = [
                arg.arg
                for arg in [*node.args.args, *node.args.kwonlyargs]
                if arg.annotation is not None
                and "StepUpGate" in (ast.get_source_segment(source, arg.annotation) or "")
            ]
            if not gated:
                continue
            checked += 1
            body = ast.get_source_segment(source, node) or ""
            if not any(f"{name}.require(" in body for name in gated):
                unasked.append(f"{path.name}::{node.name}")

    assert checked, "nothing in apps/api takes StepUpGate — this census has lost its subject"
    assert not unasked, (
        f"{unasked} declare `StepUpGate` and never call `.require(...)` on it. Resolving "
        "the gate reads the admin session and refuses nothing; the mutation ships "
        "ungated while both the declaration and the sibling census still look right."
    )


async def test_a_second_step_up_code_inside_the_cooldown_is_refused_not_mailed(
    operator: uuid.UUID,
) -> None:
    """Every request mailed a code, bounded only by the 20/min `auth` profile. It now has
    the sign-in resend's one-a-minute cooldown, as a 429 with `Retry-After`."""
    from apps.api.core.errors import ProblemError

    issued = await _session_with_factor_aged(operator, REAUTH_MAX_AGE + timedelta(minutes=5))
    stale = (await verify_session(token=issued.token, realm="admin")).require_live()
    await service.request_step_up(verified=stale, ip=None)
    with pytest.raises(ProblemError) as refused:
        await service.request_step_up(verified=stale, ip=None)
    assert refused.value.code == "resend_too_soon"
    assert refused.value.headers.get("Retry-After")
