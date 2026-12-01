"use client";

/**
 * DESKTOP ALERTS (founder, REDESIGN-2): while the console is open in a tab, a new item on
 * the bell's own feed (`/v1/attention`) also appears as a browser notification, once the
 * owner has turned them on. Three rules make it polite:
 *
 * - The browser's permission is asked ONLY from the owner's click on "Turn on desktop
 *   alerts", never on page load (browsers penalise a prompt nobody asked for, and so do
 *   people).
 * - Items already on the feed when the tab opens are not announced; only ones that arrive
 *   while it is open are. Otherwise every reload would replay the queue.
 * - A denied or unsupported permission is respected quietly: the setting says so, and
 *   nothing retries.
 *
 * The opt-in is this browser's, per account (`localStorage`), because a notification is a
 * property of a device, not of the account. Every storage access is guarded: a private
 * window or blocked site data simply means "off".
 */

import { useCallback, useEffect, useRef, useSyncExternalStore } from "react";
import { useRouter } from "next/navigation";

import { computerAllows, useAlertPreferences } from "@/lib/api/alertPreferences";
import type { AttentionKind, AttentionQueue } from "@/lib/api/attention";
import type { Session } from "@/lib/api/client";

const KEY = (slug: string) => `calevate.desktopAlerts.${slug}`;
const EVENT = "calevate:desktop-alerts";

/**
 * The kinds that pop up on the desktop (founder, 10 Oct 2026): hot leads, failed calls and
 * low credit, plus agents that have stopped answering, which is low credit at its worst.
 * Everything else stays on the bell only: a pop-up for a stalled campaign is noise.
 */
export const ALERT_KINDS: ReadonlySet<AttentionKind> = new Set<AttentionKind>([
  "lead_hot",
  "call_failed",
  "credit_low",
  "inbound_stopped",
]);

export type DesktopAlertState = "unsupported" | "denied" | "off" | "on";

function supported(): boolean {
  return typeof window !== "undefined" && "Notification" in window;
}

function readOptIn(slug: string): boolean {
  try {
    return window.localStorage.getItem(KEY(slug)) === "on";
  } catch {
    return false;
  }
}

function writeOptIn(slug: string, on: boolean): void {
  try {
    if (on) window.localStorage.setItem(KEY(slug), "on");
    else window.localStorage.removeItem(KEY(slug));
  } catch {
    // Storage blocked: the setting cannot be kept, so it stays off.
  }
  window.dispatchEvent(new Event(EVENT));
}

export function desktopAlertState(slug: string): DesktopAlertState {
  if (!supported()) return "unsupported";
  if (Notification.permission === "denied") return "denied";
  return Notification.permission === "granted" && readOptIn(slug) ? "on" : "off";
}

function subscribe(onChange: () => void): () => void {
  window.addEventListener(EVENT, onChange);
  window.addEventListener("storage", onChange);
  return () => {
    window.removeEventListener(EVENT, onChange);
    window.removeEventListener("storage", onChange);
  };
}

/** The setting's current state, live. */
export function useDesktopAlertState(slug: string): DesktopAlertState {
  return useSyncExternalStore(
    subscribe,
    () => desktopAlertState(slug),
    () => "off",
  );
}

/** From the owner's click: ask the browser (only now), and remember the answer. */
export async function turnOnDesktopAlerts(slug: string): Promise<DesktopAlertState> {
  if (!supported()) return "unsupported";
  const permission =
    Notification.permission === "default" ? await Notification.requestPermission() : Notification.permission;
  writeOptIn(slug, permission === "granted");
  return desktopAlertState(slug);
}

export function turnOffDesktopAlerts(slug: string): void {
  writeOptIn(slug, false);
}

/**
 * Mounted once in the console shell: watches the queue the bell already polls and raises
 * a notification for each item that arrives while the tab is open.
 */
export function useDesktopAlerts(
  slug: string,
  queue: AttentionQueue | undefined,
  href: (path: string) => string,
  allows: (kind: AttentionKind) => boolean = () => true,
): void {
  const state = useDesktopAlertState(slug);
  const seen = useRef<Set<string> | null>(null);
  const router = useRouter();

  useEffect(() => {
    const items = queue?.items;
    if (!items) return;
    const ids = items.map((item) => item.id);
    // The first answer is what was already waiting: remember it, announce none of it.
    if (seen.current === null) {
      seen.current = new Set(ids);
      return;
    }
    const known = seen.current;
    const fresh = items.filter(
      (item) => !known.has(item.id) && ALERT_KINDS.has(item.kind) && allows(item.kind),
    );
    for (const id of ids) known.add(id);
    if (state !== "on" || fresh.length === 0) return;
    for (const item of fresh) {
      const note = new Notification(item.title, { body: item.detail, tag: item.id });
      note.onclick = () => {
        window.focus();
        // `item.href` is realm-relative ("/leads/…"), like the queue screen reads it.
        router.push(href(`/c/${slug}${item.href ?? "/attention"}`));
        note.close();
      };
    }
  }, [queue, state, slug, href, router, allows]);
}

/**
 * `useDesktopAlerts` for the signed-in person: a row of their alert table whose "Computer"
 * cell is off never pops up (D-1048). The table is read only while pop-ups are on.
 */
export function usePersonDesktopAlerts(
  session: Session,
  queue: AttentionQueue | undefined,
  href: (path: string) => string,
): void {
  const on = useDesktopAlertState(session.orgSlug) === "on";
  const prefs = useAlertPreferences(session, on).data;
  const allows = useCallback((kind: AttentionKind) => computerAllows(prefs, kind), [prefs]);
  useDesktopAlerts(session.orgSlug, queue, href, allows);
}

// --- PHONE ALERTS (D-1054) ---------------------------------------------------------------
//
// Web Push from an installed web app: the service worker at `/sw.js` shows each alert the
// server sends, even with every tab closed. The server half is `lib/api/pushAlerts.ts`.
//
// iPhone and iPad give a page Push only once it is added to the Home Screen and opened from
// there (iOS/iPadOS 16.4+, "Web Push for Web Apps on iOS and iPadOS", webkit.org/blog/13878),
// and only from a direct tap; `phoneAlertSupport` tells those apart so the screen can say
// "add it to your Home Screen first" rather than "not supported".

export const SERVICE_WORKER_PATH = "/sw.js";
const DEVICE_KEY = (slug: string) => `calevate.phoneDevice.${slug}`;

export type PhoneAlertSupport = "supported" | "needs-install" | "unsupported";

function isAppleMobile(): boolean {
  const ua = navigator.userAgent;
  // iPadOS reports a desktop Safari user agent; its touch points give it away.
  return /iPad|iPhone|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1);
}

function isInstalled(): boolean {
  const standalone = (navigator as Navigator & { standalone?: boolean }).standalone === true;
  return standalone || window.matchMedia?.("(display-mode: standalone)").matches === true;
}

export function phoneAlertSupport(): PhoneAlertSupport {
  if (typeof window === "undefined") return "unsupported";
  if ("serviceWorker" in navigator && "PushManager" in window && "Notification" in window) {
    return "supported";
  }
  return isAppleMobile() && !isInstalled() ? "needs-install" : "unsupported";
}

/** The browser's permission prompt. Call it from the click handler itself (Safari). */
export function askNotificationPermission(): Promise<NotificationPermission> {
  if (!("Notification" in window)) return Promise.resolve("denied");
  if (Notification.permission !== "default") return Promise.resolve(Notification.permission);
  return Notification.requestPermission();
}

export function notificationPermission(): NotificationPermission | "unsupported" {
  return typeof window !== "undefined" && "Notification" in window ? Notification.permission : "unsupported";
}

export function base64UrlToBytes(value: string): Uint8Array<ArrayBuffer> {
  const padded = (value + "=".repeat((4 - (value.length % 4)) % 4)).replace(/-/g, "+").replace(/_/g, "/");
  const raw = window.atob(padded);
  const out = new Uint8Array(new ArrayBuffer(raw.length));
  for (let i = 0; i < raw.length; i += 1) out[i] = raw.charCodeAt(i);
  return out;
}

function sameKey(subscription: PushSubscription, key: Uint8Array): boolean {
  const current = subscription.options.applicationServerKey;
  if (!current) return false;
  const bytes = new Uint8Array(current);
  return bytes.length === key.length && bytes.every((b, i) => b === key[i]);
}

/** Our own short words for this device, shown in the device list. Never sent anywhere else. */
export function deviceLabel(ua: string = navigator.userAgent): string {
  const browser = /Edg\//.test(ua)
    ? "Edge"
    : /Firefox\//.test(ua)
      ? "Firefox"
      : /Chrome\//.test(ua)
        ? "Chrome"
        : /Safari\//.test(ua)
          ? "Safari"
          : "Browser";
  const system = /Android/.test(ua)
    ? "Android"
    : /iPhone|iPod/.test(ua)
      ? "iPhone"
      : /iPad/.test(ua) || (/Macintosh/.test(ua) && typeof navigator !== "undefined" && navigator.maxTouchPoints > 1)
        ? "iPad"
        : /Windows/.test(ua)
          ? "Windows"
          : /Macintosh/.test(ua)
            ? "Mac"
            : /Linux/.test(ua)
              ? "Linux"
              : "this device";
  return `${browser} on ${system}`;
}

export type DeviceSubscription = {
  endpoint: string;
  keys: { p256dh: string; auth: string };
  label: string;
};

/**
 * Register the service worker and subscribe with the server's key. A subscription made with
 * an older key (the platform rotated it) is dropped and made again, since the push service
 * would refuse every message signed with the new one.
 */
export async function subscribeThisDevice(publicKey: string): Promise<DeviceSubscription> {
  const key = base64UrlToBytes(publicKey);
  const registration = await navigator.serviceWorker.register(SERVICE_WORKER_PATH, {
    scope: "/",
    updateViaCache: "none",
  });
  await navigator.serviceWorker.ready;
  let subscription = await registration.pushManager.getSubscription();
  if (subscription && !sameKey(subscription, key)) {
    await subscription.unsubscribe();
    subscription = null;
  }
  subscription ??= await registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
  const json = subscription.toJSON();
  return {
    endpoint: json.endpoint ?? subscription.endpoint,
    keys: { p256dh: json.keys?.p256dh ?? "", auth: json.keys?.auth ?? "" },
    label: deviceLabel(),
  };
}

export async function unsubscribeThisDevice(): Promise<void> {
  const registration = await navigator.serviceWorker?.getRegistration("/");
  const subscription = await registration?.pushManager.getSubscription();
  await subscription?.unsubscribe();
}

/** The id the server gave this browser's subscription, kept so the list can say "this device". */
export function thisDeviceId(slug: string): string | null {
  try {
    return window.localStorage.getItem(DEVICE_KEY(slug));
  } catch {
    return null;
  }
}

export function rememberThisDevice(slug: string, id: string): void {
  try {
    window.localStorage.setItem(DEVICE_KEY(slug), id);
  } catch {
    // Storage blocked: the list cannot mark this device, and alerts still arrive.
  }
}

/**
 * Whether another business on this browser still has phone alerts on. The push subscription
 * belongs to the browser, not to a business, so every business this login turned alerts on
 * for shares one endpoint; dropping it for one would silence the others.
 */
export function otherBusinessUsesThisDevice(slug: string): boolean {
  try {
    const storage = window.localStorage;
    const prefix = DEVICE_KEY("");
    for (let i = 0; i < storage.length; i += 1) {
      const key = storage.key(i);
      if (key !== null && key.startsWith(prefix) && key !== DEVICE_KEY(slug)) return true;
    }
    return false;
  } catch {
    // Storage unreadable: keep the subscription rather than risk another business's alerts.
    return true;
  }
}

export function forgetThisDevice(slug: string): void {
  try {
    window.localStorage.removeItem(DEVICE_KEY(slug));
  } catch {
    // Nothing was kept.
  }
}
