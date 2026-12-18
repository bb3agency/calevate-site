import type { ComponentType } from "react";

import { PipIcon } from "@/components/illustration/pip";
import {
  ArrowLeftRight,
  AudioLines,
  BadgeCheck,
  BellRing,
  Building2,
  CalendarClock,
  CreditCard,
  ClipboardCheck,
  Coins,
  Gauge,
  Headphones,
  HeartPulse,
  CirclePause,
  Ear,
  KeyRound,
  Languages,
  Megaphone,
  MessageCircle,
  MessageSquareText,
  MessageSquareWarning,
  PhoneCall,
  PhoneIncoming,
  PhoneOff,
  ShieldAlert,
  ShieldUser,
  SlidersHorizontal,
  Stethoscope,
  ThumbsUp,
  UserPlus,
} from "lucide-react";

/**
 * The admin console's page list: the sidebar renders it, the header title is derived from
 * it, and the command palette offers it. It lives outside `layout.tsx` because a route file
 * may export only Next's own conventions (D-196), and the palette needs the same list.
 */

export interface NavItem {
  href: string;
  label: string;
  icon: ComponentType<{ className?: string }>;
  /**
   * The permission the screen behind this entry actually needs — the one its own routes
   * declare (`openapi_extra=permission_meta(...)`), not a guess about seniority.
   */
  permission: string;
  /** What the entry lets you do, completing "…so you cannot ___" in the refusal. */
  action: string;
  /**
   * ABSENT for a session that may not use it, rather than shown and dead — the ONE
   * exception to this shell's standing doctrine, and `renderItem` argues why it is
   * granted to exactly one surface.
   *
   * It also inverts which side of the unknown the entry falls on: a hidden entry is
   * rendered on `allowed` (the server has SAID yes) rather than on `!refused`, because
   * `refused` is false while the identity read is in flight and after it fails — so
   * keying on it would show this entry to every normal admin for the whole of that
   * window, which is exactly what the flag exists to prevent.
   */
  hideUnlessAllowed?: true;
}

export interface NavGroup {
  /** Null for the everyday group, which carries no heading and never folds. */
  heading: string | null;
  /** Closed until the operator opens it; their choice is remembered (`navFolds.ts`). */
  startsFolded?: true;
  items: NavItem[];
}

/**
 * ONE list. The sidebar renders it and the header title is derived from it, so a screen
 * that is renamed cannot keep its old name in the header — the defect a second copy
 * always eventually produces.
 *
 * The health board and the hold queue sit beside Clients rather than being reachable only
 * from a client row, and for the same reason in both cases: the account quietly failing,
 * or held on a gate nobody has looked at, is precisely the one nobody navigates to
 * (`admin/health.py`, `admin/holds.py`). Discovery must not depend on already knowing
 * which client to open.
 *
 * GROUPED BY WHAT AN OPERATOR SITS DOWN TO DO, and only the two groups opened every day start
 * open: the client work (with the queues where a client waits on us) and the platform's own state.
 * Operations is in the open one because it holds the outbound halt. The other groups start
 * folded, so the open list fits a laptop screen without scrolling.
 *
 * `apps/api/copilot/admin_screens.py` repeats this list for Pip ("under <group> in the left
 * sidebar"); its test reads this file, so change the two together.
 *
 * Each entry carries the PERMISSION its screen needs, taken from the routes that screen
 * calls: the directory and the wizard are `admin:tenants` (`admin/routes.py`), the health
 * board and the hold queue are `org:read` (their modules argue why a read of a work list
 * is not the authority to act on it), and Operations is `ops:manage` — which only
 * `superadmin` holds (`core/rbac.py`), so every route that screen calls refuses an
 * `operator`. That entry is the reason this list grew a permission column at all: it was
 * offered to every admin role, and an operator following it got a page that is nothing
 * but a 403.
 */
export const ADMIN_NAV: NavGroup[] = [
  {
    heading: null,
    items: [
      {
        href: "/admin",
        label: "Clients",
        icon: Building2,
        permission: "admin:tenants",
        action: "open the client directory",
      },
      {
        href: "/admin/new",
        label: "New client",
        icon: UserPlus,
        permission: "admin:tenants",
        action: "create clients",
      },
      {
        href: "/admin/health",
        label: "Client health",
        icon: HeartPulse,
        permission: "org:read",
        action: "open the client health board",
      },
      {
        href: "/admin/holds",
        label: "Held accounts",
        icon: CirclePause,
        permission: "org:read",
        action: "open the hold queue",
      },
      {
        href: "/admin/kyc-reviews",
        label: "Identity reviews",
        icon: BadgeCheck,
        permission: "admin:tenants",
        action: "open the identity review queue",
      },
      {
        // Complaints the phone company forwarded about a client's calls (TRAI's UCC process):
        // proof is due within seven days.
        href: "/admin/call-complaints",
        label: "Call complaints",
        icon: ShieldAlert,
        permission: "admin:tenants",
        action: "answer call complaints",
      },
      {
        // D-1117: every client on the way to its new number, and the one next action for each.
        href: "/admin/new-numbers",
        label: "New numbers",
        icon: PhoneIncoming,
        permission: "admin:tenants",
        action: "open the clients getting a new number",
      },
      {
        // D-941 amended: the numbers clients authorised us to register with the telephone
        // company, and whether we have. `org:read` is what the board's GET carries
        // (`compliance/a2p_filing_routes.py`); marking filed asks `admin:tenants` on the page.
        href: "/admin/calling-numbers",
        label: "Calling numbers",
        icon: PhoneCall,
        permission: "org:read",
        action: "open the calling numbers to file",
      },
      {
        // D-699: Razorpay set-up, disputes, reconciliation and recent payments. Refunds stay
        // on each client's credits page.
        href: "/admin/payments",
        label: "Payments",
        icon: CreditCard,
        permission: "org:read",
        action: "see payments",
      },
      {
        // The money twin of the health board, shown in the same always-open group: one
        // answers "which client is broken", this answers "which client is costing us
        // money", and an operator opening the console in the morning wants both.
        // `billing:read` is what `GET /v1/admin/spend` requires — the same permission the
        // per-client margin card needs — so an admin role without it meets a sentence
        // here rather than a 403 on the page.
        href: "/admin/spend",
        label: "Money board",
        icon: Coins,
        permission: "billing:read",
        action: "open the fleet money board",
      },
      {
        href: "/admin/assistant",
        label: "Pip",
        icon: PipIcon,
        permission: "copilot:admin",
        action: "open Pip's page",
      },
    ],
  },
  {
    heading: "Running the platform",
    items: [
      {
        href: "/admin/ops",
        label: "Operations",
        icon: SlidersHorizontal,
        permission: "ops:manage",
        action: "open the operations console",
      },
      {
        // THE ALERT BOARD (D-591). Its own entry, and this one is not a convenience: until
        // it existed the ONLY place an alarm had ever been readable was the founder's
        // inbox, every code mailed, and an inbox cannot answer "is anything broken right
        // now" — it sorts by arrival. Now only the loudest rung emails and every other
        // alarm is here and nowhere else, so an entry buried inside Operations would be a
        // screen nobody could find holding the only copy of most of what goes wrong.
        //
        // ABOVE the response-time report, because it is the one an operator opens when
        // something is wrong rather than when they are curious.
        //
        // `ops:manage` is the permission the route carries (`apps/api/ops/routes.py`).
        href: "/admin/ops/alerts",
        label: "Alerts",
        icon: BellRing,
        permission: "ops:manage",
        action: "read what the platform has raised alarms about",
      },
      {
        // The auto-healer (D-701): what it repaired, what it is holding, what needs a
        // person, and its kill switches. Next to Alerts because most alarms now open an
        // incident here.
        href: "/admin/ops/healer",
        label: "Auto-healer",
        icon: Stethoscope,
        permission: "ops:manage",
        action: "read and steer the auto-healer",
      },
      {
        // Its own entry: somebody paging on a slow call is not going to scroll the platform
        // switches to find it.
        href: "/admin/ops/reply-times",
        label: "Voice response time",
        icon: Gauge,
        permission: "ops:manage",
        action: "read the voice response-time report",
      },
    ],
  },
  {
    heading: "Calls and quality",
    startsFolded: true,
    items: [
      {
        href: "/admin/qa-sampling",
        label: "Call quality checks",
        icon: ClipboardCheck,
        permission: "org:read",
        action: "open the call quality checks",
      },
      {
        // D-949: what agents got wrong on real calls, by kind, and marking the platform rule
        // behind one fixed. `ops:manage`, as both routes (`agents/call_mistake_routes.py`).
        href: "/admin/ops/call-mistakes",
        label: "Call mistakes",
        icon: MessageSquareWarning,
        permission: "ops:manage",
        action: "read and mark the call mistakes",
      },
      {
        // D-944: the fleet's weekly reply speed by language, the data a public page would
        // use. Nothing public shows it while `public_quality_page_enabled` is off.
        href: "/admin/ops/reply-speed",
        label: "Reply speed by language",
        icon: Languages,
        permission: "ops:manage",
        action: "read the reply speed by language",
      },
      {
        // D-937: how Pip's answers went, by area and tool, with answers to review.
        href: "/admin/ops/pip-quality",
        label: "Pip quality",
        icon: ThumbsUp,
        permission: "ops:manage",
        action: "read Pip's quality scores",
      },
    ],
  },
  {
    heading: "How agents speak",
    startsFolded: true,
    items: [
      {
        // WHICH VOICES THIS PLATFORM OFFERS (D-588, and the ADD form that replaced its
        // curation screen — D-590). Its own entry rather than a panel on
        // Operations, for the do-not-call list's reason — discovery — and one of its own.
        // The founder asked for a "Voices section" by name; and the operator who has just
        // cloned a voice on the voice platform is looking for the place that makes it
        // selectable, not scrolling a screen of incident switches to find it. The
        // longest-match title rule below means `/admin/ops/voices` keeps this name instead
        // of inheriting "Operations".
        //
        // `ops:manage` is the permission every route the screen calls carries
        // (`apps/api/ops/hosted_voice_routes.py`, and the refresh in `ops/routes.py`).
        href: "/admin/ops/voices",
        label: "Voices",
        icon: AudioLines,
        permission: "ops:manage",
        action: "add and manage the voices this platform offers",
      },
      {
        // The blind Cartesia / Sarvam listening test that decides Studio's voice provider
        // (D-946). `ops:manage`, as every route it calls (`ops/voice_comparison_routes.py`).
        href: "/admin/ops/voice-comparison",
        label: "Voice comparison",
        icon: Headphones,
        permission: "ops:manage",
        action: "run the blind voice comparison",
        hideUnlessAllowed: true,
      },
      {
        // How agents speak each language (D-744): the founder reviews the spoken-style table
        // here and publishes it to live agents. `ops:manage` is what every route the screen
        // calls carries (`apps/api/ops/spoken_style_routes.py`).
        href: "/admin/ops/spoken-style",
        label: "Spoken style",
        icon: Languages,
        permission: "ops:manage",
        action: "review how agents speak each language",
      },
      {
        // The words the call checks listen for (G-C2): the founder writes and corrects them
        // here, and every check uses a save within a minute. `ops:manage` is what every route
        // the screen calls carries (`apps/api/ops/call_words_routes.py`).
        href: "/admin/ops/call-words",
        label: "Call words",
        icon: Ear,
        permission: "ops:manage",
        action: "change the words the call checks listen for",
      },
      {
        // The fixed lines agents say and what our own call loop says when a call fails (D-1119),
        // written by the founder in each language. `ops:manage` is what every route the screen
        // calls carries (`apps/api/ops/voice_lines_routes.py`).
        href: "/admin/ops/call-lines",
        label: "Call lines",
        icon: MessageSquareText,
        permission: "ops:manage",
        action: "change the fixed lines callers hear",
      },
    ],
  },
  {
    heading: "Numbers and messages",
    startsFolded: true,
    items: [
      {
        // Its own entry rather than a panel on Operations, and the reason is discovery
        // rather than layout: whoever is handling a regulator's complaint is following
        // `runbooks/dnc-complaint.md`, not scrolling a screen of platform switches — and
        // the longest-match title rule below means `/admin/ops/dnc` keeps this name
        // instead of inheriting "Operations".
        href: "/admin/ops/dnc",
        label: "Do-not-call list",
        icon: PhoneOff,
        permission: "ops:manage",
        action: "change the platform-wide do-not-call list",
      },
      {
        // Clients' own WhatsApp through Meta (D-784): Meta's weekly onboarding limit against our
        // count, WHYB Voice's Meta set-up, webhook health and each client's numbers. Its route
        // (`apps/api/whatsapp/admin_routes.py`) carries `admin:tenants`.
        href: "/admin/ops/whatsapp",
        label: "Clients' WhatsApp",
        icon: MessageCircle,
        permission: "admin:tenants",
        action: "read clients' WhatsApp",
      },
      {
        // The strip above every client console (D-869). `admin:tenants` is what each of its
        // routes carries (`apps/api/announcements/routes.py`): it speaks to clients.
        href: "/admin/announcements",
        label: "Announcements",
        icon: Megaphone,
        permission: "admin:tenants",
        action: "publish announcements to clients",
      },
    ],
  },
  {
    heading: "Set-up and team",
    startsFolded: true,
    items: [
      {
        // D-1097: which voice engine runs, and moving every agent to another one or back.
        // `platform:config`, as every route on the surface (`apps/api/ops/engine_switch_routes.py`).
        href: "/admin/ops/engine",
        label: "Switch engine",
        icon: ArrowLeftRight,
        permission: "platform:config",
        action: "switch the voice engine",
      },
      {
        // THE OPS CONFIG PANEL, WHICH HAD NO NAME IN THIS LIST UNTIL NOW. "Only super
        // admin has access to ops config panel and it should be added to the sidebar in
        // the super admin login" (the founder, correcting D-457). The three panels behind
        // it — platform settings, vendor credentials, key management — used to sit at the
        // bottom of Operations, so the surface every vendor key is installed on was
        // findable only by scrolling the screen you open when calls have stopped. It has
        // its own route now (`/admin/ops/config`), because a nav entry needs a
        // destination and two entries on one path would make `currentNavItem` decide the
        // header title and the highlight by a tie-break.
        //
        // `platform:config` is the permission its primary read carries
        // (`GET /v1/ops/config`, `apps/api/ops/config_routes.py`) — NOT `ops:manage`,
        // which is Operations' permission and a different authority. The credential panels on
        // the same screen gate themselves on `platform:secrets`, which is narrower still,
        // so a session holding one and not the other gets the screen and a withheld card.
        //
        // Hidden, not locked, for anyone without the permission. See `renderItem`.
        href: "/admin/ops/config",
        label: "Platform configuration",
        icon: KeyRound,
        permission: "platform:config",
        action: "change platform configuration or install vendor credentials",
        hideUnlessAllowed: true,
      },
      {
        // PLANNED MAINTENANCE. Its own entry rather than a panel on Operations, for the
        // reason the do-not-call list has its own — discovery under pressure. An operator
        // about to take the platform down is following `runbooks/maintenance-window.md`,
        // and the screen they need shows a DRAIN that is counting down; burying it in a
        // page of platform switches is how somebody ends up forcing a window because they
        // could not find the numbers. The longest-match title rule below means
        // `/admin/ops/maintenance` keeps this name instead of inheriting "Operations".
        //
        // `ops:manage` is the permission every route on the surface carries
        // (`apps/api/ops/maintenance_routes.py`).
        href: "/admin/ops/maintenance",
        label: "Planned maintenance",
        icon: CalendarClock,
        permission: "ops:manage",
        action: "schedule or end a platform maintenance window",
      },
      {
        // LAST IN THE LIST, and it is the only entry in either shell that is
        // superadmin-only for a reason other than blast radius: `admin:operators` is the
        // permission that edits the role table, so a normal admin who could reach it
        // could grant themselves the other three in one request (`core/rbac.py`). The
        // entry is still SHOWN and dead rather than hidden — this shell's standing
        // doctrine, argued at `renderItem` — because "open Admin accounts and add her"
        // is a sentence one operator says to another, and an entry that is simply absent
        // reads as a broken build.
        href: "/admin/operators",
        label: "Admin accounts",
        icon: ShieldUser,
        permission: "admin:operators",
        action: "manage who may use this console",
      },
    ],
  },
];
