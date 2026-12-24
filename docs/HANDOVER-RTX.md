# AutoSaarthi: handover to the RTX laptop

Last updated: 24 December 2026.

This note explains what is in git, what is not, and how to get the project running on the new laptop. It contains no secret values. Where a secret is needed, the note says which file it lives in.

## 1. State of the code

- Branch `main` matches `origin/main` at commit `eb8c1bf` (PR #31 merged).
- PRs #28 to #31 are merged. Their remote branches still exist on GitHub and can be deleted.
- No tracked file has uncommitted changes.

Clone the repository on the RTX laptop:

```powershell
git clone https://github.com/MrBKiran/Major-Project.git D:\MajorProject
cd D:\MajorProject
```

## 2. What git does NOT hold (copy these by hand, on a USB drive)

The repository is public. The files below are kept out of git on purpose, so copy them yourself.

| Item | Why it is not in git | Where it goes |
|---|---|---|
| `.env` | Holds all secrets. Git ignores it. | Project root |
| `.claude/share/key.txt` | The private-link key for the public web app | `.claude/share/` |
| `.claude/share/bin/cloudflared.exe` | Tunnel tool, 53 MB | `.claude/share/bin/`, or re-download it (see section 6) |
| `.claude/share/gate.py`, `.claude/launch.json` | Local hosting helper and launch settings | `.claude/` |
| `docs/team/` | Four teammate documents, including the known weak points | `docs/team/` |
| `docs/project-documentation.md` and `.docx` | Full project documentation | `docs/` |
| `docs/slides/*.pptx` | Presentation decks | `docs/slides/` |
| `Project PPT/`, `Project Report/`, `Project Synopsis/`, `Research Paper/` | College submission material | Project root |
| `AutoSaarthi_Code_Snippets.docx` | Code snippets document | Project root |
| `C:\Users\Admin\Downloads\AutoSaarthi_Work_Diary_filled (1).pdf` | Work diary (still needs editing, see section 7) | Anywhere you keep documents |

`.claude/` is not committed because it holds the tunnel key and a binary. Do not commit it.

### Keys in `.env` (names only)

`GROQ_API_KEY`, `GOOGLE_API_KEY`, `LLM_PRIMARY`, `LLM_FAST`, `LLM_FALLBACK`, `DATABASE_URL`, `MQTT_HOST`, `MQTT_PORT`, `MQTT_TOPIC_PREFIX`, `CHROMA_PATH`, `DEMO_MODE`, `SIM_SPEED`, `PRERENDERED_AUDIO`, `UEBA_ENABLED`, `UEBA_POLICY_PATH`, `UEBA_AUDIT_PATH`, `ENVIRONMENT`, `JWT_SECRET`, `MFA_ENFORCEMENT`, `MFA_ENCRYPTION_KEY`, `GOOGLE_CLIENT_ID`, `SMS_PROVIDER`, `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM`, `PUSH_PROVIDER`, `EXPO_ACCESS_TOKEN`, `CORS_ORIGINS`.

Copy the whole `.env` file. Do not retype it.

**Important:** `MFA_ENCRYPTION_KEY` must stay the same as on this laptop. The stored two-factor secrets are encrypted with it. If it changes, those accounts can no longer sign in with two-factor.

## 3. Rotate these secrets before the panel

These were pasted into chat during the project. Treat them as exposed:

- The Groq API key (`GROQ_API_KEY`)
- The Twilio auth token (`TWILIO_AUTH_TOKEN`)
- The Google client secret, in the Google Cloud console

After rotating, put the new values in `.env` on the RTX laptop only.

## 4. Install on the RTX laptop

Install these first:

1. **Python 3.11** (this project used 3.11.9)
2. **Node.js 22.13 or newer.** Node 20 is too old for the phone app.
3. **Docker Desktop**, running
4. **Git**
5. **Android Studio** (optional, only for the phone emulator)

Then, in the project folder:

```powershell
cd D:\MajorProject
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

`setup.ps1` installs the Python and Node packages, starts the database and message broker in Docker, loads the demo data, and checks the model files. It takes several minutes the first time. Step 5 loads demo data only if the database is empty.

The model files and the synthetic data are already in git (`ml/artifacts/`, `data/`), so you do not need to retrain. To retrain later: `python ml/train/train_all.py`.

## 5. Run the project

Open a separate PowerShell window for each step below.

```powershell
# Database and message broker (setup.ps1 starts them; this restarts them)
docker compose up -d db mqtt

# Backend API, port 8010
cd D:\MajorProject\backend
..\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8010

# Telemetry storage (saves sensor readings to the database)
cd D:\MajorProject\backend
..\.venv\Scripts\python.exe -m app.ingest

# Web app, port 5174
cd D:\MajorProject\frontend
npm run dev -- --port 5174
```

Check the backend is up: open http://127.0.0.1:8010/api/health. It should report healthy.

Then open http://localhost:5174/login.

### Replay a real drive (optional, for the demo)

```powershell
cd D:\MajorProject
.venv\Scripts\python.exe simulator\replay_real.py --source carobd --file live4 --speedup 25 --port 1884
```

Replays last about a minute. Readings older than 24 hours do not count, so replay again shortly before you present.

### Refresh the demo cars (optional)

```powershell
cd D:\MajorProject\backend
..\.venv\Scripts\python.exe scripts\seed_telemetry.py
```

## 6. Phone app and public link

**Phone app (Expo):** needs Node 22.

```powershell
cd D:\MajorProject\mobile
npx expo start --port 8081
```

On an Android emulator, press `a`. On a real phone with USB debugging on, run `adb reverse tcp:8081 tcp:8081` and `adb reverse tcp:8010 tcp:8010`, then open the app in Expo Go. On the emulator, sign in with the email tab; phone codes only go to the backend log.

**Public link (for visitors):** the tunnel only runs while the RTX laptop is on.

1. Build the web app for the locked server:
   ```powershell
   cd D:\MajorProject\frontend
   npx vite build --outDir ..\.claude\share\dist --emptyOutDir
   ```
2. Start the locked server on port 8020. It serves the built app, requires the key in `key.txt`, and forwards `/api` and `/ws` to port 8010. It is `.claude/share/gate.py`.
3. Start the tunnel:
   ```powershell
   D:\MajorProject\.claude\share\bin\cloudflared.exe tunnel --no-autoupdate --url http://localhost:8020
   ```
   The address it prints changes every time the tunnel restarts. Visitors need the address plus `?key=` and the key from `key.txt`. Send the full link only.

If `cloudflared.exe` is missing, download it from Cloudflare's GitHub releases and check the checksum before running it.

**Google sign-in** only works at addresses listed in the Google Cloud console under **Authorized JavaScript origins**. Each new tunnel address must be added there. The list includes `http://localhost:5174`, and it may include an old tunnel address that no longer resolves.

Google sign-in is limited to test users. There are 9 listed, and anyone else is refused.

## 7. Open items, in priority order

1. **Work diary PDF.** The request was to remove all Phase 1 entries and set the duplicate "06" dates to 16, 17 and 18. Not done yet. The text source is `C:\Users\Admin\Downloads\ALL_DIARY_ENTRIES.txt`.
2. **Sensor ranges.** Four of eight checked sensors do not match real driving. The options were: recalibrate and retrain, find public data for the five unchecked sensors, or present it honestly. No decision taken yet.
3. **Rehearsal.** The four teammate demo scripts were rehearsed and corrected. Each teammate still needs to write their own "What I personally did" section in `docs/team/`.
4. **Known bug.** "Send to Manufacturing" changes the screen but sends nothing.
5. **Demo cleanup.** Ramesh's assistant chat still holds old test messages. Clear them before the panel sees the app.
6. **Phone app.** Not yet confirmed working on a real phone or the emulator screen.
7. **Presentation.** The 10-slide deck at `docs/slides/AutoSaarthi-presentation.pptx` has been drafted. Check student IDs and the banner text before presenting.

## 8. Useful documents (in the repository)

- `docs/running.md`: full run guide
- `docs/authentication.md`: sign-in setup, including Google
- `docs/real-driving.md`: real-driving data and the hybrid model
- `docs/design-system.md`: design tokens and styling
- `config/agent_policy.yaml`: what each agent may do, and the five red-team attacks
