# J.A.R.V.I.S. Android Companion Physical Verification Matrix

This document defines the physical hardware test matrix for the J.A.R.V.I.S. Android companion application (`android_companion`), fulfilling Phase 4 Task A1 and Phase 4.5 audit requirements.

Per Hard Rule 5 ("Never claim physical phone functionality without physical device evidence"), every scenario in this matrix requires physical device verification or emulator verification under real OS conditions. Where automated tests verify protocol correctness at the Dart/Python layer, corresponding unit test references are provided in the Evidence column, while the physical device execution status remains strictly `NEEDS-MANUAL-TEST` until executed on hardware.

> [!IMPORTANT]
> **Mobile-data support is only "working" when rows 3, 4, 9, and 10 pass on my phone.**

### Transport Stack & Cleartext Traffic Guard Policy
- **REST HTTP stack**: `BackendClient` uses `GuardedHttpClient` (`android_companion/lib/services/cleartext_guard.dart`), which wraps `package:http` (`IOClient` / `dart:io` `HttpClient`) to enforce fail-closed security before any socket is opened or `Authorization` headers are transmitted.
- **WebSocket stack**: `BackendClient.connectWebSocket()` validates URLs against `CleartextGuard.validateUrl()` before invoking `package:web_socket_channel` (`IOWebSocketChannel`).
- **Native Android layer**: Zero Java/Kotlin HTTP clients (`HttpURLConnection`, `OkHttp`, `Cronet`, `WebView`) exist in `android_companion/android/app/src/main/kotlin`.
- **Policy enforcement**: `android:usesCleartextTraffic="false"` in `AndroidManifest.xml` configures Android's Java `NetworkSecurityPolicy`. Because `dart:io` opens native OS sockets directly, usesCleartextTraffic="false" does not protect Dart traffic directly. Therefore, `CleartextGuard` enforces strict in-app network boundaries across all Dart socket traffic:
  - **Permitted cleartext (`http://`, `ws://`)**: Literal IP addresses in loopback (`127.0.0.0/8`, `::1`), RFC1918 private LAN (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`), Carrier-Grade NAT (`100.64.0.0/10`), and the literal hostname `"localhost"`.
  - **Prohibited cleartext**: All external hostnames (including `*.ts.net`), public IPv4/IPv6 addresses, and untrusted redirect destinations require `https://` or `wss://`.
  - **Redirect security**: `GuardedHttpClient` validates all 3xx redirect destinations (`Location` header) and immediately aborts requests that attempt to redirect to prohibited cleartext endpoints.
  - **Physical verification**: Release-device Android 9+ verification remains `NEEDS-MANUAL-TEST`.

---

## Core Hardware Test Matrix (14 Scenarios)

| # | Scenario | Steps | Expected Result | Evidence Column | Result Sheet Status |
|---|---|---|---|---|---|
| **01** | Same Wi-Fi | 1. Start workstation backend with `JARVIS_ENABLE_LAN=true` and confirm Windows Firewall allows TCP `8000` on private Wi-Fi.<br>2. Connect Android 9+ phone (release APK) and laptop to the same local Wi-Fi SSID.<br>3. In companion Settings, set `Workstation LAN IP` (`192.168.x.x`), `Backend Port` (`8000`), enter `API Key / Bearer Token`, leave `Remote / Tailscale URL` empty, toggle LAN on, tap Save, then tap Test.<br>4. Send a `/chat` message and verify live WebSocket connection (`ws://192.168.x.x:8000/ws/conversation`). | `IOClient` (`dart:io` `HttpClient`) connects over plain `http://192.168.x.x:8000` without requiring HTTPS on home LAN (`useTls=false`), completes unauthenticated `/status` + HMAC `/api/auth/challenge` + authenticated `/api/auth/verify`, transitions to `Connected (LAN)`, authenticates `IOWebSocketChannel` (`ws://.../ws/conversation`), and syncs notes/reminders/chats. | Protocol: `BackendClient.verifyServerIdentity()` / `testConnection()` / `connectWebSocket()`; Unit: `tests/unit/test_auth_challenge.py`, `tests/security/test_s2_s4_s5_regression.py`, `android_companion/test/lan_auth_probe_test.dart`, `android_companion/test/backend_client_test.dart` | `NEEDS-MANUAL-TEST` |
| **02** | Different Wi-Fi | 1. Connect laptop to primary Wi-Fi and phone to a separate guest Wi-Fi SSID/isolated subnet.<br>2. Test with empty `remoteEndpoint`, then repeat with `remoteEndpoint` set to plain `http://<TAILSCALE_IP>:8000` (WireGuard active) or `https://<tunnel-domain>`. | When only LAN IP is set, LAN `http://192.168.x.x:8000` fails/times out cleanly (~1.5s) without leaking the Bearer token or crashing. When `remoteEndpoint` (`http://100.x.y.z:8000` or `https://...`) is configured and reachable, `probeConnectionWithFailover()` completes HMAC `/api/auth/challenge` on the remote URL and switches to `Connected (Remote)`. | Protocol: `BackendClient.probeConnectionWithFailover()`; Unit: `android_companion/test/remote_failover_test.dart`, `android_companion/test/backend_client_test.dart`; Network: Subnet isolation check | `NEEDS-MANUAL-TEST` |
| **03** | Mobile data | 1. Disable Wi-Fi on Android 9+ phone (release APK); enable cellular mobile data (LTE/5G) and activate Tailscale (or external HTTPS tunnel).<br>2. In companion Settings, set `Remote / Tailscale URL` to `http://<TAILSCALE_IP>:8000` (e.g. `http://100.x.y.z:8000`, encrypted in transit by Tailscale WireGuard) OR `https://<tunnel-domain>`, then Save and trigger failover/sync.<br>3. Perform chat query, WebSocket link, note sync, and reminder lookup. | `probeConnectionWithFailover()` skips unreachable LAN IP, reaches `remoteEndpoint` (`http://<TAILSCALE_IP>:8000` via `IOClient`/`dart:io` inside WireGuard or `https://...`), verifies server HMAC challenge, validates Bearer token, sends `/chat` + sync requests over HTTP and connects `ws://` / `wss://` WebSocket cleanly over cellular WAN. | Protocol: `SyncEngine.syncIncremental()`, `BackendClient.probeConnectionWithFailover()`; Unit: `android_companion/test/remote_failover_test.dart`, `android_companion/test/sync_engine_test.dart`, `android_companion/test/backend_client_test.dart`; Network: WAN cellular + Tailscale/tunnel route | `NEEDS-MANUAL-TEST` |
| **04** | Colliding LAN address | 1. Configure phone on a network where another device occupies the saved host IP (or rogue host on same IP).<br>2. Trigger companion connection attempt. | Companion verifies host server fingerprint/TLS certificate and HMAC handshake signature (`/api/auth/challenge`) before transmitting authentication token; token is NOT transmitted to untrusted device. | Security: Host certificate & HMAC token guard (`BackendClient.verifyServerIdentity()`); Unit: `tests/unit/test_auth_challenge.py`, `tests/security/test_s2_s4_s5_regression.py`, `android_companion/test/lan_auth_probe_test.dart` | `NEEDS-MANUAL-TEST` |
| **05** | Laptop unavailable | 1. Put laptop to sleep or terminate J.A.R.V.I.S. backend service.<br>2. Open companion app on phone.<br>3. Create local notes, set local reminders and timers, and open calculator. | Companion operates seamlessly offline; local reminders, timers, notes, and calculator execute locally without depending on laptop; local persistence queues mutations for later sync. | Native: `SharedPreferences` local store + Android `AlarmManager`; Unit: `android_companion/test/reminder_service_test.dart`, `android_companion/test/reminder_enhanced_test.dart`, `android_companion/test/offline_capabilities_test.dart` | `NEEDS-MANUAL-TEST` |
| **06** | Android offline / airplane mode | 1. Toggle Airplane mode ON on phone (all network interfaces disabled).<br>2. Create 3 notes and mark 2 tasks complete.<br>3. Navigate through UI. | Companion detects network loss, displays offline indicator, writes all mutations to local `SharedPreferences` store with pending sync flags, and UI remains responsive without hang. | Storage: `SharedPreferences` (`NoteService`, `ReminderService`, `SyncEngine`); Unit: `android_companion/test/sync_engine_test.dart`, `android_companion/test/offline_capabilities_test.dart` | `NEEDS-MANUAL-TEST` |
| **07** | Backend restart mid-session | 1. Establish active WebSocket and sync session between phone and host.<br>2. Restart backend process on laptop (`uvicorn` / server restart).<br>3. Observe companion behavior during and after restart. | Companion marks `ConnectionStatus.error` / `ConnectionStatus.disconnected` on socket drop, `HomeScreen` polls `BackendClient.checkStatus()` every 15s (`Timer.periodic`), and WebSocket session can re-establish once server recovers. | Protocol: `BackendClient.connectWebSocket()`, `BackendClient.checkStatus()`, `HomeScreen._checkBackendStatus()`; Unit: `android_companion/test/backend_client_test.dart`, `android_companion/test/remote_failover_test.dart` | `NEEDS-MANUAL-TEST` |
| **08** | Bad token | 1. Enter an invalid, malformed, or garbage token string in companion settings.<br>2. Tap "Connect" or trigger API operation. | Server rejects request with HTTP 401 Unauthorized; companion surfaces authentication failure (`ConnectionStatus.authError` / HTTP 401 error detail) without overwriting local state. | Protocol: `BackendClient.testConnection()`, `BackendClient.sendChatMessageDetailed()`; Unit: `tests/unit/test_auth_challenge.py`, `tests/security/test_phase1_security.py`, `android_companion/test/backend_client_test.dart` | `NEEDS-MANUAL-TEST` |
| **09** | Expired / rotated token | 1. Connect phone with valid token.<br>2. Rotate or revoke the token on host backend.<br>3. Trigger sync or background task from phone. | Host returns HTTP 401; companion identifies token revocation, updates status to auth error, preserves un-synced local data in `SharedPreferences`, and prompts user to re-authenticate. | Protocol: `SyncEngine.pushSyncWithRevisions()`; Unit: `tests/unit/test_phase4_reliable_sync.py`, `android_companion/test/sync_engine_test.dart` | `NEEDS-MANUAL-TEST` |
| **10** | Reconnect after toggling Wi-Fi / mobile data | 1. Connect companion over Wi-Fi with active session.<br>2. Disable Wi-Fi so phone shifts to mobile data (or toggle Wi-Fi OFF and ON).<br>3. Verify connection recovery. | Periodic `HomeScreen` status check (`Timer.periodic` 15s) / `BackendClient.probeConnectionWithFailover()` detects endpoint availability transition between LAN and configured remote endpoint and re-establishes connectivity (`connectWebSocket()`). | Protocol: `BackendClient.probeConnectionWithFailover()`, `BackendClient.connectWebSocket()`; Unit: `android_companion/test/remote_failover_test.dart` | `NEEDS-MANUAL-TEST` |
| **11** | Sync conflict (edit same task on both while offline) | 1. Take phone offline.<br>2. Edit task title to "Desktop Version" on host.<br>3. Edit same task title to "Phone Version" (or mark completed) on phone.<br>4. Reconnect phone to sync. | Monotonic revision engine detects concurrent modification: task completion wins if completed, or server creates conflict copy preserving both versions in `sync_conflicts`; no silent overwrite. | Unit: `tests/unit/test_phase4_reliable_sync.py::test_two_devices_offline_edit_task_winner_and_conflict` | `NEEDS-MANUAL-TEST` |
| **12** | Alarm fires with app swiped away, persona text, no "Sir" | 1. Schedule a precise alarm/reminder for 3 minutes ahead.<br>2. Swipe companion app away from Android recent tasks switcher (kill UI process).<br>3. Observe device when alarm timestamp is reached. | Android `AlarmManager.setExactAndAllowWhileIdle` fires foreground broadcast; notification displays with sound/vibration; persona notification body uses J.A.R.V.I.S. voice and contains NO banned word "Sir". | Native: `ReminderAlarmReceiver.kt` / `AndroidManifest.xml`; Unit: `tests/unit/test_phase4_persona_consistency.py` | `NEEDS-MANUAL-TEST` |
| **13** | Alarm re-armed after phone reboot | 1. Schedule a reminder for 30 minutes ahead in companion.<br>2. Reboot physical Android phone.<br>3. After reboot, inspect scheduled alarms via `adb shell dumpsys alarm`. | Companion `BOOT_COMPLETED` broadcast receiver triggers on boot, reads active reminders from `FlutterSharedPreferences`, and re-registers them with `AlarmManager`. Alarm fires at scheduled time. | Native: `BootReceiver.kt` / `BOOT_COMPLETED` in `AndroidManifest.xml` | `NEEDS-MANUAL-TEST` |
| **14** | Cleartext http:// policy on Android 9+ | 1. Install the **release** APK (`flutter build apk --release`, which merges `android/app/src/main/AndroidManifest.xml` with `android:usesCleartextTraffic="false"` and excludes `src/debug/AndroidManifest.xml`) on a physical Android 9+ device.<br>2. Test plain `http://<LAN_IP>:8000` (same Wi-Fi) and plain `http://<TAILSCALE_IP>:8000` (Tailscale on mobile data) using Settings -> Test, `/chat`, and WebSocket `ws://`.<br>3. Attempt to configure prohibited cleartext destination (e.g. `http://my-laptop.ts.net:8000` or `http://8.8.8.8:8000`) and verify fail-closed Settings rejection.<br>4. Inspect `AndroidManifest.xml` and logcat for any OS policy rejection. | `AndroidManifest.xml` keeps `android:usesCleartextTraffic="false"` (governing Java HTTP APIs); because `dart:io` native sockets operate outside Java NetworkSecurityConfig, usesCleartextTraffic="false" does not protect Dart traffic directly. `CleartextGuard` (`GuardedHttpClient`) enforces in-app policy, permitting cleartext exclusively for loopback, RFC1918, CGNAT `100.64.0.0/10`, and localhost. Non-compliant cleartext URLs fail closed BEFORE opening any socket or sending `Authorization` headers, displaying clear Settings guidance. Prohibited redirects (302 to external hosts) are actively blocked. Release device verification remains `NEEDS-MANUAL-TEST`. | In-App Guard: `android_companion/lib/services/cleartext_guard.dart`; Native: `android:usesCleartextTraffic="false"` in `AndroidManifest.xml`; Automated: `android_companion/test/cleartext_guard_test.dart` (11 tests), `android_companion/test/backend_client_test.dart` | `NEEDS-MANUAL-TEST` |

---

## Extra Scenarios (Non-Core Matrix)

The following scenarios cover auxiliary device capabilities and extended stress tests outside the core 14 connectivity and lifecycle requirements:

| # | Scenario | Steps | Expected Result | Evidence Column | Result Sheet Status |
|---|---|---|---|---|---|
| **E1** | USB auto-pairing prompt | 1. Connect phone via USB with ADB debugging enabled.<br>2. Run desktop server and companion app. | Companion connects to desktop host via ADB reverse forward (`tcp:8000` -> `127.0.0.1:8000`); pairing prompt displays host server fingerprint for approval. | Protocol: `adb reverse tcp:8000 tcp:8000`; `BackendClient.testConnection()`; Unit: `android_companion/test/backend_client_test.dart` | `NEEDS-MANUAL-TEST` |
| **E2** | Camera frame capture via companion -> desktop vision pipeline | 1. Tap companion camera inspection button.<br>2. Capture photo of screen/document.<br>3. Transmit to desktop via POST `/chat` with base64 attachment or WebSocket `/ws/conversation`. | Image uploaded to desktop server; desktop runs vision pipeline (`ask_ollama_vision` / `qwen3.5:4b`) and returns visual analysis back to companion. | Protocol: `BackendClient.sendChatMessageDetailed()`; Unit: `tests/unit/test_phase4_documents.py`, `tests/unit/test_p1_document_intelligence.py`, `tests/unit/test_model_routing.py` | `NEEDS-MANUAL-TEST` |
| **E3** | Mic button tap-to-talk over WebSocket | 1. Tap floating microphone button on companion home screen.<br>2. Speak voice command: "What is the CPU usage?".<br>3. Release microphone button. | Audio stream transmitted via WebSocket `/ws/conversation` (`voice_audio` / `voice_text`) or transcribed via Android speech recognition; desktop processes turn and returns conversational voice/text response. | Protocol: `BackendClient.connectWebSocket()` frame dispatch; Unit: `tests/unit/test_phase3_voice_intelligence.py` | `NEEDS-MANUAL-TEST` |
| **E4** | 50 rapid note updates (batching test) | 1. Execute rapid UI edits generating 50 note mutations in 5 seconds on companion.<br>2. Trigger sync. | Mutations are pushed via `/api/sync/push` using monotonic revisions and `op_id` idempotency; server processes all 50 updates without rate-limit lockout or race conditions. | Protocol: `SyncEngine.pushSyncWithRevisions()`; Unit: `tests/unit/test_phase4_reliable_sync.py::test_replay_same_push_twice_idempotent`, `tests/unit/test_phase4_reliable_sync.py::test_connection_dropped_halfway_200_items_resumed` | `NEEDS-MANUAL-TEST` |

---

## Physical Device Execution Protocol

1. **Prerequisites**:
   - Physical Android device running Android 9+ (API level 28+, e.g. Android 10+/API 29+).
   - Host machine running J.A.R.V.I.S. with `JARVIS_ENABLE_LAN=true` on port `8000` (plain HTTP on home LAN / Tailscale interface, or behind a TLS reverse proxy / USB ADB forward `adb reverse tcp:8000 tcp:8000`).
   - Companion APK built in **release** mode (so `src/debug/AndroidManifest.xml`'s `usesCleartextTraffic="true"` override is NOT active): `flutter build apk --release`.

2. **Exact Device Test — Plain `http://` to LAN IP & Tailscale IP (Release Build)**:
   - **Pre-check on laptop**: Confirm `JARVIS_ENABLE_LAN=true` and `JARVIS_API_KEY` is set in `.env`, note your LAN IPv4 (`192.168.x.x`) and Tailscale IPv4 (`100.x.y.z`), and start backend listening on `0.0.0.0:8000`.
   - **Build & install release APK**:
     ```powershell
     cd android_companion
     flutter build apk --release
     adb install -r build\app\outputs\flutter-apk\app-release.apk
     ```
   - **Part A — Plain `http://` LAN check (Row 01 & Row 14)**:
     1. Connect phone and laptop to the same home Wi-Fi SSID (Tailscale OFF on phone).
     2. Open J.A.R.V.I.S. Companion -> **Settings -> Connection**: set LAN enabled ON, Host `192.168.x.x`, Port `8000`, enter Bearer token, leave Remote URL blank -> **Save** -> **Test**.
     3. Verify result banner shows `Connected & Authenticated (<ms>ms)`, navigate to Chat, send `"Hello JARVIS"`, verify AI reply over HTTP/WebSocket, and create/sync 1 note.
   - **Part B — Plain `http://` Tailscale check on cellular (Row 03 & Row 14)**:
     1. Turn **Wi-Fi OFF** on phone (cellular mobile data ON) and connect **Tailscale** app on both phone and laptop.
     2. In companion **Settings -> Connection**, set `Remote / Tailscale URL` to `http://100.x.y.z:8000` (keep Host `192.168.x.x`, Port `8000`), tap **Save**.
     3. Wait for status probe failover (~1.5–4.5s) or tap Status screen refresh; confirm status becomes `Connected (Remote)`, send a `/chat` turn, verify response, and trigger Notes/Reminders sync.
     4. Optional negative check: Turn Tailscale OFF and retry -> confirm clean timeout/unreachable message without app crash or credential leak.
   - **Log capture**:
     ```powershell
     adb logcat -d -s flutter:* Chromium:* NetworkSecurityConfig:* > release_cleartext_check.log
     ```
     Record pass/fail observations against rows 01, 02, 03, and 14 (`NEEDS-MANUAL-TEST` until executed).

3. **Execution Steps**:
   - For each scenario 01 through 14 (and extra scenarios E1-E4), execute the numbered steps exactly as defined.
   - Record logcat output: `adb logcat -s JARVIS:* Flutter:* > test_scenario_XX.log`.
   - Take screenshots of relevant UI states (pairing prompt, conflict banners, lockscreen notifications).
   - Update the **Result Sheet Status** column from `NEEDS-MANUAL-TEST` to `PASS` or `FAIL`, and append logcat/screenshot links to the **Evidence Column**.

---

## 4. Hardware Verification Results Sheet (Template)

> [!NOTE]
> Fill this section during physical hardware verification on an Android 9+ device. All rows are initially marked `NEEDS-MANUAL-TEST`.

- **Date of Test Run**: `[Unrecorded - Pending Physical Hardware Test]`
- **Device Model**: `[e.g. Google Pixel / Samsung Galaxy]`
- **Android OS Version**: `[e.g. Android 13 / 14]`
- **Build Target**: `build/app/outputs/flutter-apk/app-release.apk` (Release APK)
- **Host Machine LAN IP**: `[e.g. 192.168.1.50]`
- **Tailscale Host IP**: `[e.g. 100.85.x.y]`

| Row # | Scenario Name | Status | Observed Latency | Verified By | Notes / Log Reference |
|---|---|---|---|---|---|
| **01** | Same Wi-Fi (LAN HTTP + WS) | `NEEDS-MANUAL-TEST` | — | Tester | Pending physical Wi-Fi execution |
| **02** | Different Wi-Fi (Subnet Isolation + Remote Failover) | `NEEDS-MANUAL-TEST` | — | Tester | Pending guest network check |
| **03** | Mobile Data (Cellular WAN + Tailscale) | `NEEDS-MANUAL-TEST` | — | Tester | Pending cellular LTE/5G run |
| **04** | Colliding LAN Address (HMAC Guard) | `NEEDS-MANUAL-TEST` | — | Tester | Pending IP conflict probe |
| **05** | Laptop Unavailable (Offline Store) | `NEEDS-MANUAL-TEST` | — | Tester | Pending laptop sleep test |
| **06** | Android Airplane Mode (Local Mutations) | `NEEDS-MANUAL-TEST` | — | Tester | Pending airplane mode toggle |
| **07** | Backend Restart Mid-Session (WS Reconnect) | `NEEDS-MANUAL-TEST` | — | Tester | Pending server restart test |
| **08** | Bad Token (HTTP 401 Rejection) | `NEEDS-MANUAL-TEST` | — | Tester | Pending invalid token check |
| **09** | Expired / Rotated Token (Local Protection) | `NEEDS-MANUAL-TEST` | — | Tester | Pending token rotation check |
| **10** | Reconnect After Wi-Fi/Cellular Switch | `NEEDS-MANUAL-TEST` | — | Tester | Pending network handover check |
| **11** | Sync Conflict (Monotonic Revisions) | `NEEDS-MANUAL-TEST` | — | Tester | Pending concurrent edit check |
| **12** | Alarm Fires Swiped Away (AlarmManager) | `NEEDS-MANUAL-TEST` | — | Tester | Pending background alarm check |
| **13** | Alarm Re-Armed After Reboot (BootReceiver) | `NEEDS-MANUAL-TEST` | — | Tester | Pending device reboot check |
| **14** | Cleartext HTTP Policy on Android 9+ Release | `NEEDS-MANUAL-TEST` | — | Tester | Pending release build logcat verification |
| **E1** | USB Auto-Pairing Prompt (ADB Reverse) | `NEEDS-MANUAL-TEST` | — | Tester | Optional USB pairing check |
| **E2** | Camera Frame Capture -> Vision Pipeline | `NEEDS-MANUAL-TEST` | — | Tester | Optional camera capture check |
| **E3** | Mic Button Tap-to-Talk over WebSocket | `NEEDS-MANUAL-TEST` | — | Tester | Optional mobile mic check |
| **E4** | 50 Rapid Note Updates (Batching Idempotency) | `NEEDS-MANUAL-TEST` | — | Tester | Optional stress test |
