> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# SIP trunk API reference

> API endpoints for managing SIP trunks, gateways, and phone numbers on Bolna. Create, update, list, and delete trunks programmatically.

> [!WARNING]
>
> **Legacy SIP trunks (deprecated).** These `/sip-trunks` endpoints manage legacy SIP trunks. Existing legacy trunks keep working, but use the [SIP trunks API](https://www.bolna.ai/docs/api-reference/trunks/overview) for every new setup, and see [Migrate to SIP trunks](https://www.bolna.ai/docs/migrating-to-sip-trunks/overview.md) to move an existing trunk.

## Endpoints

### Trunks

| Method | Endpoint | Description |
| - | - | - |
| `POST` | [`/sip-trunks/trunks`](https://www.bolna.ai/docs/api-reference/sip-trunks/create) | Create a new SIP trunk |
| `GET` | [`/sip-trunks/trunks`](https://www.bolna.ai/docs/api-reference/sip-trunks/get_all) | List all SIP trunks |
| `GET` | [`/sip-trunks/trunks/{trunk_id}`](https://www.bolna.ai/docs/api-reference/sip-trunks/get) | Get a single SIP trunk |
| `PATCH` | [`/sip-trunks/trunks/{trunk_id}`](https://www.bolna.ai/docs/api-reference/sip-trunks/update) | Update a SIP trunk |
| `DELETE` | [`/sip-trunks/trunks/{trunk_id}`](https://www.bolna.ai/docs/api-reference/sip-trunks/delete) | Delete a SIP trunk |

### Phone numbers

| Method | Endpoint | Description |
| - | - | - |
| `POST` | [`/sip-trunks/trunks/{trunk_id}/numbers`](https://www.bolna.ai/docs/api-reference/sip-trunks/add_number) | Add a phone number to a trunk |
| `GET` | [`/sip-trunks/trunks/{trunk_id}/numbers`](https://www.bolna.ai/docs/api-reference/sip-trunks/list_numbers) | List phone numbers on a trunk |
| `DELETE` | [`/sip-trunks/trunks/{trunk_id}/numbers/{phone_number_id}`](https://www.bolna.ai/docs/api-reference/sip-trunks/remove_number) | Remove a phone number from a trunk |


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.