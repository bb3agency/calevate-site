import type { AdminBusinessProfile, BusinessProfile, ProfileWording } from "@/lib/api/businessProfile";
import type { UnfinishedOnboarding } from "@/lib/api/onboarding";

/** The wording a business reads before its own is written (`profile_wording.NEUTRAL`). */
export const NEUTRAL_WORDING: ProfileWording = {
  offer_label: "Service",
  price_label: "Price",
  offers_hint: "What callers can ask about. Add a price where you give one.",
  booking_title: "How do callers go ahead?",
  booking_hint: "What a caller should know before they book, buy or sign up.",
  examples: {
    branch_label: null,
    offer_name: null,
    offer_price: null,
    offer_note: null,
    faq_question: null,
    staff_name: null,
    staff_spoken: null,
    staff_role: null,
    booking_rules: null,
    contact_name: null,
  },
  drafted: false,
};

/**
 * A business profile as `GET /v1/business-profile` answers it (D-695): every setup step
 * answered and nothing blocking, so a screen that shows the setup checklist or the go-live
 * blockers renders neither unless the test is about them.
 */
export function businessProfileFixture(over: Partial<BusinessProfile> = {}): BusinessProfile {
  return {
    business_name: "Sri Clinic",
    legal_name: null,
    wording: NEUTRAL_WORDING,
    hours: [{ day: "mon", opens: "09:00", closes: "18:00", closed: false }],
    branches: [{ label: "Main", address: "1 Test Road, Hyderabad" }],
    services: [{ name: "Consultation", price_inr: "500", notes: null }],
    faqs: [],
    staff: [],
    booking_rules: null,
    facts: [],
    fact_slots: [],
    contacts: [{ id: "c1", label: "Front desk", phone_e164: "+919000000999", note: null }],
    languages: ["te-IN"],
    setup: {
      steps: (["hours", "branches", "services", "faqs", "staff", "booking", "contacts", "languages"] as const).map(
        (id) => ({ id, state: "done" as const }),
      ),
      started: true,
      dismissed: false,
      complete: true,
      on_dashboard: false,
      nudges: [],
    },
    blockers: [],
    required_steps: ["hours", "branches", "services", "contacts"],
    updated_at: null,
    agents_updated: null,
    ...over,
  };
}

/** The unfinished-onboardings list, empty: no account is waiting on an owner. */
export const NO_UNFINISHED: UnfinishedOnboarding[] = [];

/** `GET /v1/admin/tenants/{id}/owner-status` for an account its owner has joined. */
export const OWNER_JOINED = { owner_present: true, invite_pending: false };

/** The operator console's read of the same profile. */
export function adminBusinessProfileFixture(): AdminBusinessProfile {
  return { ...businessProfileFixture(), merge_notes: [] };
}
