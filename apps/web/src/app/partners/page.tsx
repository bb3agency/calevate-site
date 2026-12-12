import type { Metadata } from "next";
import Link from "next/link";

import { Band, Chapter, HOME } from "@/components/marketing/home/band";
import { ClosingCta, INLINE_LINK, MarketingPage } from "@/components/marketing/pageShell";
import { JumpLinks, PageHero } from "@/components/marketing/why/pageHero";
import { fetchPartnerTerms, type PartnerTerms } from "@/lib/api/partners";
import { formatPayableINR } from "@/lib/numberDisplay";
import { publicPageMetadata } from "@/lib/seo/metadata";

/**
 * `/partners` — the partner programme and its published terms (master plan W11.4, D-1055).
 *
 * THE REWARD IS THE FOUNDER'S FIGURE AND THIS PAGE TYPES NONE. It is read at request time
 * from `GET /v1/public/partner-terms`, which carries `Settings.partner_referral_reward_inr`
 * (no default). Null, or unreadable, and the page says the reward is being finalised and
 * prints no amount anywhere; `tests/partnersPage.test.tsx` holds both directions.
 *
 * Every rule below is what the code does: attribution only at signup
 * (`tenancy/signup.create_self_serve_tenant`), one reward per referred business on its first
 * payment (`billing/first_payment` + the `referral-<id>` grant reference), never for your own
 * business (`referrals.resolve_partner_code`), credit at list rates with no cash value
 * (`credit_routes.record_grant`, `/legal/refunds` §3), the amount in force when it is credited
 * (`platform_config` rule for the setting). No sub-accounts or white-label exist, so the page
 * offers the team invitation that does.
 */
export const metadata: Metadata = publicPageMetadata({
  path: "/partners",
  title: "Partner programme — WHYB Voice",
  description:
    "Refer a business to WHYB Voice and receive calling credit when it first pays. How the " +
    "link works, what counts, and the programme's terms.",
});

const SECTIONS = [
  { href: "#how", label: "How it works" },
  { href: "#reward", label: "The reward" },
  { href: "#terms", label: "Terms" },
] as const;

function rewardSentence(terms: PartnerTerms | null): string {
  if (terms?.reward_inr) {
    return (
      `${formatPayableINR(terms.reward_inr)} of calling credit on your account for each ` +
      "business you refer, when it makes its first payment."
    );
  }
  return (
    "Rewards are being finalised. Referrals made through a link are recorded from today; the " +
    "amount will be published here before any is credited."
  );
}

const HOW: readonly { title: string; body: string }[] = [
  {
    title: "Make your link",
    body:
      "The owner of any WHYB Voice business account makes a partner link on the billing screen. " +
      "It carries a code that names your business and never changes.",
  },
  {
    title: "Share it",
    body:
      "A business that signs up through your link, or types your code when it signs up, is " +
      "recorded as referred by you. It cannot be added afterwards.",
  },
  {
    title: "Help them set up",
    body:
      "If the business wants you to build its agents, it invites you to its account as a team " +
      "member. There are no sub-accounts or white-label accounts.",
  },
];

export default async function PartnersPage() {
  const terms = await fetchPartnerTerms();
  const minimum = terms ? formatPayableINR(terms.min_first_payment_inr) : null;
  const TERMS: readonly string[] = [
    "Anyone with a WHYB Voice business account may take part. The account’s owner makes the link.",
    "A business counts as referred only if it signs up through your link or gives your code at signup.",
    minimum
      ? `The reward is earned once per referred business, on its first payment of at least ${minimum}.`
      : "The reward is earned once per referred business, on its first payment of at least the smallest top-up.",
    "Credit we give free, or a business made paid without a payment, does not count as a payment.",
    "A business cannot refer itself, nor one its signing-up person already belongs to.",
    "The reward is calling credit on your own account, spent at the list rates. It is not cash, has no cash value and is not refundable, as the refund policy says of credit we grant.",
    "The reward is the amount published here when it is credited. A change applies to rewards credited after it.",
    "We may refuse or reverse a reward earned through a payment that was refunded, disputed or made to game the programme.",
  ];

  return (
    <MarketingPage>
      <PageHero
        label="Partner programme"
        title="Refer a business, earn calling credit"
        lede="For agencies, consultants and anyone who sets up phone agents for other businesses. Share your link; when a business you referred first pays, your account is credited."
        nav={<JumpLinks links={SECTIONS} />}
      />

      <Chapter tone="app">
        <Band id="how" eyebrow="How it works" title="Three steps, all in the product">
          <ol className={`${HOME.contentGap} grid ${HOME.itemGap} md:grid-cols-3`}>
            {HOW.map((step) => (
              <li key={step.title} className={HOME.panel}>
                <h3 className={`${HOME.itemTitle} font-semibold text-ink`}>{step.title}</h3>
                <p className={`mt-2 text-pretty text-ink-muted ${HOME.bodySm}`}>{step.body}</p>
              </li>
            ))}
          </ol>
        </Band>
      </Chapter>

      <Chapter tone="brand">
        <Band id="reward" eyebrow="The reward" title="Paid as calling credit">
          <p className={`${HOME.ledeGap} max-w-3xl text-pretty text-ink ${HOME.body}`}>
            {rewardSentence(terms)}
          </p>
        </Band>
      </Chapter>

      <Chapter tone="app">
        <Band id="terms" eyebrow="Terms" title="The programme’s terms">
          <ol className={`${HOME.contentGap} max-w-4xl list-decimal space-y-3 pl-6 text-pretty text-ink ${HOME.bodySm}`}>
            {TERMS.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ol>
          <p className={`mt-8 max-w-3xl text-pretty text-ink-muted ${HOME.bodySm}`}>
            Everything else about your account is in the{" "}
            <Link href="/legal/terms" className={INLINE_LINK}>
              terms of service
            </Link>{" "}
            and the{" "}
            <Link href="/legal/refunds" className={INLINE_LINK}>
              refund policy
            </Link>
            .
          </p>
        </Band>
      </Chapter>

      <ClosingCta line="Start with your own business account" />
    </MarketingPage>
  );
}
