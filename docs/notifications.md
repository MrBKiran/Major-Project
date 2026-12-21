# Notifications

What an owner hears about, where it reaches them, and what has to be set up
before a real phone gets a push.

## What an owner is told

| What happened | Title | Opens | Sent by |
|---|---|---|---|
| A part is predicted to fail soon | "Water pump needs attention" | Evidence screen | The customer engagement agent, after a fleet run, when the owner has not agreed to calls (with calls on, the agent phones instead). At most once a day per part. |
| A booking is made (app, assistant or agent) | "Service booked" | Booking | `owner_service.book`, the assistant, the agent |
| A booking is moved | "Service moved" | Booking | `owner_service.reschedule` (not when "moved" to the slot it already has) |
| A booking is cancelled, by the owner or the centre | "Service cancelled" | Booking | `owner_service.cancel`, `scheduling.cancel_appointment` |
| The booking is tomorrow (India time) | "Service tomorrow" | Booking | The reminder sweep, every 15 minutes while the server runs. Once per booking. |

Bodies say a centre and a local time ("Western Auto, Pune · Tue 22 Dec, 10:00"),
never an id or an ISO timestamp.

## Where it reaches them

Every notification goes to two places (`backend/app/notifications.py`):

1. **The in-app inbox** (`notifications` table), always. The owner reads it on
   the web (Inbox on the owner dashboard) and on the phone (Account → See
   notifications). `GET /api/me/notifications`, `POST /api/me/notifications/read`.
2. **A push to each of their phones**, when they said yes to notifications
   (Account → profile → notifications) and the app is installed and signed in.

A message carries a dedupe key, so a retry, a second sweep or a re-scored car
never sends the same thing twice. Nothing here can fail the booking or agent
run that sent it. Deleting the account deletes its notifications.

## Turning on real pushes

In development `PUSH_PROVIDER=console` prints pushes in the server log. For
real phones, once:

1. **Expo project.** Sign in at expo.dev, create a project for the app (slug
   `autosaarthi`), and copy its **project id**.
2. **Firebase (Android).** In the Firebase console create a project, add an
   Android app with package **`io.autosaarthi.owner`**, and download
   **`google-services.json`**. Keep it out of git (it is in `.gitignore`).
3. **Give Expo the FCM key.** In Firebase: Project settings → Service accounts →
   Generate new private key. Upload that JSON in expo.dev → the project →
   Credentials → Android → FCM V1 service account key.
4. **Build the app with both:**
   ```
   cd mobile
   set EAS_PROJECT_ID=<project id>                       (PowerShell: $env:EAS_PROJECT_ID="<id>")
   set GOOGLE_SERVICES_FILE=./google-services.json
   npx expo run:android            (or: eas build -p android)
   ```
   Without `EAS_PROJECT_ID` the app cannot get a push token, and Account says
   notifications are not available in this build.
5. **Point the server at Expo:** in `.env`, `PUSH_PROVIDER=expo`. If you turn on
   *enhanced push security* for the Expo project, also set `EXPO_ACCESS_TOKEN`.
6. **Apply the database change:** `cd backend && python -m alembic upgrade head`
   (adds the `notifications` table).

iOS needs an Apple developer account and an APNs key uploaded to Expo in the
same Credentials page; it is not set up.

## Checking it

Sign in on the phone, allow notifications, then book a service from the app:
"Service booked" should arrive on the lock screen and in Account → See
notifications. The server log shows `push` errors if Expo refused the message.
