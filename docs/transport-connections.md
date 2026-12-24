# Connecting GPS devices and WhatsApp to the transport module

Both work without any code change. Until they are connected the dashboard says so, and nothing is shown as sent or received.

## 1. GPS devices (any provider)

**What to ask the tracking provider for:** automatic forwarding of positions ("webhook", "push API" or "data forwarding") to an HTTPS address, as JSON.

1. Dashboard → Settings → Tracking → new key. The key is shown once.
2. Give the provider this address and key:
   - `POST https://fleetmanagmentproject-production-1bd7d791.up.railway.app/transport/ingest`
   - Header `Authorization: Bearer rmt_…` (or `X-API-Key: rmt_…`)
3. Body, up to 1000 positions at once:

```json
{"positions": [{"device": "860000000000001", "at": "2026-12-26T05:41:07Z", "lat": 30.0444, "lng": 31.2357, "speed_kmh": 42.5, "heading": 180}]}
```

`at` can also be a Unix time in seconds or milliseconds. `speed_kmh` and `heading` are optional. A position sent twice is counted once.

4. Every device that starts sending appears in Settings. Choose its bus once.

**Traccar** (free server that understands most device brands) is supported as it is: choose Traccar when making the key and set its position forwarding to JSON.

**Another format:** one small class in `fleet-management/transport_devices.py` (`Adapter`) that turns the provider's message into positions. Nothing else changes.

**Rules:** the device is the main source. The driver's phone takes over when the device is silent, and the two are never added together. Planning, publishing and confirming never depend on tracking.

## 2. WhatsApp (Meta Cloud API)

1. A Meta business account with a WhatsApp number that is not used in the normal WhatsApp app.
2. Submit these four templates, language Arabic, category Utility, with these exact names (texts: `TEMPLATES` in `fleet-management/transport_msgs.py`):
   `driver_day_plan`, `driver_change`, `driver_cancel`, `driver_reminder`.
3. On the server (Railway → Variables):

| Variable | From |
|---|---|
| `WHATSAPP_TOKEN` | a permanent system-user token |
| `WHATSAPP_PHONE_ID` | the number's ID |
| `WHATSAPP_APP_SECRET` | the app's secret (checks delivery receipts) |
| `WHATSAPP_VERIFY_TOKEN` | any word you choose, the same one in Meta's webhook page |

4. Meta → Webhooks: `https://…/transport/whatsapp/webhook`, subscribe to `messages`.

After that "Publish to all" also sends each driver their schedule. Settings → WhatsApp has the switch and the option "only drivers who have not confirmed". A message is marked sent, delivered or read only when Meta says so. Demo companies never send.
