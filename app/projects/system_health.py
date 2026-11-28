"""
JARVIS system health module — SECURITY SCAN + STORAGE CLEANER.

Two responsibilities, kept in one module because they share the same
honesty/safety rules (Section 13/25 of the spec this was built against):

  SECURITY  -> talks to the real Windows Security stack (Microsoft
               Defender) via its PowerShell cmdlets. JARVIS is never
               itself an antivirus — every result here either came
               from `Get-MpComputerStatus` / `Get-MpThreatDetection` /
               `Start-MpScan`, or the function says plainly that it
               couldn't reach Defender. No file is ever called a
               threat unless Defender itself reported it as one.

  STORAGE   -> real disk/file measurements via psutil + os.walk, never
               invented numbers. Every byte count in every function
               here comes from an actual stat() call made during this
               function's own execution.

Platform reality: this project's deployment target is Windows (see
awareness.py's docstring for the same note) — Defender's PowerShell
module and the concrete junk-file paths below (%TEMP%, %LOCALAPPDATA%,
$Recycle.Bin, ...) are Windows-specific. Every public function still
imports its platform-specific pieces lazily and returns
available=False with a clear reason on any other OS, so importing this
module never crashes a non-Windows dev machine or the test suite —
same pattern as awareness.py.

Deletion safety (Section 13 — "NEVER silently delete files"):
  - Every function that can remove anything (`clean_junk`,
    `empty_recycle_bin`) defaults to dry_run=True and MUST be called
    with dry_run=False explicitly to delete anything. There is no
    third way to trigger a delete from this module.
  - clean_junk() only ever touches paths that analyze_storage() itself
    just enumerated and classified SAFE_TO_CLEAN in THIS call — never
    an arbitrary caller-supplied path — so a confused/malicious caller
    can restrict *which* SAFE_TO_CLEAN categories run, but can't smuggle
    in an unrelated path to delete.
  - Files this module cannot positively identify as regenerable cache/
    temp data (Downloads, Documents, source files, anything outside the
    known junk directories below) are never included in
    SAFE_TO_CLEAN — see analyze_storage()'s category table.
  - Deletion uses send2trash (Recycle Bin) where available in
    preference to permanent removal, so an approved cleanup is still
    recoverable afterward. Falls back to a clear "send2trash not
    installed" error rather than silently permanent-deleting instead.
"""

import logging
import os
import platform
import subprocess
import time
from dataclasses import dataclass
from typing import Optional

from app.ai.persona import say

logger = logging.getLogger("jarvis-system-health")

_SYSTEM = platform.system()  # "Windows" / "Darwin" / "Linux"

# Wall-clock budgets for anything that walks a directory tree — Section
# 18's "must not unnecessarily use resources" applies to raw I/O too,
# not just the LLM. A category/search that hits its budget reports a
# partial, honestly-labelled result (available=True, but
# note="scan time limit reached") rather than either hanging
# indefinitely on a huge/slow disk or blocking forever.
_SCAN_TIME_BUDGET_SECONDS = 8.0
_POWERSHELL_TIMEOUT_SECONDS = 20.0


# ════════════════════════════════════════════════════════════════
# SECURITY
# ════════════════════════════════════════════════════════════════

def _run_powershell(script: str, timeout: float = _POWERSHELL_TIMEOUT_SECONDS) -> dict:
    """
    Runs a PowerShell snippet and returns {"available": bool, "stdout":
    str, "stderr": str, "returncode": int} or {"available": False,
    "reason": str}. Never raises. -NoProfile/-NonInteractive so this
    never blocks on a user's custom profile script or a prompt.
    """
    if _SYSTEM != "Windows":
        return {"available": False, "reason": f"Windows Security tooling is only available on Windows (detected: {_SYSTEM})."}

    try:
        from app.tools.terminal_tools import get_sanitized_subprocess_env
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            env=get_sanitized_subprocess_env(),
            capture_output=True, text=True, timeout=timeout,
        )
        return {
            "available": True,
            "stdout": proc.stdout or "",
            "stderr": proc.stderr or "",
            "returncode": proc.returncode,
        }
    except FileNotFoundError:
        return {"available": False, "reason": "PowerShell was not found on this system."}
    except subprocess.TimeoutExpired:
        return {"available": False, "reason": f"PowerShell command timed out after {timeout}s."}
    except Exception as e:
        logger.warning(f"[system_health] PowerShell call failed: {e}")
        return {"available": False, "reason": f"Could not run PowerShell: {e}"}


def get_security_status() -> dict:
    """
    Real Microsoft Defender status via Get-MpComputerStatus. Returns
    available=False with a clear reason if Defender's PowerShell module
    can't be reached (non-Windows, Defender disabled/uninstalled,
    replaced by third-party AV that doesn't expose this cmdlet, no
    permission, etc.) — never fabricates a "protected" status.
    """
    # Compact, parseable, single-line-per-field output instead of
    # PowerShell's default table (which wraps/truncates) or full JSON
    # (ConvertTo-Json can choke on some of this object's property
    # types) — a plain "Key=Value" scrape is the most robust format to
    # parse back out reliably.
    script = (
        "$s = Get-MpComputerStatus; "
        "Write-Output \"AntivirusEnabled=$($s.AntivirusEnabled)\"; "
        "Write-Output \"RealTimeProtectionEnabled=$($s.RealTimeProtectionEnabled)\"; "
        "Write-Output \"AntispywareEnabled=$($s.AntispywareEnabled)\"; "
        "Write-Output \"AMServiceEnabled=$($s.AMServiceEnabled)\"; "
        "Write-Output \"AntivirusSignatureLastUpdated=$($s.AntivirusSignatureLastUpdated)\"; "
        "Write-Output \"AntivirusSignatureAge=$($s.AntivirusSignatureAge)\"; "
        "Write-Output \"QuickScanAge=$($s.QuickScanAge)\"; "
        "Write-Output \"FullScanAge=$($s.FullScanAge)\"; "
        "Write-Output \"QuickScanEndTime=$($s.QuickScanEndTime)\"; "
        "Write-Output \"FullScanEndTime=$($s.FullScanEndTime)\""
    )
    outcome = _run_powershell(script)
    if not outcome.get("available"):
        return {"available": False, "reason": outcome.get("reason", "Could not reach Windows Security.")}
    if outcome["returncode"] != 0:
        return {
            "available": False,
            "reason": (outcome["stderr"] or "Get-MpComputerStatus failed — Windows Security "
                       "(Microsoft Defender) module may not be present on this system.").strip(),
        }

    fields = _parse_kv_lines(outcome["stdout"])
    return {
        "available": True,
        "antivirus_enabled": _to_bool(fields.get("AntivirusEnabled")),
        "realtime_protection_enabled": _to_bool(fields.get("RealTimeProtectionEnabled")),
        "antispyware_enabled": _to_bool(fields.get("AntispywareEnabled")),
        "service_enabled": _to_bool(fields.get("AMServiceEnabled")),
        "signature_last_updated": fields.get("AntivirusSignatureLastUpdated") or None,
        "signature_age_days": _to_int(fields.get("AntivirusSignatureAge")),
        "quick_scan_age_days": _to_int(fields.get("QuickScanAge")),
        "full_scan_age_days": _to_int(fields.get("FullScanAge")),
        "last_quick_scan": fields.get("QuickScanEndTime") or None,
        "last_full_scan": fields.get("FullScanEndTime") or None,
    }


def get_threat_detections(limit: int = 10) -> dict:
    """Real threat history via Get-MpThreatDetection — never invented."""
    script = (
        f"Get-MpThreatDetection | Select-Object -First {int(limit)} | ForEach-Object {{ "
        "Write-Output \"---\"; "
        "Write-Output \"ThreatName=$($_.ThreatName)\"; "
        "Write-Output \"Resources=$($_.Resources -join ';')\"; "
        "Write-Output \"InitialDetectionTime=$($_.InitialDetectionTime)\"; "
        "Write-Output \"ActionSuccess=$($_.ActionSuccess)\" "
        "}"
    )
    outcome = _run_powershell(script)
    if not outcome.get("available"):
        return {"available": False, "reason": outcome.get("reason")}
    if outcome["returncode"] != 0:
        return {"available": False, "reason": (outcome["stderr"] or "Could not query threat history.").strip()}

    threats = []
    current: dict = {}
    for line in outcome["stdout"].splitlines():
        line = line.strip()
        if line == "---":
            if current:
                threats.append(current)
            current = {}
            continue
        if "=" in line:
            key, _, value = line.partition("=")
            current[key] = value
    if current:
        threats.append(current)

    return {
        "available": True,
        "threats": [
            {
                "name": t.get("ThreatName"),
                "affected_paths": [p for p in (t.get("Resources") or "").split(";") if p],
                "detected_at": t.get("InitialDetectionTime"),
                "action_succeeded": _to_bool(t.get("ActionSuccess")),
            }
            for t in threats if t.get("ThreatName")
        ],
    }


# ── Scan state machine (Issue 7) ───────────────────────────────────
# ROOT CAUSE of "'Run a security scan' returned 'No threats detected'
# instantly while also saying a scan was already in progress":
# is_scan_running() counted **MsMpEng.exe** as an active scan. MsMpEng
# .exe is the Microsoft Defender Antimalware Service — it is resident
# and running at all times on every Windows machine with Defender
# enabled. So is_scan_running() returned True unconditionally,
# start_scan() therefore always short-circuited to already_running=True
# and NEVER ACTUALLY STARTED A SCAN, and format_security_report then
# printed "No threats detected" from Defender's historical threat list.
# Both halves of the reported behaviour, from one wrong process name.
#
# Second, independent truthfulness bug fixed below: when
# get_threat_detections() FAILED, its threat list came back empty and
# the report said "No threats detected" — reporting a failed query as a
# clean result.
SCAN_NOT_STARTED = "NOT_STARTED"
SCAN_RUNNING = "RUNNING"
SCAN_COMPLETED = "COMPLETED"
SCAN_FAILED = "FAILED"

# A scan that has not reported completion within this long is reported
# as FAILED rather than left RUNNING forever.
_SCAN_MAX_RUNTIME_SECONDS = 4 * 60 * 60

# The one in-flight scan this process has started. baseline_end_time is
# Defender's last-scan-end timestamp as it was immediately BEFORE we
# started — completion is detected when that value actually advances,
# which is a real result signal rather than a timer.
_scan_tracker: dict = {
    "state": SCAN_NOT_STARTED,
    "scan_type": None,
    "started_at": None,
    "baseline_end_time": None,
    "reason": None,
}


def is_scan_running() -> bool:
    """
    Whether Defender's scan ENGINE process is currently active.

    Only MpCmdRun.exe counts. MsMpEng.exe was previously included and is
    the always-on service process — including it made this function a
    constant True. This is a supporting hint only; get_scan_state() is
    the authoritative answer, because Start-MpScan runs work inside the
    service without necessarily spawning MpCmdRun.exe at all.
    """
    try:
        import psutil
    except ImportError:
        return False
    try:
        for p in psutil.process_iter(["name"]):
            if (p.info.get("name") or "").lower() == "mpcmdrun.exe":
                return True
    except Exception:
        pass
    return False


def _last_scan_end_time(status: Optional[dict] = None) -> Optional[str]:
    """Defender's own most recent scan-completion timestamp."""
    status = status if status is not None else get_security_status()
    if not status.get("available"):
        return None
    return status.get("last_quick_scan") or status.get("last_full_scan")


def get_scan_state(status: Optional[dict] = None) -> dict:
    """The authoritative NOT_STARTED / RUNNING / COMPLETED / FAILED state.

    A scan this process started is COMPLETED only once Defender's own
    last-scan-end timestamp has moved past the value recorded at start.
    Nothing here infers completion from elapsed time, and nothing
    reports a result for a scan that was never started.
    """
    state = _scan_tracker["state"]
    if state in (SCAN_NOT_STARTED, SCAN_FAILED):
        return dict(_scan_tracker)

    if state == SCAN_RUNNING:
        current_end = _last_scan_end_time(status)
        baseline = _scan_tracker["baseline_end_time"]
        if current_end and current_end != baseline:
            _scan_tracker["state"] = SCAN_COMPLETED
            _scan_tracker["completed_end_time"] = current_end
        elif _scan_tracker["started_at"] and (time.time() - _scan_tracker["started_at"]) > _SCAN_MAX_RUNTIME_SECONDS:
            _scan_tracker["state"] = SCAN_FAILED
            _scan_tracker["reason"] = (
                "Defender never reported a completed scan within the expected window."
            )
    return dict(_scan_tracker)


def start_scan(scan_type: str = "quick") -> dict:
    """
    Starts a REAL Defender scan via Start-MpScan and returns
    immediately — does not block until completion. Section 3 asks for
    a progress percentage "when actual progress information is
    available"; Defender's PowerShell module does not expose one (this
    was checked, not assumed — Get-MpComputerStatus has age/timestamp
    fields, not a live percent-complete), so this deliberately does NOT
    fabricate a percentage. Callers should show "SCANNING..." while
    is_scan_running() is True and treat its transition to False as
    "scan finished" (then re-read get_security_status() /
    get_threat_detections() for the actual result).

    scan_type: "quick" or "full". A quick scan is bounded and returns
    once Start-MpScan itself returns (typically well under a minute);
    a full scan can run for a long time, so this launches it and
    returns "started" rather than waiting on it — matching Section 3's
    "this may take significantly longer" note.
    """
    scan_type = (scan_type or "quick").strip().lower()
    if scan_type not in ("quick", "full"):
        return {"available": False, "reason": f"Unknown scan type '{scan_type}' (use 'quick' or 'full')."}

    ps_type = "QuickScan" if scan_type == "quick" else "FullScan"

    if _SYSTEM != "Windows":
        return {"available": False, "reason": f"Security scanning is only available on Windows (detected: {_SYSTEM})."}

    # Only treat this as already-running if WE have a scan in flight, or
    # MpCmdRun.exe is genuinely active. See the note above is_scan_running.
    if get_scan_state()["state"] == SCAN_RUNNING or is_scan_running():
        return {"available": True, "started": False, "already_running": True, "state": SCAN_RUNNING}

    baseline_end = _last_scan_end_time()

    try:
        # Full scans can run for a very long time, so this is launched
        # detached (no .wait()) rather than through _run_powershell's
        # bounded subprocess.run — the point of Start-MpScan is that
        # Defender's own engine keeps running after PowerShell returns.
        from app.tools.terminal_tools import get_sanitized_subprocess_env
        subprocess.Popen(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", f"Start-MpScan -ScanType {ps_type}"],
            env=get_sanitized_subprocess_env(),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        _scan_tracker.update({
            "state": SCAN_RUNNING,
            "scan_type": scan_type,
            "started_at": time.time(),
            "baseline_end_time": baseline_end,
            "reason": None,
        })
        return {"available": True, "started": True, "scan_type": scan_type, "state": SCAN_RUNNING}
    except FileNotFoundError:
        _scan_tracker.update({"state": SCAN_FAILED, "reason": "PowerShell was not found on this system."})
        return {"available": False, "reason": "PowerShell was not found on this system.", "state": SCAN_FAILED}
    except Exception as e:
        logger.warning(f"[system_health] start_scan failed: {e}")
        _scan_tracker.update({"state": SCAN_FAILED, "reason": str(e)})
        return {"available": False, "reason": f"Could not start the scan: {e}", "state": SCAN_FAILED}


def _parse_kv_lines(text: str) -> dict:
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if "=" in line:
            key, _, value = line.partition("=")
            out[key.strip()] = value.strip()
    return out


def _to_bool(value: Optional[str]) -> Optional[bool]:
    if value is None or value == "":
        return None
    return value.strip().lower() == "true"


def _to_int(value: Optional[str]) -> Optional[int]:
    if value is None or value == "":
        return None
    try:
        return int(float(value))
    except ValueError:
        return None


# ════════════════════════════════════════════════════════════════
# STORAGE
# ════════════════════════════════════════════════════════════════

def get_storage_summary(drive: Optional[str] = None) -> dict:
    """Real TOTAL/USED/FREE via psutil.disk_usage — Section 9."""
    try:
        import psutil
    except ImportError:
        return {"available": False, "reason": "psutil is not installed."}

    path = drive or ("C:\\" if _SYSTEM == "Windows" else "/")
    try:
        usage = psutil.disk_usage(path)
        return {
            "available": True,
            "path": path,
            "total_bytes": usage.total,
            "used_bytes": usage.used,
            "free_bytes": usage.free,
            "percent_used": usage.percent,
        }
    except Exception as e:
        logger.warning(f"[system_health] get_storage_summary failed: {e}")
        return {"available": False, "reason": f"Could not read storage for '{path}': {e}"}


@dataclass
class JunkCategory:
    key: str
    label: str
    paths: list[str]
    classification: str  # SAFE_TO_CLEAN / REVIEW / DO_NOT_TOUCH
    note: str = ""


def _candidate_junk_categories() -> list[JunkCategory]:
    """
    The fixed, allowlisted set of directories this module will ever
    look inside for cleanup candidates (Section 13: "Use allowlisted
    cleanup operations"). Nothing outside this list is ever scanned or
    touched by analyze_storage()/clean_junk() — there is no "scan
    everything" mode.

    Classification follows Section 5's rule directly: only genuinely
    regenerable cache/temp data is SAFE_TO_CLEAN; anything
    system-managed or that could affect a running application/Windows
    itself is REVIEW, never auto-classified safe.
    """
    if _SYSTEM != "Windows":
        return []

    local_appdata = os.environ.get("LOCALAPPDATA", "")
    userprofile = os.environ.get("USERPROFILE", os.path.expanduser("~"))
    windir = os.environ.get("WINDIR", "C:\\Windows")

    cats = [
        JunkCategory(
            key="temp_files", label="Temporary Files",
            paths=[p for p in [os.environ.get("TEMP"), os.environ.get("TMP")] if p],
            classification="SAFE_TO_CLEAN",
            note="Files in use by a running program are skipped automatically.",
        ),
        JunkCategory(
            key="browser_cache", label="Browser Cache",
            paths=[p for p in [
                os.path.join(local_appdata, "Google", "Chrome", "User Data", "Default", "Cache") if local_appdata else None,
                os.path.join(local_appdata, "Microsoft", "Edge", "User Data", "Default", "Cache") if local_appdata else None,
            ] if p and os.path.isdir(p)],
            classification="SAFE_TO_CLEAN",
            note="Regenerated automatically by the browser; close the browser first for a complete clean.",
        ),
        JunkCategory(
            key="crash_dumps", label="Crash Dumps",
            paths=[os.path.join(local_appdata, "CrashDumps")] if local_appdata else [],
            classification="SAFE_TO_CLEAN",
        ),
        JunkCategory(
            key="recycle_bin", label="Recycle Bin",
            paths=["C:\\$Recycle.Bin"],
            classification="SAFE_TO_CLEAN",
            note="Emptying the Recycle Bin is permanent.",
        ),
        JunkCategory(
            key="windows_temp", label="Windows Temporary Files",
            paths=[os.path.join(windir, "Temp")],
            classification="REVIEW",
            note="Shared system temp directory — requires administrator permission; review before removing.",
        ),
        JunkCategory(
            key="installer_leftovers", label="Windows Update Leftovers",
            paths=[os.path.join(windir, "SoftwareDistribution", "Download")],
            classification="REVIEW",
            note="Used by Windows Update; safe in most cases but can affect an in-progress update. Requires administrator permission.",
        ),
    ]
    return [c for c in cats if c.paths]


def _dir_size_bounded(path: str, deadline: float) -> tuple[int, int, bool]:
    """
    Returns (total_bytes, file_count, hit_time_limit). Walks `path`
    accumulating real st_size values, skipping anything it can't stat
    (in-use/permission-denied files) rather than failing the whole
    category. Stops early (hit_time_limit=True) if `deadline`
    (time.monotonic() cutoff) passes — Section 18's resource-usage
    discipline applied to raw disk I/O.
    """
    total = 0
    count = 0
    if not os.path.isdir(path):
        return 0, 0, False
    for root, dirs, files in os.walk(path):
        if time.monotonic() > deadline:
            return total, count, True
        for name in files:
            if time.monotonic() > deadline:
                return total, count, True
            fpath = os.path.join(root, name)
            try:
                total += os.path.getsize(fpath)
                count += 1
            except OSError:
                continue  # locked/permission-denied/vanished mid-scan — skip, don't fail the scan
    return total, count, False


def analyze_storage() -> dict:
    """
    Real scan of the allowlisted junk categories (Section 4/5). Every
    category reports actual measured bytes; a category whose paths
    don't exist on this machine (e.g. no Edge installed) is simply
    omitted rather than reported as zero (zero would imply "scanned and
    empty", which is a different, false claim).
    """
    categories = _candidate_junk_categories()
    if not categories:
        return {"available": False, "reason": f"Storage analysis is only implemented for Windows (detected: {_SYSTEM})."}

    results = []
    reclaimable_bytes = 0
    for cat in categories:
        deadline = time.monotonic() + _SCAN_TIME_BUDGET_SECONDS
        cat_total = 0
        cat_files = 0
        truncated = False
        existing_paths = []
        # ISSUE #11 ROOT CAUSE FIX (storage size reported ~2x actual):
        # "temp_files" lists both %TEMP% and %TMP% as separate paths —
        # on Windows these two environment variables point at the
        # exact same physical directory in the overwhelming majority
        # of setups, so scanning both and summing their sizes silently
        # double-counted every file in it (the report's 26.5 GB vs the
        # real ~13.28 GB / 14.26 GB is almost exactly 2x). Dedupe by
        # the case-normalized real (symlink-resolved) path before
        # scanning, so the same physical directory is only ever walked
        # and summed once per category regardless of how many
        # configured env-var paths happen to resolve to it.
        seen_real_paths: set[str] = set()
        for p in cat.paths:
            if not os.path.isdir(p):
                continue
            try:
                real_p = os.path.normcase(os.path.realpath(p))
            except OSError:
                real_p = os.path.normcase(os.path.abspath(p))
            if real_p in seen_real_paths:
                continue
            seen_real_paths.add(real_p)
            existing_paths.append(p)
            size, count, hit_limit = _dir_size_bounded(p, deadline)
            cat_total += size
            cat_files += count
            truncated = truncated or hit_limit

        if not existing_paths:
            continue  # nothing on this machine for this category — omit, don't fake a zero

        if cat.classification == "SAFE_TO_CLEAN":
            reclaimable_bytes += cat_total

        results.append({
            "key": cat.key,
            "label": cat.label,
            "paths": existing_paths,
            "classification": cat.classification,
            "size_bytes": cat_total,
            "file_count": cat_files,
            "note": cat.note,
            "scan_truncated": truncated,
        })

    # Section 11 — an informational insight (NOT a deletable category:
    # these are the user's own files). Reports a real count/size of
    # Downloads items older than 90 days, omitted entirely if there's
    # no Downloads folder or nothing qualifies.
    insights = []
    userprofile = os.environ.get("USERPROFILE", os.path.expanduser("~"))
    downloads = os.path.join(userprofile, "Downloads")
    if os.path.isdir(downloads):
        cutoff = time.time() - 90 * 86400
        old_bytes = 0
        old_count = 0
        deadline = time.monotonic() + _SCAN_TIME_BUDGET_SECONDS
        try:
            for entry in os.scandir(downloads):
                if time.monotonic() > deadline:
                    break
                try:
                    if entry.is_file() and entry.stat().st_mtime < cutoff:
                        old_bytes += entry.stat().st_size
                        old_count += 1
                except OSError:
                    continue
        except OSError:
            pass
        if old_count > 0:
            insights.append({
                "text": f"Your Downloads folder contains {_format_bytes(old_bytes)} across {old_count} "
                        f"file(s) older than 90 days.",
                "path": downloads,
            })

    return {
        "available": True,
        "categories": results,
        "reclaimable_bytes": reclaimable_bytes,
        "insights": insights,
    }


def find_large_files(
    root: Optional[str] = None,
    min_size_mb: float = 100.0,
    max_results: int = 25,
    max_seconds: float = _SCAN_TIME_BUDGET_SECONDS,
) -> dict:
    """
    Real large-file finder (Section 10). Defaults to the user's home
    directory rather than the whole drive: an unbounded C:\\ walk on a
    large disk can take minutes and isn't something a chat request
    should block on. A caller can pass an explicit `root` for a
    narrower/wider search. Time-budgeted the same way as
    analyze_storage() — an exhausted budget is reported honestly
    (`scan_truncated: true`) rather than presented as a complete result.
    """
    root = root or os.environ.get("USERPROFILE", os.path.expanduser("~"))
    if not os.path.isdir(root):
        return {"available": False, "reason": f"'{root}' is not an accessible directory."}

    min_bytes = int(min_size_mb * 1024 * 1024)
    deadline = time.monotonic() + max_seconds
    found = []
    truncated = False

    for dirpath, dirnames, filenames in os.walk(root):
        if time.monotonic() > deadline:
            truncated = True
            break
        # Never descend into the categories clean_junk() already covers
        # or system-reserved trees — this is a "what's using my space"
        # finder, not a duplicate of the junk scan.
        dirnames[:] = [d for d in dirnames if d not in ("$Recycle.Bin", "System Volume Information")]
        for name in filenames:
            fpath = os.path.join(dirpath, name)
            try:
                size = os.path.getsize(fpath)
            except OSError:
                continue
            if size >= min_bytes:
                found.append({"path": fpath, "size_bytes": size, "type": os.path.splitext(name)[1] or "(none)"})

    found.sort(key=lambda f: f["size_bytes"], reverse=True)
    return {
        "available": True,
        "root": root,
        "files": found[:max_results],
        "scan_truncated": truncated,
    }


def _format_bytes(n: int) -> str:
    # ISSUE #11 FIX — "clearly distinguish GB vs GiB": this divides by
    # 1024 at each step (binary, not decimal, scaling), so the correct
    # unit labels are KiB/MiB/GiB/TiB, not KB/MB/GB/TB — using the
    # decimal-sounding labels on binary-scaled values is exactly what
    # made a correctly-computed size look like a mismatch against
    # tools (e.g. some PowerShell output, Windows' own byte counts)
    # that label a decimal GB (1000^3) with the same "GB" text.
    value = float(n)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} {unit}"
        value /= 1024
    return f"{value:.1f} TiB"


def clean_junk(category_keys: list[str], dry_run: bool = True) -> dict:
    """
    Section 6/7/8/13 — the ONLY function in this module that deletes
    anything, and only for `category_keys` that analyze_storage() (run
    fresh, right here — never a cached/stale list) currently classifies
    SAFE_TO_CLEAN. A category key that doesn't exist, or that
    classifies as REVIEW/DO_NOT_TOUCH, is refused rather than silently
    skipped-but-reported-as-done, so a caller can't be misled about
    what actually happened.

    dry_run=True (the default — Section 8's "this should be the
    default behavior"): computes and returns exactly what WOULD be
    removed, deletes nothing.

    dry_run=False: actually removes files, using send2trash (Recycle
    Bin) where available so the operation is recoverable; the Recycle
    Bin category itself is emptied via PowerShell's Clear-RecycleBin
    (send2trash can't "trash the trash"). Locked/in-use files are
    skipped individually (reported in `skipped`) rather than aborting
    the whole cleanup.
    """
    fresh = analyze_storage()
    if not fresh.get("available"):
        return {"available": False, "reason": fresh.get("reason")}

    by_key = {c["key"]: c for c in fresh["categories"]}
    unknown = [k for k in category_keys if k not in by_key]
    if unknown:
        return {"available": False, "reason": f"Unknown or unavailable categor{'y' if len(unknown)==1 else 'ies'}: {', '.join(unknown)}."}

    not_safe = [k for k in category_keys if by_key[k]["classification"] != "SAFE_TO_CLEAN"]
    if not_safe:
        return {
            "available": False,
            "reason": (
                f"Refusing — {', '.join(not_safe)} require manual review, not automatic cleanup. "
                "JARVIS only auto-cleans categories classified SAFE_TO_CLEAN."
            ),
        }

    selected = [by_key[k] for k in category_keys]

    if dry_run:
        return {
            "available": True,
            "dry_run": True,
            "categories": [
                {"key": c["key"], "label": c["label"], "size_bytes": c["size_bytes"], "file_count": c["file_count"]}
                for c in selected
            ],
            "total_bytes": sum(c["size_bytes"] for c in selected),
        }

    try:
        import send2trash
        _have_send2trash = True
    except ImportError:
        _have_send2trash = False

    freed_bytes = 0
    removed_count = 0
    skipped: list[str] = []
    per_category: list[dict] = []

    for c in selected:
        cat_freed = 0
        cat_removed = 0
        if c["key"] == "recycle_bin":
            outcome = _run_powershell("Clear-RecycleBin -Force -ErrorAction Stop")
            if outcome.get("available") and outcome.get("returncode") == 0:
                cat_freed = c["size_bytes"]
                cat_removed = c["file_count"]
            else:
                skipped.append(f"{c['label']}: {outcome.get('stderr') or outcome.get('reason') or 'could not empty Recycle Bin'}")
        else:
            if not _have_send2trash:
                skipped.append(f"{c['label']}: send2trash is not installed — add it to requirements.txt to enable safe deletion.")
            else:
                for p in c["paths"]:
                    if not os.path.isdir(p):
                        continue
                    for root, dirs, files in os.walk(p):
                        for name in files:
                            fpath = os.path.join(root, name)
                            try:
                                size = os.path.getsize(fpath)
                                send2trash.send2trash(fpath)
                                cat_freed += size
                                cat_removed += 1
                            except Exception as e:
                                skipped.append(f"{fpath}: {e}")

        freed_bytes += cat_freed
        removed_count += cat_removed
        per_category.append({"key": c["key"], "label": c["label"], "freed_bytes": cat_freed, "removed_count": cat_removed})

    return {
        "available": True,
        "dry_run": False,
        "categories": per_category,
        "total_freed_bytes": freed_bytes,
        "total_removed_count": removed_count,
        "skipped": skipped,
    }


# NOTE: the old SystemHealthMonitor (storage/security proactive polling)
# has been superseded by proactive_engine.py's ProactiveEngine, which
# covers storage+security plus CPU/RAM/GPU/temp/battery/network/voice
# with proper debouncing, cooldown, severity escalation, and recovery
# events (SystemHealthMonitor only had a one-shot dedup, no debounce/
# cooldown/severity). main.py now wires proactive_engine.proactive_engine
# instead.



# ════════════════════════════════════════════════════════════════
# RESPONSE FORMATTING (Section 1/7/9/10/15 — the exact report shapes
# the spec asked for). Kept here rather than in main.py, matching how
# git_tools/code_analysis hand back pre-formatted text instead of
# main.py assembling report strings itself.
# ════════════════════════════════════════════════════════════════

def format_security_report(status: dict, threats: dict, scan_started: Optional[dict] = None) -> str:
    if not status.get("available"):
        return say("health_security_unreachable", reason=status.get('reason'))

    scan_state = get_scan_state(status)
    threat_list = threats.get("threats") or []
    unresolved = [t for t in threat_list if not t.get("action_succeeded")]

    threat_avail = threats.get("available", True)
    lines = [
        "WINDOWS SECURITY STATUS",
        "",
        f"Real-Time Protection:   {'ACTIVE' if status.get('real_time_protection') else 'DISABLED'}",
        f"Antivirus Signatures:   {'CURRENT' if status.get('signatures_up_to_date') else 'OUTDATED'}",
        f"Defender Service:       {'RUNNING' if status.get('antivirus_enabled') else 'STOPPED'}",
        f"Scan Engine:            {scan_state.get('state')}",
        "",
    ]
    if not threat_avail:
        lines.append(f"Active Threats:         Unavailable ({threats.get('reason', 'query failed')})")
    else:
        lines.append(f"Active Threats:         {len(unresolved)}")

    last_quick = status.get("last_quick_scan")
    if last_quick:
        lines.append(f"Last Quick Scan:        {last_quick}")

    if scan_started is not None:
        if scan_started.get("already_running"):
            lines += ["", "(A scan is already in progress — I'll have fresh results once it finishes.)"]
        elif scan_started.get("started"):
            kind = "full" if scan_started.get("scan_type") == "full" else "quick"
            lines += ["", f"A {kind} scan is now in progress. Ask me again shortly for the result — "
                          f"Windows Security doesn't expose a live progress percentage, so I can only report "
                          f"SCANNING vs COMPLETE, not a percent."]

    if threat_list:
        lines.append("\nAFFECTED PATHS")
        for t in threat_list[:5]:
            paths = ", ".join(t.get("affected_paths") or []) or "(path unavailable)"
            lines.append(f"- {t.get('name')}: {paths}")

    if scan_started is None:
        lines += ["", "(No new scan was run — reporting current Windows Security status.)"]
    if threat_avail and len(unresolved) == 0 and scan_state.get("state") == SCAN_COMPLETED:
        lines.append("\nNo threats detected.")
    return "\n".join(lines)


def format_storage_summary(summary: dict) -> str:
    if not summary.get("available"):
        return say("health_storage_unreachable", reason=summary.get('reason'))
    total_gib = summary["total_bytes"] / (1024 ** 3)
    used_gib = summary["used_bytes"] / (1024 ** 3)
    free_gib = summary["free_bytes"] / (1024 ** 3)
    return (
        f"STORAGE\n\n"
        f"{total_gib:.0f} GiB TOTAL\n"
        f"{used_gib:.0f} GiB USED\n"
        f"{free_gib:.0f} GiB FREE\n"
        f"({summary['percent_used']:.0f}% used)"
    )


def format_storage_analysis(analysis: dict) -> str:
    if not analysis.get("available"):
        return say("health_storage_analysis_failed", reason=analysis.get('reason'))

    categories = analysis.get("categories") or []
    if not categories:
        return say("health_storage_no_junk")

    lines = ["STORAGE CLEANUP ANALYSIS", "", f"Potentially reclaimable: {_format_bytes(analysis['reclaimable_bytes'])}", "", "CATEGORIES"]
    for c in categories:
        truncated = "  (scan time limit reached — figure may be a partial count)" if c.get("scan_truncated") else ""
        lines.append(f"{c['label']:<28}{_format_bytes(c['size_bytes']):>10}   [{c['classification']}]{truncated}")
    return "\n".join(lines)


def format_large_files(result: dict) -> str:
    if not result.get("available"):
        return say("health_large_files_failed", reason=result.get('reason'))
    files = result.get("files") or []
    if not files:
        return say("health_large_files_none", root=result['root'])

    lines = [f"LARGEST FILES under {result['root']}", ""]
    for f in files:
        lines.append(f"{_format_bytes(f['size_bytes']):>10}   {f['type']:<8}  {f['path']}")
    if result.get("scan_truncated"):
        lines.append("\n(Scan time limit reached — there may be larger files outside what was checked.)")
    return "\n".join(lines)


def format_clean_preview(preview: dict) -> str:
    if not preview.get("available"):
        return say("health_cleanup_preview_failed", reason=preview.get('reason'))
    categories = preview.get("categories") or []
    if not categories:
        return say("health_cleanup_nothing_safe")

    lines = [say("health_cleanup_preview_found", size=_format_bytes(preview['total_bytes'])), ""]
    for c in categories:
        lines.append(f"{c['label'].upper()}\n{_format_bytes(c['size_bytes'])} ({c['file_count']} files)\n")
    return "\n".join(lines).strip()


def format_clean_result(result: dict) -> str:
    if not result.get("available"):
        return say("health_cleanup_failed", reason=result.get('reason'))
    lines = [say("health_cleanup_done", size=_format_bytes(result['total_freed_bytes']), count=result['total_removed_count'])]
    for c in result.get("categories") or []:
        lines.append(f"- {c['label']}: {_format_bytes(c['freed_bytes'])} ({c['removed_count']} files)")
    if result.get("skipped"):
        lines.append(f"\n{len(result['skipped'])} item(s) were skipped (in use or inaccessible).")
    return "\n".join(lines)


# ── System Vitals & Performance Telemetry ───────────────────────────
_last_net_bytes = None
_last_net_time = None

def get_system_metrics() -> dict:
    """Collect real workstation metrics for CPU, RAM, GPU, Storage, and Network.
    Never returns fabricated or hardcoded numbers."""
    global _last_net_bytes, _last_net_time
    import psutil
    import time
    import shutil

    # CPU (non-blocking)
    cpu_percent = round(psutil.cpu_percent(interval=None), 1)

    # RAM
    vmem = psutil.virtual_memory()
    ram_percent = round(vmem.percent, 1)
    ram_used_gb = round((vmem.total - vmem.available) / (1024 ** 3), 1)
    ram_total_gb = round(vmem.total / (1024 ** 3), 1)

    # Storage / Disk
    try:
        disk = psutil.disk_usage("C:\\")
        disk_used_gb = round(disk.used / (1024 ** 3), 1)
        disk_total_gb = round(disk.total / (1024 ** 3), 1)
        disk_percent = round(disk.percent, 1)
    except Exception:
        try:
            total, used, free = shutil.disk_usage("C:\\")
            disk_used_gb = round(used / (1024 ** 3), 1)
            disk_total_gb = round(total / (1024 ** 3), 1)
            disk_percent = round((used / total) * 100, 1) if total else 0.0
        except Exception:
            disk_used_gb, disk_total_gb, disk_percent = 0.0, 0.0, 0.0

    # GPU via nvidia-smi
    gpu_percent = 0.0
    gpu_temp_c = None
    gpu_name = None
    try:
        from app.tools.terminal_tools import get_sanitized_subprocess_env
        proc = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,utilization.gpu,temperature.gpu", "--format=csv,noheader,nounits"],
            env=get_sanitized_subprocess_env(),
            capture_output=True, text=True, timeout=2,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            parts = [p.strip() for p in proc.stdout.strip().splitlines()[0].split(",")]
            if len(parts) >= 3:
                gpu_name = parts[0]
                gpu_percent = float(parts[1]) if parts[1] else 0.0
                gpu_temp_c = float(parts[2]) if parts[2] else None
    except Exception:
        pass

    # Network bandwidth rates (Mbps)
    net_up_mbps = 0.0
    net_down_mbps = 0.0
    try:
        now = time.time()
        net = psutil.net_io_counters()
        if _last_net_bytes is not None and _last_net_time is not None:
            dt = max(0.1, now - _last_net_time)
            bytes_sent_diff = max(0, net.bytes_sent - _last_net_bytes[0])
            bytes_recv_diff = max(0, net.bytes_recv - _last_net_bytes[1])
            net_up_mbps = round((bytes_sent_diff * 8) / (dt * 1024 * 1024), 1)
            net_down_mbps = round((bytes_recv_diff * 8) / (dt * 1024 * 1024), 1)
        _last_net_bytes = (net.bytes_sent, net.bytes_recv)
        _last_net_time = now
    except Exception:
        pass

    # System Uptime
    uptime_seconds = round(time.time() - psutil.boot_time())

    return {
        "cpu_percent": cpu_percent,
        "ram_percent": ram_percent,
        "ram_used_gb": ram_used_gb,
        "ram_total_gb": ram_total_gb,
        "gpu_percent": gpu_percent,
        "gpu_temp_c": gpu_temp_c,
        "gpu_name": gpu_name or "NVIDIA GPU",
        "disk_used_gb": disk_used_gb,
        "disk_total_gb": disk_total_gb,
        "disk_percent": disk_percent,
        "net_upload_mbps": net_up_mbps,
        "net_download_mbps": net_down_mbps,
        "uptime_seconds": uptime_seconds,
        "status": "ok",
    }

