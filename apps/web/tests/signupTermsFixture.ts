import type { SignupTerms } from "@/lib/api/signup";

/** `GET /v1/public/signup-terms`, shaped as the server sends it. */
export const SIGNUP_TERMS_FIXTURE: SignupTerms = {
  documents: [
    { slug: "privacy", title: "Privacy Policy", href: "/legal/privacy", version: "28" },
    { slug: "terms", title: "Terms of Service", href: "/legal/terms", version: "19" },
    { slug: "acceptable-use", title: "Acceptable Use", href: "/legal/acceptable-use", version: "7" },
    { slug: "dpa", title: "Data Processing Addendum", href: "/legal/dpa", version: "18" },
  ],
  acceptance_statement:
    "I accept the Terms of Service, the Privacy Policy, the Data Processing Addendum and the " +
    "Acceptable Use Policy on behalf of this business, and I confirm I am authorised to do so.",
  acceptance_statement_version: "1",
  pledge_version: 2,
  pledge_text: "No cold calls. We call only people who already deal with us.\n\nHow your calls are placed.",
  pledge_text_sha256: "a".repeat(64),
};
