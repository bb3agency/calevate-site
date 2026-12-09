"""Which calls are one person's, for an erasure and for an access export alike.

A forwarded call can show the business's own number in place of the caller's
(`calls.caller_id_hidden`, D-746), so a person's calls are not only the ones their number is on.
One that gave a call-back number is found by it twice: through the lead the pipeline filed the
call under, and by the number itself in what the call captured, because the lead's own retention
can have removed its number while the transcript is still held.

Such a call is never matched by the `from_e164` it carries: that is the business's own number
(often the owner's mobile), and a request for it would otherwise disclose or destroy every
forwarded caller's conversation.

A number the account has held with us (`phone_numbers`, released rows too) is matched only as
the call's other party, inbound from it or outbound to it (D-1123): as `to_e164` of an inbound
call or `from_e164` of a placed one it was the business's line, on every caller's call. A
released number is still accepted, because it may be a person's now; one still held is refused
before this runs (D-1103).
"""

from __future__ import annotations

from typing import Final

_HELD: Final = "EXISTS (SELECT 1 FROM phone_numbers held WHERE held.e164 = :phone)"

#: A predicate over `calls c`, binding `:phone` (E.164). Runs in the tenant's session.
SUBJECT_CALLS_SQL: Final = (
    "((c.from_e164 = :phone AND NOT c.caller_id_hidden "
    f"AND (c.direction = 'inbound' OR NOT {_HELD})) "
    f"OR (c.to_e164 = :phone AND (c.direction <> 'inbound' OR NOT {_HELD})) "
    "OR c.lead_id IN (SELECT l.id FROM leads l WHERE l.phone_e164 = :phone) "
    "OR (c.caller_id_hidden AND EXISTS (SELECT 1 FROM call_extractions g WHERE g.call_id = c.id "
    "AND right(regexp_replace(g.data ->> 'other_number', '[^0-9]', '', 'g'), 10) "
    "= right(:phone, 10))))"
)

__all__ = ["SUBJECT_CALLS_SQL"]
