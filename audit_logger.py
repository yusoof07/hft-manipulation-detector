"""
audit_logger.py — Cryptographic Audit Trail for HFT Manipulation Events
Each entry is SHA-256 hashed and chained to the previous entry,
creating a tamper-evident audit log suitable for regulatory bodies.
"""
import json
import hashlib
import uuid
import threading
import os
from datetime import datetime, timezone
from collections import deque

AUDIT_FILE = os.path.join("data", "audit_trail.jsonl")
ALERTS_FILE = os.path.join("data", "logs.json")

_lock = threading.Lock()
_prev_hash = "0" * 64          # Genesis hash
_recent_alerts: deque = deque(maxlen=200)
_stats = {
    "total": 0,
    "Spoofing": 0,
    "Layering": 0,
    "Wash Trading": 0,
    "ticks_processed": 0,
    "start_time": datetime.now(timezone.utc).isoformat(),
}


def _compute_hash(entry: dict, prev_hash: str) -> str:
    payload = json.dumps(entry, sort_keys=True) + prev_hash
    return hashlib.sha256(payload.encode()).hexdigest()


def init():
    """Ensure data directory and files exist."""
    os.makedirs("data", exist_ok=True)
    if not os.path.exists(AUDIT_FILE):
        open(AUDIT_FILE, "w").close()
    if not os.path.exists(ALERTS_FILE):
        with open(ALERTS_FILE, "w") as f:
            json.dump([], f)


def increment_ticks():
    with _lock:
        _stats["ticks_processed"] += 1


def log_event(
    scheme_type: str,        # "Spoofing" | "Layering" | "Wash Trading"
    severity: str,           # "LOW" | "MEDIUM" | "HIGH" | "CRITICAL"
    exchanges: list[str],
    assets: list[str],
    trader_ids: list[str],
    evidence: list[str],     # order IDs
    details: dict,
    symbol: str = "",
) -> dict:
    """
    Write one tamper-evident audit entry and push to live alert feed.
    Returns the audit entry dict.
    """
    global _prev_hash

    event_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()

    entry_body = {
        "event_id":            event_id,
        "timestamp":           now,
        "scheme_type":         scheme_type,
        "severity":            severity,
        "exchanges_involved":  exchanges,
        "assets_involved":     assets,
        "symbol":              symbol,
        "trader_ids":          trader_ids,
        "evidence_order_ids":  evidence,
        "regulatory_flags":    _regulatory_flags(scheme_type, severity),
        "details":             details,
    }

    with _lock:
        chain_hash = _compute_hash(entry_body, _prev_hash)
        entry_body["prev_hash"] = _prev_hash
        entry_body["hash"]      = chain_hash
        _prev_hash = chain_hash

        # Write to audit trail
        with open(AUDIT_FILE, "a") as f:
            f.write(json.dumps(entry_body) + "\n")

        # Update stats
        _stats["total"] += 1
        _stats[scheme_type] = _stats.get(scheme_type, 0) + 1

        # Build compact alert for live feed
        alert = {
            "event_id":   event_id,
            "timestamp":  now,
            "type":       scheme_type,
            "severity":   severity,
            "symbol":     symbol,
            "exchanges":  exchanges,
            "assets":     assets,
            "traders":    trader_ids,
            "evidence":   evidence[:5],   # just first 5 IDs for display
            "details":    details,
            "hash":       chain_hash[:16] + "…",
        }
        _recent_alerts.appendleft(alert)

        # Keep logs.json synced (legacy compat)
        _flush_alerts_json()

    return entry_body


def _regulatory_flags(scheme_type: str, severity: str) -> list[str]:
    flags = []
    if scheme_type == "Spoofing":
        flags += ["SEC Rule 10b-5", "CFTC Regulation 180.1", "MAR Article 12"]
    elif scheme_type == "Layering":
        flags += ["FINRA Rule 6438", "SEC Rule 10b-5(a)", "MAR Article 12(2)(b)"]
    elif scheme_type == "Wash Trading":
        flags += ["CEA Section 4c(a)", "CFTC Rule 1.38", "MAR Article 13"]
    if severity in ("HIGH", "CRITICAL"):
        flags.append("PRIORITY REVIEW REQUIRED")
    return flags


def _flush_alerts_json():
    """Write last 100 alerts to logs.json for dashboard polling (no lock needed, called within lock)."""
    try:
        with open(ALERTS_FILE, "w") as f:
            json.dump(list(_recent_alerts)[:100], f)
    except Exception:
        pass


def get_recent_alerts(n: int = 100) -> list:
    with _lock:
        return list(_recent_alerts)[:n]


def get_stats() -> dict:
    with _lock:
        return dict(_stats)


def get_audit_page(page: int = 0, page_size: int = 50) -> list:
    """Read paginated entries from the audit trail file."""
    entries = []
    try:
        with open(AUDIT_FILE, "r") as f:
            lines = f.readlines()
        start = page * page_size
        end   = start + page_size
        for line in lines[start:end]:
            line = line.strip()
            if line:
                entries.append(json.loads(line))
    except Exception:
        pass
    return entries


def verify_chain() -> dict:
    """Verify the integrity of the entire hash chain. Returns a report."""
    entries = []
    try:
        with open(AUDIT_FILE, "r") as f:
            for line in f:
                line = line.strip()
                if line:
                    entries.append(json.loads(line))
    except Exception as e:
        return {"valid": False, "error": str(e), "checked": 0}

    prev = "0" * 64
    for i, entry in enumerate(entries):
        stored_hash = entry.get("hash", "")
        stored_prev = entry.get("prev_hash", "")
        if stored_prev != prev:
            return {"valid": False, "broken_at": i, "event_id": entry.get("event_id"), "checked": i}
        body = {k: v for k, v in entry.items() if k not in ("hash", "prev_hash")}
        computed = _compute_hash(body, prev)
        if computed != stored_hash:
            return {"valid": False, "broken_at": i, "event_id": entry.get("event_id"), "checked": i}
        prev = stored_hash

    return {"valid": True, "checked": len(entries)}
