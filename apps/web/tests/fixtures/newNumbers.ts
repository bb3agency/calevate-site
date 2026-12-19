import type {
  ClientJourney,
  JourneyDetail,
  JourneyStep,
  NewNumber,
} from "@/lib/api/newNumbers";

/** D-1117: a client's place on the way to its new number, as the two screens read it. */

const TURN: Record<JourneyStep, ClientJourney["turn"]> = {
  business: "client",
  review: "operator",
  certificate: "client",
  send: "operator",
  approval: "carrier",
  fix: "operator",
  number: "operator",
  confirm: "client",
  switch: "operator",
  line: "client",
  callers: "client",
  release: "operator",
  done: "nobody",
};

export function journey(
  id: string,
  client: string,
  step: JourneyStep,
  over: Partial<ClientJourney> = {},
): ClientJourney {
  return {
    tenant_id: id,
    client,
    step,
    turn: TURN[step],
    engine: "pipecat",
    account: "plivo",
    account_label: "Plivo",
    sends: true,
    can_send: step === "send" || step === "fix",
    kyc_status: "verified",
    application: null,
    in_own_name: false,
    new_numbers: [],
    old_numbers: [{ id: `${id}-old`, e164: "+918035001234", held_by: "Exotel", answers: true }],
    certificate_wanted: null,
    certificate_came: false,
    note: null,
    told_at: null,
    can_change_engine: false,
    ...over,
  };
}

export const REJECTED = journey("t3", "Lakshmi Traders", "fix", {
  application: {
    status: "rejected",
    reference: "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
    by_hand: false,
    by_itself: false,
    reason: "Business name differs from the certificate.",
    sent_at: "2026-12-03T05:30:00Z",
    checked_at: "2026-12-03T05:45:00Z",
  },
});

export const JOURNEYS: ClientJourney[] = [
  REJECTED,
  journey("t1", "Sri Clinic", "send"),
  journey("t2", "Asha Motors", "business"),
  journey("t4", "Vani Schools", "business"),
  journey("t5", "Kiran Estates", "callers", {
    in_own_name: true,
    told_at: "2026-12-02T05:30:00Z",
    new_numbers: [{ id: "n5", e164: "+918047110001", held_by: "Our own call loop", answers: true }],
  }),
];

export function detailOf(client: ClientJourney, over: Partial<JourneyDetail> = {}): JourneyDetail {
  return {
    journey: client,
    legal_name: `${client.client} Private Limited`,
    owner_name: "Asha Rao",
    gstin: "36ABCDE1234F1Z5",
    papers: [{ id: "d1", kind: "gst", filename: "gst.pdf", content_type: "application/pdf" }],
    wanted: [
      { name: "Registration Certificate", certificate: "registration", must: false, on_file: false },
      { name: "GST Certificate", certificate: "gst", must: false, on_file: true },
    ],
    ...over,
  };
}

export function newNumber(step: NewNumber["step"], over: Partial<NewNumber> = {}): NewNumber {
  return {
    step,
    e164: null,
    old_numbers: ["+918035001234"],
    note: null,
    certificate: null,
    forwarded: [],
    inr_per_month: "499.00",
    ...over,
  };
}
