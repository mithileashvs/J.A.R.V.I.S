# J.A.R.V.I.S. LAN Access & Network Security Guide

## 1. Overview & Default Security Posture

By default, J.A.R.V.I.S. binds strictly to `127.0.0.1` (IPv4 loopback) on port `8000`. In this default mode:
- The backend is completely inaccessible to external machines, other devices on your local network (LAN), or the internet.
- Local browser (`http://127.0.0.1:8000`) and local WebSocket clients communicate seamlessly without authentication overhead.
- Wildcard CORS (`*`) is disabled. Only explicit local origins (`http://localhost:8000`, `http://127.0.0.1:8000`, etc.) are permitted.

---

## 2. Opt-In Authenticated LAN Mode

LAN mode allows authorized devices on your local network (such as the companion Android application or a secondary device) to communicate with the J.A.R.V.I.S. backend when running.

### Configuration (`.env` or Environment Variables)

To enable LAN access, set the following environment variables in your `.env` file:

```env
# Enable LAN mode (default: false)
JARVIS_ENABLE_LAN=true

# Secure API Token (MANDATORY when LAN mode is true; minimum 16 characters)
# Generate a cryptographically secure token, e.g., using:
# python -c "import secrets; print(secrets.token_hex(32))"
JARVIS_API_KEY=your-secure-64-character-token-here

# Optional: Allowed CORS Origins for LAN clients (comma-separated)
# JARVIS_ALLOWED_ORIGINS=http://127.0.0.1:8000,http://localhost:8000,http://192.168.1.100:8000
```

### Fail-Closed Startup Validation
If `JARVIS_ENABLE_LAN=true` is set without a valid `JARVIS_API_KEY` (or if the key is shorter than 16 characters), J.A.R.V.I.S. **fails closed** and terminates immediately at startup with an explanatory error. The server will never bind to `0.0.0.0` in an unauthenticated state.

---

## 3. Client Authentication Protocol

### REST Endpoints
All non-public endpoints (including `/chat`, `/tools/run`, `/history`, `/sessions`, and `/agent/*`) require the standard HTTP Authorization header:

```http
Authorization: Bearer <JARVIS_API_KEY>
```

Public endpoints (`/`, `/status`, `/api`, `/voice/ready` GET) remain available for health checking and readiness probes without exposing sensitive user data or tool invocation capabilities.

### WebSocket Connection (`/ws/conversation`)
Tokens are **never** passed in the WebSocket URL (which would leak credentials in server access logs and browser history).

1. Connect to `ws://<HOST>:8000/ws/conversation`.
2. The server accepts the initial connection into an unauthenticated staging state (no private history is broadcast, and no tool execution is permitted).
3. The client sends an initial authentication frame within 5 seconds:
   ```json
   {
     "type": "auth",
     "token": "<JARVIS_API_KEY>"
   }
   ```
4. If valid, the server replies:
   ```json
   {
     "type": "auth_success",
     "message": "Authentication successful."
   }
   ```
   and immediately follows with the `connected` session payload.
5. If invalid or timed out, the WebSocket connection is closed with close code `4401`.

---

## 4. Windows Firewall Configuration (Private Network Profile Only)

> [!CAUTION]
> Never open firewall ports on Public network profiles (e.g., public Wi-Fi networks, cafes, airports). Only allow inbound access on your **Private** network profile.

### Step 1: Ensure Your Network Profile is Private
1. Open Windows **Settings** > **Network & Internet** > **Wi-Fi** (or **Ethernet**).
2. Click on your active connection.
3. Under **Network profile type**, ensure **Private network** is selected.

### Step 2: Create Inbound Firewall Rule (Manual PowerShell Command)
Run PowerShell as Administrator to allow inbound TCP traffic on port 8000 **strictly for Private profiles**:

```powershell
New-NetFirewallRule -DisplayName "J.A.R.V.I.S. Backend (LAN Mode - Private Only)" `
                    -Direction Inbound `
                    -LocalPort 8000 `
                    -Protocol TCP `
                    -Action Allow `
                    -Profile Private
```

### Step 3: Removing the Rule When Done
To remove the firewall exception at any time:

```powershell
Remove-NetFirewallRule -DisplayName "J.A.R.V.I.S. Backend (LAN Mode - Private Only)"
```

---

## 5. Loopback HUD Token Bootstrap (`/api/auth/token`)

The `/api/auth/token` endpoint allows the local browser-based HUD frontend to acquire the session Bearer token upon initial load without requiring manual credential entry. To ensure strict defense-in-depth, this endpoint protects against **remote network hosts** (blocking any non-loopback IP or forwarded proxy header with HTTP 403), **DNS rebinding attacks** (enforcing allowed `Host` and `Origin` headers matching localhost/127.0.0.1), and **malicious cross-site browser tabs** (enforcing `Sec-Fetch-Site != "cross-site"`, strict CORS, and requiring the custom identification header `X-Jarvis-Client: hud` alongside per-IP rate limiting). However, this bootstrap mechanism does **not** protect against other untrusted software or scripts running locally on this laptop under the user's operating system account; any process executing locally with user privileges can communicate directly with loopback sockets. Host-level containment against untrusted local binaries relies on OS-level account permissions and process sandboxing.

