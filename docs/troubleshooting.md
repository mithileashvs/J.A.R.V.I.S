# J.A.R.V.I.S. Troubleshooting Guide 🛠️

This guide covers common issues, root causes, diagnostics, and step-by-step resolutions for J.A.R.V.I.S.

---

## 1. Chat Not Responding / Blank HUD Messages

### Symptoms
- Typing a message or sending a voice transcript does not display the user message in the chat bubble.
- No response bubble is generated and the status indicator remains disconnected or silent.

### Root Cause
- Cached legacy frontend JavaScript (`app.js`) throwing runtime `ReferenceError` during bubble rendering.
- Bootstrap token failure or client-side WebSocket connection timing out.

### Resolution Steps
1. **Run System Doctor**:
   ```powershell
   python scripts/doctor.py
   ```
   Ensure all checks (Python, dependencies, database, token bootstrap, and WebSocket) report `[PASS]`.
2. **Hard Refresh HUD in Browser**:
   Press **`Ctrl + F5`** (or `Ctrl + Shift + R`) to force the browser to discard old cached JavaScript and fetch the latest `frontend/app.js`.
3. **Inspect Browser Console**:
   Press `F12` -> Console. Verify there are no red unhandled exception traces. Check the top status chip:
   - `ONLINE` (green): All systems nominal.
   - `DEGRADED` (amber): Backend connected, but Ollama or voice engine offline.
   - `OFFLINE` (red): Backend unreachable. Check `python -m app.launcher`.

---

## 2. Vision Model Timeout / High-Resolution Image Delays

### Symptoms
- Image analysis takes over 60 seconds or fails with timeout error.

### Root Cause
- Extremely large images (4K or raw mobile photos) exceed CPU memory bandwidth or generation budgets.

### Resolution Steps
- **Automatic Downscaling**: J.A.R.V.I.S. automatically clamps images to a maximum dimension of 1600px using high-fidelity Lanczos resampling before vision encoding.
- **Attachment Cache**: Re-asking questions about the same image uses SHA-256 caching so vision analysis is not recomputed.
- **Model Check**: Confirm `qwen3.5:4b` is pulled:
  ```powershell
  ollama list
  ollama pull qwen3.5:4b
  ```

---

## 3. Faster-Whisper `cublas64_12.dll` Not Found

### Symptoms
- Log shows warning: `Could not load library cublas64_12.dll. Error code 126`.

### Root Cause
- Faster-Whisper (CTranslate2) attempted to load NVIDIA CUDA 12 runtime DLLs, which were not in the system DLL search path.

### Resolution Steps
- **Automatic Fallback Active**: J.A.R.V.I.S. features an automatic safeguard in `resolve_stt_device()`. When CUDA is absent, it falls back seamlessly to CPU `int8`.
- **Performance**: On modern x86_64 CPUs, CPU `int8` transcribes 3.0s of audio in **0.56 seconds** (5.6x faster than real-time), meaning local voice operates smoothly without GPU dependencies.
- **To Enable GPU STT (Optional)**: Install NVIDIA CUDA Toolkit 12.x and ensure `bin/` is present in your Windows `PATH`.

---

## 4. NVIDIA GPU Lost / "GPU is lost. Reboot the system"

### Symptoms
- `nvidia-smi` outputs: `GPU is lost. Reboot the system to recover this GPU. No devices were found.`
- Ollama inference shifts entirely to CPU cores, causing higher response latencies (20–40s).

### Root Cause
- The Windows graphics kernel unbinds a GPU after an unrecoverable PCIe bus error or aggressive power state transition.

### Resolution Steps
1. **Reboot Windows**: A full reboot power-cycles the PCIe controller and re-enumerates the GPU.
2. **Safe CPU Operation**: While operating on CPU, J.A.R.V.I.S. enforces `num_ctx=2048` with a generation reserve policy to prevent system out-of-memory errors.

---

## 5. DNS Rebinding & Cross-Site Origin Blocks (HTTP 400 / 403)

### Symptoms
- API requests fail with `400 Bad Request: Host header '...' is not allowed` or `403 Forbidden: Origin not allowed`.

### Root Cause
- J.A.R.V.I.S. implements strict DNS rebinding and cross-origin protections (S1 security rule) to prevent malicious websites from manipulating local developer tools.

### Resolution Steps
- **Access via Loopback**: Always browse to `http://localhost:8000` or `http://127.0.0.1:8000`.
- **LAN Access Configuration**: If accessing from the Android Companion or another local network machine:
  1. Set `ENABLE_LAN=true` in `.env`.
  2. Set `JARVIS_API_KEY=<your-secret-key>` in `.env`.
  3. Include the Authorization header: `Authorization: Bearer <your-secret-key>`.
