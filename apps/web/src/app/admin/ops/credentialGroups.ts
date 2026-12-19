/**
 * What each credential is for, so thirty-six keys read as six short lists. A key this table does
 * not know is listed under "Other keys", never dropped.
 */
const GROUPS: readonly { title: string; keys: readonly string[] }[] = [
  {
    title: "Phone and call loop",
    keys: [
      "plivo_auth_token",
      "voice_worker_api_token",
      "pipecat_cloud_private_key",
      "bolna_api_key",
      "exotel_api_key",
      "exotel_api_token",
      "number_resale_authorization",
    ],
  },
  {
    title: "Speech and models",
    keys: [
      "sarvam_voice_api_key",
      "gemini_api_key",
      "cartesia_api_key",
      "gnani_api_key",
      "sarvam_api_key",
      "openai_api_key",
      "azure_openai_api_key",
      "supermemory_api_key",
    ],
  },
  {
    title: "Payments and identity",
    keys: [
      "razorpay_key_secret",
      "razorpay_webhook_secret",
      "kyc_verification_client_secret",
      "kyc_verification_webhook_secret",
    ],
  },
  {
    title: "Messages and alerts",
    keys: [
      "smtp_password",
      "resend_webhook_secret",
      "whatsapp_cloud_access_token",
      "whatsapp_webhook_verify_token",
      "vapid_private_key",
      "sentry_dsn",
      "backup_heartbeat_url",
    ],
  },
  {
    title: "What clients connect",
    keys: [
      "google_oauth_client_secret",
      "google_picker_api_key",
      "zoho_oauth_client_secret",
      "hubspot_oauth_client_secret",
      "meta_app_secret",
      "meta_page_access_tokens",
    ],
  },
  {
    title: "Platform secrets",
    keys: [
      "audit_chain_secret",
      "audit_chain_secret_retired",
      "idempotency_scope_secret",
      "impersonation_grant_secret",
      "copilot_upload_secret_access_key",
    ],
  },
];

/** The credentials in those groups, in their order; a group with none is left out. */
export function groupCredentials<T extends { key: string }>(
  held: readonly T[],
): { title: string; held: T[] }[] {
  const known = new Set(GROUPS.flatMap((group) => group.keys));
  return [
    ...GROUPS.map(({ title, keys }) => ({
      title,
      held: keys.flatMap((key) => held.filter((one) => one.key === key)),
    })),
    { title: "Other keys", held: held.filter((one) => !known.has(one.key)) },
  ].filter((group) => group.held.length > 0);
}
