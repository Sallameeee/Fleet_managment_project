/* Fleet dashboard service worker — urgent alerts reach you with the dashboard
 * closed (Web Push), and tapping one opens that alert's panel.
 *
 * Registered by lib/push.ts as /sw.js?api=<backend URL> (the backend URL is
 * needed for receipts, since this worker has no sign-in).
 *
 * push              show the notification (tag = the alert, so an update
 *                   replaces it); when the dashboard is open and in front on a
 *                   desktop browser, tell the page instead (it shows its own
 *                   card and chime — never twice for the same alert).
 *                   Sends a "delivered" receipt.
 * notificationclick opens /manager/alerts?alert=<id> (focusing an open
 *                   dashboard tab when there is one) and sends "opened";
 *                   the "I'm on it" button acknowledges without opening.
 * pushsubscriptionchange  re-subscribes and tells the backend.
 */
const API = new URL(self.location.href).searchParams.get("api") || "";

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

function receipt(data, what) {
  if (!API || !data || !data.d || !data.k) return Promise.resolve();
  return fetch(`${API}/notify/receipt`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ d: data.d, k: data.k, what }),
    keepalive: true,
  }).catch(() => undefined);
}

// Safari (iOS / macOS) requires every push to show a notification.
const MUST_SHOW = /Safari/.test(self.navigator.userAgent) && !/Chrome|Chromium|Edg|Firefox/.test(self.navigator.userAgent);

self.addEventListener("push", (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch (e) {
    data = { title: "Fleet", body: event.data ? event.data.text() : "" };
  }
  const ar = data.lang !== "en";
  const actions =
    data.kind === "alert" || data.kind === "escalation" || data.kind === "reminder"
      ? [
          { action: "open", title: ar ? "افتح التنبيه" : "Open alert" },
          { action: "ack", title: ar ? "أتابعه الآن" : "I'm on it" },
        ]
      : [];
  event.waitUntil(
    (async () => {
      const wins = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
      const front = wins.find((w) => w.focused && w.visibilityState === "visible" && new URL(w.url).pathname.startsWith("/manager"));
      wins.forEach((w) => w.postMessage({ type: "fleet-push", kind: data.kind, event_id: data.event_id || null }));
      const urgentKind = data.kind === "alert" || data.kind === "escalation" || data.kind === "reminder";
      if (front && !MUST_SHOW && urgentKind) {
        await receipt(data, "shown_in_app");
        return;
      }
      await self.registration.showNotification(data.title || "Fleet", {
        body: data.body || "",
        tag: data.tag || undefined,
        renotify: !!data.tag,
        requireInteraction: !!data.urgent && data.kind !== "test",
        lang: ar ? "ar" : "en",
        dir: ar ? "rtl" : "ltr",
        icon: "/icons/icon-192.png",
        badge: "/icons/badge-72.png",
        timestamp: data.ts ? Date.parse(data.ts) : Date.now(),
        data,
        actions,
      });
      await receipt(data, "delivered");
    })(),
  );
});

self.addEventListener("notificationclick", (event) => {
  const data = event.notification.data || {};
  event.notification.close();
  if (event.action === "ack") {
    event.waitUntil(receipt(data, "ack"));
    return;
  }
  const url = new URL(data.url || "/manager/alerts", self.location.origin).href;
  event.waitUntil(
    (async () => {
      await receipt(data, "opened");
      const wins = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
      const dash = wins.find((w) => new URL(w.url).pathname.startsWith("/manager"));
      if (dash) {
        try {
          await dash.focus();
          if ("navigate" in dash) return void (await dash.navigate(url));
        } catch (e) {
          /* fall through to a new window */
        }
      }
      await self.clients.openWindow(url);
    })(),
  );
});

self.addEventListener("pushsubscriptionchange", (event) => {
  const old = event.oldSubscription;
  event.waitUntil(
    (async () => {
      if (!API || !old) return;
      const key = old.options && old.options.applicationServerKey;
      const sub = event.newSubscription || (key ? await self.registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key }) : null);
      if (!sub) return;
      const j = sub.toJSON();
      await fetch(`${API}/notify/push/renew`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ old_endpoint: old.endpoint, subscription: { endpoint: j.endpoint, keys: j.keys } }),
      }).catch(() => undefined);
    })(),
  );
});
