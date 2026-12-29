# WhiteForce Attendance App: Notifications and Live Location Integration Guide

This guide is for the **WhiteForce Attendance** Android app developer and the **attendance backend** team. It explains how to use the WhiteForce notification server for two features:

1. **Live employee location.** When a manager opens an employee, the employee's phone starts sending its GPS position, and the manager sees it move on a map in real time. When the manager leaves the screen, the phone stops.
2. **Regular notifications.** Push notifications (FCM) and a live in-app feed (Socket.IO) for announcements, attendance updates and similar messages.

How the work is split between the two channels:

- **Socket.IO** carries everything real-time: live coordinates every few seconds, and live feed messages.
- **FCM** wakes the phone when the app is closed. For live location it carries only the **start / stop** commands; coordinates are never sent over FCM.

---

## Contents

**Quick start**
- [0. Quick start: what to build, in order](#0-quick-start-what-to-build-in-order)

**Part 1: Live location**
1. [How it works](#1-how-it-works)
2. [Before you start (checklist)](#2-before-you-start-checklist)
3. [Login token (JWT) for the attendance backend](#3-login-token-jwt-for-the-attendance-backend)
4. [Connecting to the socket](#4-connecting-to-the-socket)
5. [Employee side](#5-employee-side)
6. [Manager side](#6-manager-side)
7. [Event reference](#7-event-reference)
8. [REST API reference](#8-rest-api-reference)
9. [Statuses, errors and limits](#9-statuses-errors-and-limits)
10. [Testing checklist](#10-testing-checklist)
11. [FAQ](#11-faq)

**Part 2: Regular notifications**

12. [Receiving notifications in the app](#12-receiving-notifications-in-the-app)
13. [Sending notifications from the attendance backend](#13-sending-notifications-from-the-attendance-backend)
14. [One FirebaseMessagingService for everything](#14-one-firebasemessagingservice-for-everything)

---

## 0. Quick start: what to build, in order

| Step | Who | What | Section |
|---|---|---|---|
| 1 | Attendance backend | Get `ATTENDANCE_JWT_SECRET` from the WhiteForce server team, and issue a JWT to every user at login | [3](#3-login-token-jwt-for-the-attendance-backend) |
| 2 | App | Add the Socket.IO, Play Services Location and Firebase Messaging libraries | [2](#2-before-you-start-checklist) |
| 3 | App | After login, register the phone's FCM token with `POST device/` | [5.2](#52-register-the-phones-fcm-token-after-login) |
| 4 | App | Build one `FirebaseMessagingService` that handles location commands and normal notifications | [14](#14-one-firebasemessagingservice-for-everything) |
| 5 | App (employee) | Build `LiveLocationService`, a foreground service that sends `location_update` | [5.4](#54-the-foreground-location-service) |
| 6 | App (manager) | Build the map screen: `track_start` on open, draw `employee_location`, `track_stop` on close | [6](#6-manager-side) |
| 7 | App | Optional: a live in-app feed, by subscribing to tags such as `att_user_42` | [12](#12-receiving-notifications-in-the-app) |
| 8 | Attendance backend | Send notifications through the create / broadcast APIs with `X-API-KEY` | [13](#13-sending-notifications-from-the-attendance-backend) |
| 9 | Both | Run the testing checklist on real devices | [10](#10-testing-checklist) |

**Server addresses** (confirm with the WhiteForce server team for your environment):

| What | Value |
|---|---|
| Socket.IO server | `https://astro-buddy.in`, path **`/django/socket.io/`** (not `/socket.io/`, which is a different app on this domain) |
| REST base | `https://astro-buddy.in/django/api/` |
| Location REST base | `https://astro-buddy.in/django/api/attendance/location/` |
| Notification REST base | `https://astro-buddy.in/django/api/attendance/notifications/` |
| Firebase project | WhiteForce Attendance (the app's `google-services.json`) |

**Two kinds of credentials. Never mix them up:**

| Credential | Who holds it | Used for |
|---|---|---|
| **User JWT** (per user, expires) | The app, after login | Socket connection, all location APIs |
| **`X-API-KEY`** (one shared secret) | **Servers only** (attendance backend) | Creating and sending notifications |

> ⚠️ **Never put `X-API-KEY` or `ATTENDANCE_JWT_SECRET` inside the APK.** Anyone can extract them from an APK. The app only ever holds its own user's JWT.

---

# Part 1: Live location

---

## 1. How it works

```
MANAGER APP                        SERVER                               EMPLOYEE APP
───────────                        ──────                               ────────────
opens employee #42
 ── emit "track_start" {employee_id:"42"} ──►
                                   checks token: may this manager
                                   see #42?  (else error "not_allowed")
 ◄── ack {ok, status, last_location}
 ◄── "employee_location" (last known, is_last_known:true)   (if any)
 ◄── "employee_location_status" {status:"requested"}
                                   FCM data {type:"location_request"} ───────►  app wakes
                                   + socket "location_request" (if online) ──►  starts foreground
                                                                                location service,
                                                                                connects socket
                                   ◄── emit "location_update" {lat,lng,...} ──  every 5–10 s
 ◄── "employee_location_status" {status:"sharing"}   (first fix)
 ◄── "employee_location" {lat,lng,...}  ← relayed every fix
     move marker on map

leaves screen
 ── emit "track_stop" {employee_id:"42"}  (or just disconnects) ──►
                                   nobody else watching #42?
                                   FCM data {type:"location_stop"} ──────────►  stop service
                                   + socket "location_stop" ─────────────────►

phone goes quiet for 60 s
 ◄── "employee_location_status" {status:"offline", last_seen}
```

Rules the server enforces (you don't need to re-implement them):

- A phone only ever publishes **its own** location. The employee id comes from the login token, never from the payload.
- A manager can only track employees listed in their token (`employee_ids`). An `admin` can track anyone **in their own company**. Different companies can never see each other.
- The employee shares location **only while at least one manager is watching**. When the last manager leaves, the phone is told to stop.
- A tracking session auto-expires after **30 minutes**. The manager app gets `status: "expired"` and can call `track_start` again.
- At most **1 fix per 3 seconds** per employee is accepted. Faster ones are dropped with `reason: "too_frequent"`.

---

## 2. Before you start (checklist)

| # | Item | Who |
|---|---|---|
| 1 | The attendance backend issues the login JWT described in [section 3](#3-login-token-jwt-for-the-attendance-backend), signed with the shared secret `ATTENDANCE_JWT_SECRET` | Attendance backend |
| 2 | The app has the **WhiteForce Attendance** Firebase project set up (`google-services.json`). The server already sends through this project. | App |
| 3 | Add the Socket.IO client: `implementation("io.socket:socket.io-client:2.1.1")` | App |
| 4 | Add Google Play Services location: `implementation("com.google.android.gms:play-services-location:21.3.0")` | App |
| 5 | Server URLs (confirm with the backend team for your environment):<br>• Socket: `https://astro-buddy.in`, path `/django/socket.io/`<br>• REST base: `https://astro-buddy.in/django/api/attendance/location/` | — |

> Use **websocket transport only** (`transports = arrayOf("websocket")`). It is faster and avoids sticky-session problems on the server.

---

## 3. Login token (JWT) for the attendance backend

Every location call needs a **per-user** token. The old shared `X-API-KEY` is **not** accepted for location, because it can't tell users apart.

The attendance backend signs a JWT (**HS256**) with the shared secret `ATTENDANCE_JWT_SECRET`, which the Whiteforce server team gives you privately. Issue it at login and refresh it before it expires. A lifetime of 12–24 h is fine.

**Claims:**

| Claim | Type | Required | Meaning |
|---|---|---|---|
| `sub` | string | ✅ | The user's id. For an employee this is the employee id managers will use in `track_start`. |
| `role` | string | ✅ | `"employee"`, `"manager"` or `"admin"` |
| `company_id` | string | ✅ | The user's company. Scopes everything. |
| `exp` | number | ✅ | Expiry (unix seconds) |
| `name` | string | optional | Shown to the manager in location events |
| `employee_ids` | string[] | manager only | The employees this manager may track |

**Examples:**

```json
// employee
{ "sub": "42", "role": "employee", "company_id": "7", "name": "Rahul Sharma", "exp": 1767225600 }

// manager — may track 42, 43, 51
{ "sub": "m-15", "role": "manager", "company_id": "7", "name": "Priya", "employee_ids": ["42","43","51"], "exp": 1767225600 }

// admin — may track every employee of company 7
{ "sub": "a-1", "role": "admin", "company_id": "7", "exp": 1767225600 }
```

Signing it, for reference:

```python
# Python (PyJWT)
token = jwt.encode({"sub": "42", "role": "employee", "company_id": "7",
                    "exp": int(time.time()) + 12*3600}, ATTENDANCE_JWT_SECRET, algorithm="HS256")
```
```js
// Node (jsonwebtoken)
const token = jwt.sign({ sub: "42", role: "employee", company_id: "7" },
                       ATTENDANCE_JWT_SECRET, { algorithm: "HS256", expiresIn: "12h" });
```

> - Ids are compared as **strings**, so `"42"` and `42` are the same.
> - A person who is both a manager and an employee uses the `manager` role. Their own location can still be shared, because sharing is keyed by `sub`.
> - If a manager's team changes, issue a fresh token. Permissions are read from the token, not looked up live.

---

## 4. Connecting to the socket

Both the employee and manager apps connect the same way, with the token in `auth`:

```kotlin
import io.socket.client.IO
import io.socket.client.Socket
import org.json.JSONObject

fun createSocket(jwt: String): Socket {
    val opts = IO.Options.builder()
        .setPath("/django/socket.io/")
        .setTransports(arrayOf("websocket"))
        .setAuth(mapOf("token" to jwt))
        .setReconnection(true)
        .setReconnectionDelay(1_000)
        .setReconnectionDelayMax(10_000)
        .build()
    return IO.socket("https://astro-buddy.in", opts)
}

val socket = createSocket(jwt)
socket.on(Socket.EVENT_CONNECT) { /* connected */ }
socket.on(Socket.EVENT_CONNECT_ERROR) { args ->
    // "unauthorized" = token missing/invalid/expired → refresh the token and reconnect
}
socket.on("connected") { args ->
    val data = args[0] as JSONObject   // {"subscribed_tags":[], "user":{"user_id","role","company_id"}}
}
socket.connect()
```

**Acknowledgements:** every client→server event returns an ack, a JSON object with `ok` and either a result or an `error`. Always pass an `Ack` so you can see errors:

```kotlin
socket.emit("track_start", JSONObject().put("employee_id", "42"), io.socket.client.Ack { args ->
    val ack = args[0] as JSONObject   // {"ok":true,"session_id":12,"status":"requested","last_location":{...}|null}
})
```

---

## 5. Employee side

### 5.1 Permissions (`AndroidManifest.xml`)

```xml
<uses-permission android:name="android.permission.INTERNET" />
<uses-permission android:name="android.permission.ACCESS_FINE_LOCATION" />
<uses-permission android:name="android.permission.ACCESS_COARSE_LOCATION" />
<!-- Only if sharing must work while the app is closed / in background: -->
<uses-permission android:name="android.permission.ACCESS_BACKGROUND_LOCATION" />
<uses-permission android:name="android.permission.FOREGROUND_SERVICE" />
<uses-permission android:name="android.permission.FOREGROUND_SERVICE_LOCATION" /> <!-- Android 14+ -->
<uses-permission android:name="android.permission.POST_NOTIFICATIONS" />            <!-- Android 13+ -->

<application ...>
    <service
        android:name=".location.LiveLocationService"
        android:exported="false"
        android:foregroundServiceType="location" />

    <service
        android:name=".push.AppMessagingService"
        android:exported="false">
        <intent-filter>
            <action android:name="com.google.firebase.MESSAGING_EVENT" />
        </intent-filter>
    </service>
</application>
```

Show an in-app explanation screen **before** the system permission prompts, for example: *"Your manager can see your live location while they are viewing your profile. You'll always see a notification while it's shared."*
- Ask for **fine location** first.
- Ask for **background location** separately afterwards. On Android 11+ this sends the user to Settings ("Allow all the time").
- If you request `ACCESS_BACKGROUND_LOCATION`, Google Play requires a declaration form and a prominent in-app disclosure.

### 5.2 Register the phone's FCM token (after login)

Without this, the server can't wake the phone when the app is closed.

```kotlin
// after login, and again inside onNewToken()
FirebaseMessaging.getInstance().token.addOnSuccessListener { fcmToken ->
    api.post("device/", json = mapOf("fcm_token" to fcmToken, "platform" to "android"),
             headers = mapOf("Authorization" to "Bearer $jwt"))
}
// on logout
api.delete("device/", json = mapOf("fcm_token" to fcmToken), headers = mapOf("Authorization" to "Bearer $jwt"))
```

See [section 8](#8-rest-api-reference) for the endpoint details.

### 5.3 Handle the FCM start/stop commands

The server sends **data-only, high-priority** messages. There is no `notification` block, so `onMessageReceived` is called even when the app is killed:

| `data.type` | Other keys | Do this |
|---|---|---|
| `location_request` | `company_id`, `employee_id`, `session_id` | Start `LiveLocationService` |
| `location_stop` | `company_id`, `employee_id`, `reason` | Stop `LiveLocationService` |

```kotlin
class AppMessagingService : FirebaseMessagingService() {
    override fun onMessageReceived(msg: RemoteMessage) {
        when (msg.data["type"]) {
            "location_request" -> LiveLocationService.start(this)
            "location_stop"    -> LiveLocationService.stop(this)
            // ... your existing notification handling for other messages
        }
    }
    override fun onNewToken(token: String) { /* POST device/ again (5.2) */ }
}
```

> Android allows starting a foreground service from a **high-priority** FCM message. That is why the server sends them high-priority. Start the service promptly inside `onMessageReceived`, and don't do slow work first.

The same `location_request` / `location_stop` events also arrive **over the socket** if the app is already connected. Handle both; starting an already-running service must be harmless.

### 5.4 The foreground location service

```kotlin
class LiveLocationService : Service() {

    private lateinit var socket: Socket
    private lateinit var fused: FusedLocationProviderClient
    private val stopAfterMs = 35 * 60 * 1000L          // safety net > server's 30 min
    private val handler = Handler(Looper.getMainLooper())

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        startForeground(NOTIF_ID, buildOngoingNotification(), // "Sharing your location with your manager"
            ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION)

        if (!::socket.isInitialized) {
            socket = createSocket(currentJwt())
            socket.on("location_stop") { stopSelf() }
            socket.connect()

            fused = LocationServices.getFusedLocationProviderClient(this)
            val req = LocationRequest.Builder(Priority.PRIORITY_HIGH_ACCURACY, 5_000L)
                .setMinUpdateIntervalMillis(3_000L)
                .build()
            if (!hasLocationPermission()) {
                socket.emit("location_status", JSONObject().put("status", "permission_denied"))
                stopSelf(); return START_NOT_STICKY
            }
            if (!isGpsEnabled()) {
                socket.emit("location_status", JSONObject().put("status", "gps_off"))
            }
            fused.requestLocationUpdates(req, callback, Looper.getMainLooper())
            handler.postDelayed({ stopSelf() }, stopAfterMs)
        }
        return START_STICKY
    }

    private val callback = object : LocationCallback() {
        override fun onLocationResult(result: LocationResult) {
            val loc = result.lastLocation ?: return
            val payload = JSONObject()
                .put("lat", loc.latitude)
                .put("lng", loc.longitude)
                .put("accuracy", loc.accuracy)
                .put("speed", if (loc.hasSpeed()) loc.speed else JSONObject.NULL)
                .put("heading", if (loc.hasBearing()) loc.bearing else JSONObject.NULL)
                .put("battery", batteryPercent())
                .put("ts", loc.time)                     // epoch millis

            if (socket.connected()) {
                socket.emit("location_update", payload, Ack { args ->
                    val ack = args[0] as JSONObject
                    if (!ack.optBoolean("keep_sharing", true)) stopSelf()   // nobody watching any more
                })
            } else {
                // Socket down (e.g. OEM killed it in background): REST fallback, same payload
                api.post("update/", json = payload, headers = mapOf("Authorization" to "Bearer ${currentJwt()}"))
                   .onSuccess { body -> if (!body.getBoolean("keep_sharing")) stopSelf() }
            }
        }
    }

    override fun onDestroy() {
        handler.removeCallbacksAndMessages(null)
        if (::fused.isInitialized) fused.removeLocationUpdates(callback)
        if (::socket.isInitialized) {
            socket.emit("location_status", JSONObject().put("status", "stopped"))
            socket.disconnect()
        }
        super.onDestroy()
    }

    override fun onBind(intent: Intent?) = null

    companion object {
        fun start(ctx: Context) = ContextCompat.startForegroundService(ctx, Intent(ctx, LiveLocationService::class.java))
        fun stop(ctx: Context) = ctx.stopService(Intent(ctx, LiveLocationService::class.java))
    }
}
```

Important behaviour:

- **Stop when told.** Stop on `location_stop` (FCM or socket), on an ack or REST response with `keep_sharing: false`, or after your own ~35-minute safety timer. Never keep tracking indefinitely.
- **Send only the latest point.** If you're offline, don't queue hundreds of points. The server ignores anything older than the last point it has (`reason: "out_of_order"`).
- **Interval:** 5 s is a good default. The server accepts at most 1 fix per 3 s.
- **On reconnect** you don't need to do anything special. If a manager is still watching, the server sends `location_request` again as soon as the socket connects.
- **Battery optimisation:** on Xiaomi, Oppo, Vivo, Realme and similar phones, ask the user to set the app's battery setting to "No restrictions". Otherwise the OS kills the service. See https://dontkillmyapp.com.

### 5.5 Telling the manager why sharing isn't working

Emit `location_status` with one of these values; the manager sees it immediately:

| `status` | When |
|---|---|
| `permission_denied` | The user hasn't granted location permission |
| `gps_off` | Location services are switched off |
| `battery_saver` | Battery saver or OS restrictions are blocking updates |
| `stopped` | The service stopped (sent automatically in `onDestroy` above) |

---

## 6. Manager side

### 6.1 Flow for the employee detail / map screen

```kotlin
// on screen open
socket = createSocket(managerJwt)
socket.on("employee_location") { args -> onFix(args[0] as JSONObject) }
socket.on("employee_location_status") { args -> onStatus(args[0] as JSONObject) }
socket.on(Socket.EVENT_CONNECT) {
    // (re)start tracking on every (re)connect: a reconnect gets a new socket id,
    // and the server ends sessions of the old one
    socket.emit("track_start", JSONObject().put("employee_id", employeeId), Ack { args ->
        val ack = args[0] as JSONObject
        if (!ack.getBoolean("ok")) showError(ack.getString("error"))   // e.g. "not_allowed"
        ack.optJSONObject("last_location")?.let { onFix(it) }
    })
}
socket.connect()

// on screen close (onStop / onDestroy)
socket.emit("track_stop", JSONObject().put("employee_id", employeeId))
socket.disconnect()
```

Disconnecting alone also stops tracking. `track_stop` is cleaner, and you need it if you keep one socket open across screens.

### 6.2 Showing it

- **`employee_location`:** move the marker. If `is_last_known: true`, it's a stored position from earlier, so show it with "last seen …" (use `ts`) until a live fix arrives.
- **`employee_location_status`:** show a status chip:

| `status` | Show |
|---|---|
| `requested` | "Waiting for location…" (the phone is being woken up) |
| `sharing` | "Live" |
| `offline` | "Offline · last seen {last_seen}" (no fix for 60 s: phone off, no network, or service killed) |
| `expired` | Session hit 30 min: send `track_start` again, or show a "Resume" button |
| `permission_denied` / `gps_off` / `battery_saver` / `stopped` | Reported by the phone, show as-is |

If you get no fix after about 30 s in `requested`, the phone may be off or the app uninstalled. Keep showing the last known position.

### 6.3 Last known position without a socket

For a list screen or map overview, use `GET {employee_id}/last/` ([section 8](#8-rest-api-reference)) instead of opening a live session.

---

## 7. Event reference

### Client → server (all return an ack)

| Event | Sent by | Payload | Ack |
|---|---|---|---|
| `track_start` | manager / admin | `{"employee_id": "42"}` | `{"ok": true, "session_id": 12, "status": "requested"\|"sharing", "last_location": {...}\|null}` or `{"ok": false, "error": ...}` |
| `track_stop` | manager / admin | `{"employee_id": "42"}` | `{"ok": true}` |
| `location_update` | employee | `{"lat": 28.6139, "lng": 77.2090, "accuracy": 8.5, "speed": 1.2, "heading": 270, "battery": 64, "ts": 1767000000000}` | `{"ok": true, "accepted": true\|false, "reason": "", "keep_sharing": true\|false}` |
| `location_status` | employee | `{"status": "gps_off"}` | `{"ok": true}` |

`location_update` fields:

| Field | Required | Notes |
|---|---|---|
| `lat` | ✅ | −90 … 90 |
| `lng` | ✅ | −180 … 180 |
| `accuracy` | optional | metres |
| `speed` | optional | m/s |
| `heading` | optional | degrees, 0 … 360 |
| `battery` | optional | percent, 0 … 100 |
| `ts` | optional | When the fix was taken: epoch **ms**, epoch seconds, or ISO-8601. Defaults to "now"; future times are clamped to now. |

### Server → client

| Event | Received by | Payload |
|---|---|---|
| `connected` | both | `{"subscribed_tags": [], "user": {"user_id": "42", "role": "employee", "company_id": "7"}}` |
| `location_request` | employee | `{"company_id": "7", "employee_id": "42", "session_id": 12}` |
| `location_stop` | employee | `{"company_id": "7", "employee_id": "42", "reason": "no_watchers"\|"expired"}` |
| `employee_location` | manager | `{"employee_id": "42", "name": "Rahul", "lat": 28.6139, "lng": 77.209, "accuracy": 8.0, "speed": null, "heading": null, "battery": 64, "ts": "2026-12-29T06:13:59.815+00:00", "received_at": "...", "is_last_known": true}` (`is_last_known` only on the stored position sent at `track_start`; `name` only on live fixes) |
| `employee_location_status` | manager | `{"employee_id": "42", "status": "sharing", "last_seen": "..."}` (`last_seen` only with `offline`) |

Times sent by the server are ISO-8601 in UTC.

---

## 8. REST API reference

Base: `https://astro-buddy.in/django/api/attendance/location/`
Auth on every call: `Authorization: Bearer <jwt>` (no `X-API-KEY`).

### `POST device/` — register this phone

```json
{ "fcm_token": "eXaMpLe...", "platform": "android" }
```
→ `200 {"message": "Device registered."}`

Stored against the caller's own user id. Call it after login and in `onNewToken`. If the same phone logs in as another user, the token moves to that user.

### `DELETE device/` — unregister (logout)

```json
{ "fcm_token": "eXaMpLe..." }
```
→ `200 {"message": "Device unregistered.", "removed": 1}`

### `POST update/` — send a fix without the socket

Same body as the `location_update` event.
→ `200 {"accepted": true, "reason": "", "keep_sharing": true}`
→ `400 {"error": "lat/lng out of range"}` for bad input

Managers receive it over the socket exactly like a socket fix. If `keep_sharing` is `false`, stop the service.

### `GET {employee_id}/last/` — last known position (manager / admin)

→ `200 {"employee_id": "42", "lat": ..., "lng": ..., "accuracy": ..., "speed": ..., "heading": ..., "battery": ..., "ts": "...", "received_at": "..."}`
→ `403` not allowed for this employee · `404` no position recorded yet

### Common responses

| Code | Meaning |
|---|---|
| `401` | Missing, invalid or expired token: refresh it |
| `403` | The token is valid, but this user may not do this |
| `429` | Rate limit: more than 60 location REST calls per minute from one IP |

---

## 9. Statuses, errors and limits

**Ack errors** (`{"ok": false, "error": ...}`):

| `error` | Cause |
|---|---|
| `login_token_required` | The socket connected without a user token (e.g. with the old API key) |
| `employee_id_required` | `employee_id` missing or empty |
| `not_allowed` | The employee isn't in this manager's `employee_ids` (or the caller is an employee) |
| `lat and lng are required numbers`, `lat/lng out of range`, `bad field: ...` | Invalid `location_update` payload |

**`location_update` not accepted** (`accepted: false`, still `ok: true`):

| `reason` | Meaning | App action |
|---|---|---|
| `too_frequent` | Less than 3 s since the last accepted fix | None; just keep the normal interval |
| `out_of_order` | Older than the last stored fix | None |
| `nobody_watching` | No manager is watching (`keep_sharing: false`) | Stop the service |

**Limits and timings (server defaults):**

| Setting | Value |
|---|---|
| Minimum interval between accepted fixes | 3 s |
| Marked `offline` after no fix for | 60 s (checked every 15 s) |
| Session auto-expiry | 30 min |
| FCM `location_request` time-to-live | 60 s (dropped if the phone is unreachable for longer) |
| FCM `location_stop` time-to-live | 10 min |

**Privacy:** only the **latest** position per employee is stored, with no route history. Every tracking session (who watched whom, from when until when) is logged for audit.

---

## 10. Testing checklist

| # | Scenario | Expected |
|---|---|---|
| 1 | Employee app open, manager opens employee | Marker appears within ~5–10 s, status `sharing` |
| 2 | Employee app in background | Same; ongoing notification visible on the phone |
| 3 | Employee app killed (swiped away) | FCM wakes it, service starts, location arrives |
| 4 | Manager leaves the screen | Phone's notification disappears within seconds |
| 5 | Two managers watch one employee; one leaves | The other keeps getting fixes; the phone keeps sharing |
| 6 | Employee turns GPS off / denies permission | Manager sees `gps_off` / `permission_denied` |
| 7 | Employee phone loses network for 2 min | Manager sees `offline`, then `sharing` again on reconnect |
| 8 | Manager tries an employee outside their team | Ack error `not_allowed` |
| 9 | Token expired | `connect_error` "unauthorized" / REST `401`; app refreshes the token |
| 10 | Leave tracking open for more than 30 min | Manager gets `expired`; phone stops |
| 11 | Xiaomi/Oppo/Vivo device with default battery settings | Note how long the service survives; prompt for "No restrictions" |

---

## 11. FAQ

**Why not send the location through FCM?**
FCM isn't real-time. Messages can be delayed by seconds to minutes, and frequent sends get throttled. It's only used to wake the phone up.

**Do employees need the app open?**
No. A high-priority FCM message starts the foreground service. Sharing in the background needs "Allow all the time" location permission; without it, sharing only works while the app is in use.

**Does the existing notification socket (tags, `api_key`) still work?**
Yes, unchanged, for server-to-server use. **The app should connect with `auth: {token}` (its JWT), never `api_key`.** One JWT connection gets the location events and can also subscribe to notification tags (see [section 12](#12-receiving-notifications-in-the-app)).

**What happens if the phone sends location when nobody is watching?**
Nothing is stored. The reply says `keep_sharing: false` and the server sends `location_stop`, so a stuck service always shuts itself down.

**Can a manager see where an employee was 2 hours ago?**
No. Only the last known position is kept. Route history would be a separate feature.

---

# Part 2: Regular notifications

The same server also delivers normal notifications (announcements, "your leave was approved", shift reminders) to the attendance app. There are two ways a message reaches a phone:

| Channel | Reaches | Shows as | Use for |
|---|---|---|---|
| **FCM push** | Every phone whose FCM token the sender lists, even with the app closed | A system tray notification | Anything the user must see |
| **Socket.IO tag feed** | Only phones that are **connected right now** and subscribed to the tag | Whatever your app draws (feed card, banner, badge) | An instant in-app feed |

`broadcast` can do **both at once**: the live feed for online users, plus FCM for everyone else.

```
ATTENDANCE BACKEND                    WHITEFORCE SERVER                       ATTENDANCE APP
──────────────────                    ─────────────────                       ──────────────
POST notifications/create/  ───────►  saves title/body/image,
  (X-API-KEY)                         builds html_content
                          ◄─────────  {notification_id: 12}

POST notifications/broadcast/ ─────►  1) socket "notification" ───────────►  online app: add card
  {notification_id:12,                   to rooms att_user_42, ...
   tags:["att_user_42"],              2) FCM push ─────────────────────────►  closed app: tray notification
   fcm_tokens:[...]}

PATCH notifications/12/update/ ────►  socket "notification_updated" ──────►  replace card #12
DELETE notifications/12/delete/ ───►  socket "notification_deleted" ──────►  remove card #12
```

---

## 12. Receiving notifications in the app

### 12.1 FCM push (app closed or in background)

Normal notifications are sent with a `notification` block (title, body, image) **plus** a `data` block:

| `data` key | Meaning |
|---|---|
| `notification_id` | Server id of the notification (string) |
| `regarding` | Category text chosen by the sender, for example `"leave"` or `"attendance"`. Use it to decide which screen to open. |
| `html_content` | Ready-made HTML card (optional to use) |
| `image_url` | Image URL, or empty |

One-off WIRA pushes (`send-wira/`) carry the sender's own `metadata` keys, plus `regarding` and `tag` if given.

How Android behaves:

- **App in background or killed:** Android shows the tray notification by itself. Tapping it opens your launcher activity, with the `data` keys in `intent.extras`. Read `notification_id` / `regarding` there and navigate.
- **App in foreground:** `onMessageReceived` is called and **nothing is shown automatically**. Build the notification yourself, or show an in-app banner. See [section 14](#14-one-firebasemessagingservice-for-everything).

> Location commands (`location_request` / `location_stop`) are different: they are **data-only**, so `onMessageReceived` is always called and nothing is shown in the tray. Tell the two apart by `data["type"]`.

**FCM tokens for normal notifications:** the attendance backend chooses which tokens receive a push and passes them in the API call. So the app should send its FCM token to **both**:
1. the attendance backend (as today), for normal notifications, and
2. `POST attendance/location/device/` ([5.2](#52-register-the-phones-fcm-token-after-login)), so the location feature can wake the phone.

### 12.2 Live in-app feed over Socket.IO (app open)

Use the **same socket** as live location, connected with the user's JWT. Subscribe to tags with `?tags=` at connect time, or with `subscribe` afterwards:

```kotlin
val opts = IO.Options.builder()
    .setPath("/django/socket.io/")
    .setTransports(arrayOf("websocket"))
    .setAuth(mapOf("token" to jwt))
    .setQuery("tags=att_user_${userId},att_company_${companyId}")
    .build()
val socket = IO.socket("https://astro-buddy.in", opts)

socket.on("notification")         { args -> feed.add(args[0] as JSONObject) }
socket.on("notification_updated") { args -> feed.replace(args[0] as JSONObject) }   // match by notification_id
socket.on("notification_deleted") { args -> feed.remove((args[0] as JSONObject).getInt("notification_id")) }
socket.connect()

// later
socket.emit("subscribe",   JSONObject().put("tags", JSONArray(listOf("att_branch_5"))))
socket.emit("unsubscribe", JSONObject().put("tags", JSONArray(listOf("att_branch_5"))))
```

**Suggested tag names** (agree on these with the attendance backend; any string works):

| Tag | Who subscribes | Example use |
|---|---|---|
| `att_user_{user_id}` | That one user | "Your leave was approved" |
| `att_company_{company_id}` | Everyone in a company | "Office closed tomorrow" |
| `att_branch_{branch_id}` | Everyone in a branch | Shift change for one branch |
| `att_managers_{company_id}` | Managers only | "3 pending approvals" |

**Socket events for the feed:**

| Event | Payload |
|---|---|
| `connected` | `{"subscribed_tags": ["att_user_42", ...], "user": {...}}` |
| `notification` | `{"tag", "notification_id", "domain": "attendance", "title", "body", "regarding", "html_content", "image_url", "created_at"}` |
| `notification_updated` | Same shape as `notification`. Find the card by `notification_id` and **replace** it. |
| `notification_deleted` | `{"tag", "notification_id", "reason"}`. Remove the card. |
| `notification_status_update` | `{"tag", "notification_id", "success_count", "failure_count", "delivered_count", "seen_count"}` (reserved; not sent yet) |
| `subscribed` / `unsubscribed` | `{"subscribed_tags": [...]}` |

> - The socket feed only reaches **connected** phones. Messages sent while the phone is offline are **not replayed**. Anything important must also go out by FCM (pass `fcm_tokens` to `broadcast`).
> - Tag rooms are **not access-controlled**: a logged-in client can subscribe to any tag name. Don't put private details in a tag broadcast. Send private messages by FCM to that user's tokens instead.
> - A connection can hold at most 50 tags.

---

## 13. Sending notifications from the attendance backend

These calls are made **server-to-server** by the attendance backend, **never from the app**. Every call needs the header `X-API-KEY: <API_SECRET_KEY>`; a missing or wrong key returns `401`.

Base: `https://astro-buddy.in/django/api/attendance/notifications/`

### Step 1: `POST create/` stores the content

JSON or multipart (multipart if you upload an image file):

| Field | Required | Notes |
|---|---|---|
| `title` | ✅ | |
| `body` | ✅ | |
| `regarding` | optional | Category, for example `"leave"` |
| `image` | optional | File upload |
| `image_url` | optional | External image URL |

```bash
curl -X POST https://astro-buddy.in/django/api/attendance/notifications/create/ \
  -H "X-API-KEY: $API_SECRET_KEY" -H "Content-Type: application/json" \
  -d '{"title":"Leave approved","body":"Your leave for 2 Jan is approved.","regarding":"leave"}'
```
→ `201 {"notification_id": 12, "title": ..., "body": ..., "image_url": ..., "html_content": ..., ...}`

### Step 2: deliver it, choosing one of these

**a) `POST broadcast/`: live feed, plus optional FCM (recommended)**
```json
{ "notification_id": 12, "tags": ["att_user_42"], "fcm_tokens": ["<fcm token>", "..."] }
```
→ `200 {"message": "Broadcast completed.", "websocket": {"att_user_42": "dispatched"}, "fcm": {"success_count": 1, "failure_count": 0}}`

`tags` is required. `fcm_tokens` is optional: leave it out for a feed-only message.

**b) `POST send/`: FCM push only**
```json
{ "notification_id": 12, "fcm_tokens": ["<fcm token>", "..."] }
```
→ `200 {"message": "Notification dispatch completed.", "success_count": ..., "failure_count": ..., "failed_tokens": [...]}`

**c) `POST send-wira/`: one-off push, without creating a notification first**
```json
{ "fcm_token": ["<token>"], "title": "Shift reminder", "body": "Your shift starts at 9:00",
  "regarding": "shift", "tag": "shift_reminder", "imageUrl": "", "metadata": {"screen": "shifts"} }
```
`fcm_token` can be a single string or a list. `metadata` keys arrive in the FCM `data` block. Pushes with the same `tag` replace each other in the tray.

### Step 3 (optional): correct or recall it

| Call | Body | Effect |
|---|---|---|
| `PATCH {id}/update/` | any of `title`, `body`, `regarding`, `image`, `image_url`; optional extra `tags` | Saves the change and sends `notification_updated` to every tag it was broadcast to |
| `DELETE {id}/delete/` | optional `{"tags": [...], "reason": "..."}` | Soft-deletes it and sends `notification_deleted` to every tag it was broadcast to |

FCM pushes that were already delivered can't be recalled. Only the live feed is updated.

### Utility: `POST validate-tokens/`
```json
{ "fcm_tokens": ["<token>", "..."] }
```
Checks which tokens are still valid, so the backend can remove dead ones.

### Responses and limits

| Code | Meaning |
|---|---|
| `401` | Missing or wrong `X-API-KEY` |
| `400` | Bad domain or a required field missing |
| `404` | `notification_id` not found (or deleted) |
| `422` | Validation error (field-by-field details in the body) |
| `429` | Rate limit: create 30/min, send / broadcast / update / delete 20/min, per IP |

---

## 14. One FirebaseMessagingService for everything

An app can only have one `FirebaseMessagingService`. Route both kinds of message through it:

```kotlin
class AppMessagingService : FirebaseMessagingService() {

    override fun onMessageReceived(msg: RemoteMessage) {
        when (msg.data["type"]) {
            // ── Part 1: live location commands (data-only, high priority) ──
            "location_request" -> { LiveLocationService.start(this); return }
            "location_stop"    -> { LiveLocationService.stop(this);  return }
        }

        // ── Part 2: a normal notification while the app is in the FOREGROUND ──
        // (in background, Android already showed it in the tray)
        val title = msg.notification?.title ?: return
        val body  = msg.notification?.body ?: ""
        val id    = msg.data["notification_id"]
        val regarding = msg.data["regarding"]
        showLocalNotification(title, body, id, regarding)   // or an in-app banner
    }

    override fun onNewToken(token: String) {
        sendTokenToAttendanceBackend(token)                    // normal notifications
        whiteforceApi.post("attendance/location/device/",      // live location wake-up
            json = mapOf("fcm_token" to token, "platform" to "android"),
            headers = mapOf("Authorization" to "Bearer ${currentJwt()}"))
    }
}
```

And in your launcher activity, handle a tap on a tray notification:

```kotlin
override fun onCreate(savedInstanceState: Bundle?) {
    super.onCreate(savedInstanceState)
    intent.extras?.getString("notification_id")?.let { id ->
        openNotificationScreen(id, intent.extras?.getString("regarding"))
    }
}
```

---

*End of guide. Questions about the server go to the WhiteForce server team.*
