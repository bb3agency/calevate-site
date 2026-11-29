/**
 * The business types signup offers, for `/business-types` (master plan W11.3, D-1056).
 *
 * `key`, `label` and `fields` are `calevate_shared/verticals.json` VERBATIM and in its order;
 * `tests/estatePages.test.tsx` reads that file and diffs. The value of the field list to a
 * reader is that it is the first screen of their agent, so a nicer label here would be a
 * small lie that shows on the day they sign in. `calls` is an illustration of what such a
 * business's callers ring about, and the page says so.
 *
 * ONE PAGE FOR ALL OF THEM, NOT A PAGE EACH. Google's spam policies name "substantially
 * similar pages that are closer to search results than a clearly defined, browseable
 * hierarchy" as doorway abuse and "many pages ... without adding value" as scaled content
 * abuse (developers.google.com/search/docs/essentials/spam-policies, read 28 Nov 2026).
 * Pages that differ only by a five-item field list would be exactly that, so the types are
 * sections of one page and only the five jobs, which differ in what the product does, get
 * pages of their own.
 */
export interface BusinessTypeCopy {
  readonly key: string;
  readonly label: string;
  readonly fields: readonly string[];
  /** What callers of such a business ring about. Illustrative. */
  readonly calls: string;
  /** One fact about how the product treats this type, when there is one. */
  readonly note?: string;
}

/** The details every lead carries whatever the type (`calevate_shared/lead_fields`). */
export const CORE_FIELDS: readonly string[] = [
  "Name",
  "What they want",
  "Preferred time",
  "Other number",
  "Language",
  "Notes",
];

export const BUSINESS_TYPE_COPY: readonly BusinessTypeCopy[] = [
  {
    key: "retail",
    label: "Shop, food or produce",
    fields: ["Product", "Quantity", "Pickup or delivery", "Delivery area", "Asked the price"],
    calls: "Whether an item is in, how much of it, and whether it can be sent to their area.",
  },
  {
    key: "restaurant",
    label: "Restaurant, cafe or caterer",
    fields: ["Booking or order", "People", "Dishes asked about", "Occasion", "Delivery area"],
    calls: "A table for tonight, food to collect or deliver, or catering for an event.",
  },
  {
    key: "local_services",
    label: "Home or local service",
    fields: ["Service wanted", "Where", "Area", "Preferred staff", "Slot agreed"],
    calls: "A repair or a service at home or at the shop, a favourite person to do it, and a time.",
  },
  {
    key: "salon",
    label: "Salon, spa or beauty",
    fields: ["Service", "Preferred stylist", "Where", "People", "Slot agreed"],
    calls: "A service, a favourite stylist, at the salon or at home, and a time.",
  },
  {
    key: "automobile",
    label: "Automobile or repairs",
    fields: ["Vehicle", "Vehicle type", "Work needed", "Registration", "Pickup needed"],
    calls: "What is wrong with the vehicle, its number, and whether someone can collect it.",
  },
  {
    key: "clinic",
    label: "Clinic or health",
    fields: ["Symptom / reason", "Preferred doctor", "Urgency", "Preferred slot", "Insurance"],
    calls: "Why they want to be seen, how soon, and which doctor.",
    note: "An agent for a health business never remembers a caller from one call to the next.",
  },
  {
    key: "real_estate",
    label: "Real estate",
    fields: ["Budget (lakhs)", "Location", "BHK", "Timeline", "Site visit"],
    calls: "A budget, a locality, the size of home, and when they could see it.",
  },
  {
    key: "insurance",
    label: "Insurance",
    fields: ["Policy type", "Sum assured", "Renewal due", "Existing insurer"],
    calls: "A policy coming up for renewal, the cover they want, and who insures them now.",
    note: "A renewal date captured on a call can start a reminder before it.",
  },
  {
    key: "education",
    label: "Education or coaching",
    fields: ["Course", "Class / year", "Fee concern", "Demo booked"],
    calls: "Which course, for which class, what it costs, and a demo class.",
  },
  {
    key: "agriculture",
    label: "Farming or agri business",
    fields: ["Crop", "Need", "Land (acres)", "Village / district"],
    calls: "Seeds, inputs or advice for a crop, selling produce, or help with the service.",
  },
  {
    key: "online_service",
    label: "App, software or online service",
    fields: ["Needs help with", "Account", "Device", "Sorted on the call"],
    calls: "Getting signed up, getting started, a plan, or something that is not working.",
  },
  {
    key: "hospitality",
    label: "Hotel, stay or travel",
    fields: ["Booking for", "Date", "Guests", "Special request", "Booking agreed"],
    calls: "A room, a stay or a trip, for which day, and for how many people.",
  },
  {
    key: "finance",
    label: "Loans or finance",
    fields: ["Loan type", "Amount (lakhs)", "Works as", "City", "Advisor call agreed"],
    calls: "Which loan, how much, the documents needed, and a call with an advisor.",
  },
  {
    key: "professional_services",
    label: "Legal, accounts or consulting",
    fields: ["Service needed", "How soon", "New client", "Meeting agreed"],
    calls: "A filing, a registration or advice they need, how soon, and a meeting.",
  },
  {
    key: "fitness",
    label: "Gym, yoga or fitness",
    fields: ["Goal", "Membership", "Experience", "Trial agreed"],
    calls: "Timings, a membership, a trainer, and a trial session.",
  },
  {
    key: "custom",
    label: "Something else",
    fields: [],
    calls: "Whatever your callers ask about.",
    note:
      "Its details are drafted once from your business’s own description, and you can " +
      "change them.",
  },
];
