# J.A.R.V.I.S. Cross-Device Synchronization & Notification Protocol

This document defines the unified synchronization protocol and notification arbitration between the J.A.R.V.I.S. host backend (Windows laptop) and companion clients (Android phone, browser HUD).

---

## 1. Architecture Overview

- **Host (Laptop)**: Authoritative source of truth running FastAPI, SQLite, and the proactive notification engine.
- **Client (Android Companion / HUD)**: Periodic or WebSocket-connected companion maintaining a local cached database.
- **Entities Covered**:
  - `notes`: Personal notes, pinned snippets, drafts.
  - `reminders`: Due-time reminders and timers.
  - `tasks`: Action items, status tracking, progress metrics.

---

## 2. Sync Endpoints

### 2.1 Incremental Pull (`GET /api/sync/changes`)

Retrieves changes made since the client's last synchronization watermark.

- **URL**: `GET /api/sync/changes?since=<iso_timestamp>&types=notes,reminders,tasks`
- **Headers**:
  - `X-Device`: `phone` | `laptop` (updates device activity timestamp for notification routing)
- **Parameters**:
  - `since` *(optional)*: ISO 8601 UTC timestamp of previous sync. If omitted, returns all active records.
  - `types` *(optional)*: Comma-separated list (`notes,reminders,tasks`). Defaults to all three.

#### Response (`200 OK`)
```json
{
  "status": "ok",
  "server_time": "2026-11-03T11:00:00.000000Z",
  "since": "2026-11-03T10:00:00.000000Z",
  "changes": {
    "notes": [
      {
        "id": "note_123",
        "title": "Project Meeting",
        "content": "Discuss architecture",
        "is_pinned": true,
        "is_archived": false,
        "created_at": "2026-11-03T09:00:00Z",
        "updated_at": "2026-11-03T10:15:00Z",
        "version": 2,
        "origin_device": "laptop"
      },
      {
        "id": "note_old",
        "deleted_at": "2026-11-03T10:20:00Z"
      }
    ],
    "reminders": [
      {
        "id": 42,
        "client_id": "phone_rem_99",
        "text": "Stand up and stretch",
        "due_at": "2026-11-03T12:00:00Z",
        "status": "PENDING",
        "kind": "reminder",
        "snoozed_until": null,
        "dismissed_at": null,
        "completed_at": null,
        "created_at": "2026-11-03T10:05:00Z",
        "updated_at": "2026-11-03T10:05:00Z",
        "version": 1,
        "origin_device": "phone"
      }
    ],
    "tasks": [
      {
        "id": "task_abc",
        "title": "Run security audit",
        "status": "in_progress",
        "progress": 50,
        "updated_at": "2026-11-03T10:30:00Z",
        "version": 3
      }
    ]
  }
}
```

### 2.2 Tombstones (Soft Deletion)
When any record is deleted, it is never dropped silently from SQLite. Instead:
- `deleted_at` is set to the current UTC ISO timestamp.
- `updated_at` is updated.
- `version` is incremented.
- The sync endpoint returns `{ "id": ..., "deleted_at": "<iso>" }`.
- Companion clients upon seeing `deleted_at` remove the item from their local SQLite cache.

---

### 2.3 Batch Push (`POST /api/sync/push`)

Pushes local modifications from companion clients to the backend.

- **URL**: `POST /api/sync/push`
- **Payload**:
```json
{
  "device": "phone",
  "notes": [...],
  "reminders": [...],
  "tasks": [...]
}
```

#### Conflict Resolution: Last-Write-Wins (LWW)
1. Each record includes `updated_at` (ISO 8601 UTC) and an integer `version`.
2. When the backend receives an item:
   - If `incoming.updated_at >= existing.updated_at`: The incoming update is applied, and `applied` count increments.
   - If `incoming.updated_at < existing.updated_at`: The server's version is newer; the incoming write is rejected and `conflicts_ignored` increments.
3. If an incoming item includes a non-null `deleted_at`, the tombstone is applied if `updated_at >= existing.updated_at`.

#### Response (`200 OK`)
```json
{
  "status": "ok",
  "server_time": "2026-11-03T11:00:05.123456Z",
  "applied": {
    "notes": 2,
    "reminders": 1,
    "tasks": 0
  },
  "conflicts_ignored": 0
}
```

---

## 3. Double-Notification & Audible Alert Arbitration

### Problem
If the user has both their laptop HUD open and their Android phone nearby, a due reminder or timer could trigger audible speech synthesis (Piper TTS) on both devices simultaneously, creating distracting echo and double-announcements.

### Arbitration Rules (60-Second Window)
1. Interaction timestamps for both `laptop` and `phone` are tracked continuously in `app/core/device_tracker.py` on every API call, chat turn, or WebSocket frame.
2. When a reminder or timer triggers:
   - **Both active within 60s**: The primary device is whichever device the user interacted with most recently. The primary device plays the audible TTS announcement. The secondary device receives a **silent / visual notification only** (no voice TTS).
   - **Only one active within 60s**: That device is selected as the audible primary.
   - **Neither active within 60s**: The host laptop defaults to the audible primary (desktop balloon alert and system voice).
3. The broadcast event payload carries:
   - `evidence.audible_device`: `'laptop'` or `'phone'`.
   - `evidence.audible`: `true` for the primary device, `false` for secondary clients.

---

## 4. Timers, Snooze, and Dismiss Semantics

### 4.1 Schema
The `reminders` table stores both reminders and timers:
- `kind`: `'reminder'` or `'timer'`.
- `due_at`: UTC ISO timestamp when the reminder or timer expires.
- `snoozed_until`: UTC ISO timestamp or `NULL`. If in the future, the item does not fire until that time.
- `dismissed_at`: UTC ISO timestamp or `NULL`. If non-null, the item is permanently suppressed.
- `completed_at`: UTC ISO timestamp or `NULL`.
- `delivered_by`: `'laptop'` or `'phone'`.

### 4.2 Operations & Endpoints
- **Snooze**: `POST /api/reminders/{id}/snooze` (Payload: `{"minutes": 10}`). Postpones firing to `now + minutes`.
- **Dismiss**: `POST /api/reminders/{id}/dismiss`. Marks status `DISMISSED` so it never fires again.
- **Complete**: `POST /api/reminders/{id}/complete`. Marks status `COMPLETED`.
- **Create Timer**: `POST /api/timers` (Payload: `{"duration_seconds": 600, "label": "Tea"}`).
- **Cancel Timer**: `DELETE /api/timers/{id}`.

### 4.3 Offline Missed Alerts
If J.A.R.V.I.S. was shut down when a reminder or timer was due:
- Upon startup, `proactive_engine` scans for any overdue undelivered items.
- For timers: Announces `"(Timer for '<label>' finished while J.A.R.V.I.S. was stopped)"`.
- For reminders: Announces `"(Missed while offline: <text> - was due <formatted_time>)"`.
- Overdue items are marked delivered to prevent duplicate alerts.

---

## 5. Backward Compatibility
All existing REST endpoints remain fully supported:
- `/api/reminders` and `/reminders`
- `/api/reminders/sync` and `/reminders/sync`
- `/api/notes` and `/notes`
- `/api/notes/sync` and `/notes/sync`
- `/api/tasks` and `/tasks`
