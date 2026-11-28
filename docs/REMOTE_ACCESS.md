# J.A.R.V.I.S. Remote Access & Off-LAN Guide

This guide details secure, production-grade solutions for accessing your local J.A.R.V.I.S. host (Windows 11, HP Victus) from the Android companion app when away from your home Wi-Fi network.

---

## 1. Architectural Summary & Threat Model

By default, J.A.R.V.I.S. binds to `0.0.0.0:8000` on your local area network (LAN) when `JARVIS_ENABLE_LAN=true`. Exposing your workstation port directly to the public internet via port-forwarding on your home router is **strongly discouraged** because:
- Residential IP addresses are constantly scanned by automated bots.
- Cleartext HTTP exposes API tokens and conversation text to upstream snooping.
- Desktop management endpoints (app launch, terminal execution) require defense-in-depth.

Instead, three secure remote access strategies are supported:
1. **Tailscale (Mesh VPN - Recommended)**: Zero public ports, end-to-end WireGuard encryption, native MagicDNS.
2. **Cloudflare Tunnel (Zero Trust)**: HTTPS termination at Cloudflare edge, authenticated tunnel back to your laptop.
3. **SSH Reverse Tunnel**: Forwarding port 8000 via a remote cloud VPS using SSH keys.

---

## 2. Option 1: Tailscale (Recommended)

Tailscale creates a secure peer-to-peer mesh network (tailnet) using WireGuard. Neither your home router nor your Windows laptop requires port forwarding.

### Step 1: Install Tailscale on Windows 11 (HP Victus)
1. Download and install Tailscale from [tailscale.com/download](https://tailscale.com/download).
2. Sign in with your identity provider (Google, Microsoft, GitHub, etc.).
3. Note your laptop's Tailscale IPv4 address (e.g., `100.x.y.z`) or MagicDNS name (e.g., `hp-victus.tailnet-name.ts.net`).

### Step 2: Install Tailscale on Android Phone
1. Install Tailscale from the Google Play Store or F-Droid.
2. Sign in with the **same** identity account.
3. Toggle Tailscale VPN to **Connected**.
4. Test connectivity from the phone's browser by navigating to `http://100.x.y.z:8000/status`.

### Step 3: Configure Companion Settings
In the J.A.R.V.I.S. Android companion app:
- **Primary Endpoint (LAN)**: `http://192.168.1.x:8000` (used when at home).
- **Remote Endpoint**: `http://100.x.y.z:8000` (or `https://hp-victus.tailnet-name.ts.net:8000` if Tailscale HTTPS certificates are enabled).
- **Auth Token**: Pre-shared token generated via `python scripts/generate_token.py`.

The companion app will probe the LAN endpoint first (1.5s timeout). If unreachable, it automatically switches to the Tailscale remote endpoint and updates the status to `Connected (Remote)`.

---

## 3. Option 2: Cloudflare Tunnel (`cloudflared`)

Cloudflare Tunnel creates an outbound-only connection from your laptop to Cloudflare’s global edge.

### Prerequisites
- A registered domain name on Cloudflare.
- Cloudflare `cloudflared` CLI installed on Windows.

### Setup
1. Install `cloudflared`:
   ```powershell
   winget install Cloudflare.cloudflared
   ```
2. Authenticate and create a named tunnel:
   ```powershell
   cloudflared tunnel login
   cloudflared tunnel create jarvis-tunnel
   ```
3. Configure `config.yml`:
   ```yaml
   tunnel: <TUNNEL_UUID>
   credentials-file: C:\Users\USER\.cloudflared\<TUNNEL_UUID>.json
   ingress:
     - hostname: jarvis.yourdomain.com
       service: http://127.0.0.1:8000
     - service: http_status:404
   ```
4. Route DNS and start the tunnel:
   ```powershell
   cloudflared tunnel route dns jarvis-tunnel jarvis.yourdomain.com
   cloudflared tunnel run jarvis-tunnel
   ```
5. In the Android app Settings:
   - **Remote Endpoint**: `https://jarvis.yourdomain.com` (enforces TLS 1.3 automatically).

---

## 4. Option 3: SSH Reverse Tunnel

If you maintain a remote Linux VPS (e.g. Google Cloud, AWS, DigitalOcean):

1. On your Windows laptop, initiate an outbound SSH reverse tunnel:
   ```powershell
   ssh -N -R 8000:localhost:8000 user@your-vps.com -i ~/.ssh/id_ed25519
   ```
2. On the VPS, configure reverse proxy with Nginx and Let's Encrypt SSL:
   ```nginx
   server {
       server_name jarvis.yourdomain.com;
       listen 443 ssl;
       ssl_certificate /etc/letsencrypt/live/jarvis.yourdomain.com/fullchain.pem;
       ssl_certificate_key /etc/letsencrypt/live/jarvis.yourdomain.com/privkey.pem;

       location / {
           proxy_pass http://127.0.0.1:8000;
           proxy_set_header Host $host;
           proxy_set_header X-Real-IP $remote_addr;
           proxy_http_version 1.1;
           proxy_set_header Upgrade $http_upgrade;
           proxy_set_header Connection "upgrade";
       }
   }
   ```

---

## 5. Security & Client Hardening

### Pre-Shared Bearer Token Authentication
All companion requests must include a pre-shared token:
```http
Authorization: Bearer <JARVIS_API_KEY>
```
1. Generate a 256-bit secure token on your laptop:
   ```powershell
   python scripts/generate_token.py
   ```
2. Add to `.env`:
   ```env
   JARVIS_API_KEY=your_generated_64_character_hex_token
   ```
3. On the Android companion app, the token is saved into hardware-backed encrypted storage (`flutter_secure_storage` / Android Keystore) rather than plaintext preferences.

### Cleartext Traffic Policy
- Release builds of the Android app enforce `android:usesCleartextTraffic="false"` in `AndroidManifest.xml`.
- Any connection to an external remote endpoint **must** use HTTPS/TLS.
- Cleartext HTTP is restricted strictly to local debug testing.

---

## 6. Verification Tooling

Verify any endpoint from PowerShell using the diagnostic script:

```powershell
# Test local backend:
python scripts/check_remote_setup.py http://127.0.0.1:8000

# Test remote Tailscale or Cloudflare endpoint with token:
python scripts/check_remote_setup.py https://jarvis.yourdomain.com --token "your_token_here"
```

The script reports round-trip latency, TLS handshake version, and authentication status.
