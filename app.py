"""
app.py — Flask Server with Server-Sent Events (SSE) for Real-Time HFT Dashboard
Uses only Flask (already installed). SSE provides true real-time push to browsers.

Endpoints:
  GET  /                  → Dashboard HTML
  GET  /stream            → SSE stream (real-time alerts + stats)
  GET  /api/alerts        → Last N alerts (JSON)
  GET  /api/stats         → Live stats
  GET  /api/audit         → Paginated audit trail
  GET  /api/audit/verify  → Hash-chain integrity check
  GET  /api/audit/export  → Download full audit_trail.jsonl
"""
import os
import json
import queue
import threading
import time
from pathlib import Path
from flask import Flask, Response, jsonify, request, send_file

import audit_logger
from tick_engine import tick_stream
from detector import process_tick

app = Flask(__name__, static_folder=None)

# ── SSE Subscriber Hub ────────────────────────────────────────────────────────
_subscribers: list[queue.Queue] = []
_sub_lock = threading.Lock()

def _subscribe() -> queue.Queue:
    q: queue.Queue = queue.Queue(maxsize=50)
    with _sub_lock:
        _subscribers.append(q)
    return q

def _unsubscribe(q: queue.Queue):
    with _sub_lock:
        if q in _subscribers:
            _subscribers.remove(q)

def _broadcast(event_type: str, data: dict):
    """Push an SSE event to all connected clients."""
    msg = f"event: {event_type}\ndata: {json.dumps(data)}\n\n"
    dead = []
    with _sub_lock:
        targets = list(_subscribers)
    for q in targets:
        try:
            q.put_nowait(msg)
        except queue.Full:
            dead.append(q)
    for q in dead:
        _unsubscribe(q)


# ── Monkey-patch audit_logger to broadcast alerts via SSE ────────────────────
_orig_log = audit_logger.log_event

def _patched_log_event(*args, **kwargs):
    entry = _orig_log(*args, **kwargs)
    alert = {
        "event_id":  entry["event_id"],
        "timestamp": entry["timestamp"],
        "type":      entry["scheme_type"],
        "severity":  entry["severity"],
        "symbol":    entry.get("symbol", ""),
        "exchanges": entry["exchanges_involved"],
        "assets":    entry["assets_involved"],
        "traders":   entry["trader_ids"],
        "evidence":  entry["evidence_order_ids"][:5],
        "details":   entry["details"],
        "hash":      entry["hash"][:16] + "…",
        "flags":     entry["regulatory_flags"],
    }
    _broadcast("alert", alert)
    return entry

audit_logger.log_event = _patched_log_event


# ── Detection Thread ──────────────────────────────────────────────────────────
_detection_running = False

def _run_detection():
    stream = tick_stream(ticks_per_second=300)
    for tick in stream:
        if not _detection_running:
            break
        process_tick(tick)

def _stats_broadcaster():
    """Periodically broadcast stats to all SSE clients."""
    while _detection_running:
        time.sleep(2)
        _broadcast("stats", audit_logger.get_stats())


# ── Routes ────────────────────────────────────────────────────────────────────

@app.route("/")
def dashboard():
    html_path = Path(__file__).parent / "index.html"
    return Response(html_path.read_text(encoding="utf-8"), mimetype="text/html")


@app.route("/stream")
def sse_stream():
    """Server-Sent Events endpoint — browsers connect here for real-time push."""
    q = _subscribe()

    # Send current state immediately on connect
    init_payload = {
        "stats":  audit_logger.get_stats(),
        "alerts": audit_logger.get_recent_alerts(20),
    }

    def generate():
        # Initial burst of data
        yield f"event: init\ndata: {json.dumps(init_payload)}\n\n"
        try:
            while True:
                try:
                    msg = q.get(timeout=30)
                    yield msg
                except queue.Empty:
                    # Heartbeat to keep connection alive
                    yield ": heartbeat\n\n"
        except GeneratorExit:
            pass
        finally:
            _unsubscribe(q)

    return Response(
        generate(),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        }
    )


@app.route("/api/alerts")
def api_alerts():
    n = min(int(request.args.get("n", 100)), 500)
    return jsonify(audit_logger.get_recent_alerts(n))


@app.route("/api/stats")
def api_stats():
    return jsonify(audit_logger.get_stats())


@app.route("/api/audit")
def api_audit():
    page      = max(0, int(request.args.get("page", 0)))
    page_size = min(200, int(request.args.get("page_size", 50)))
    entries   = audit_logger.get_audit_page(page, page_size)
    return jsonify({"page": page, "page_size": page_size, "entries": entries})


@app.route("/api/audit/verify")
def api_audit_verify():
    return jsonify(audit_logger.verify_chain())


@app.route("/api/audit/export")
def api_audit_export():
    fpath = audit_logger.AUDIT_FILE
    if not os.path.exists(fpath):
        return jsonify({"error": "No audit trail yet."}), 404
    return send_file(
        os.path.abspath(fpath),
        mimetype="application/x-ndjson",
        as_attachment=True,
        download_name="hft_audit_trail.jsonl"
    )


# ── App Bootstrap ─────────────────────────────────────────────────────────────
def start_background_threads():
    global _detection_running
    audit_logger.init()
    _detection_running = True

    dt = threading.Thread(target=_run_detection, daemon=True, name="DetectionEngine")
    dt.start()

    st = threading.Thread(target=_stats_broadcaster, daemon=True, name="StatsBroadcaster")
    st.start()

    print("✅ Detection engine running  (300 ticks/sec)")
    print("✅ Stats broadcaster running (2s interval)")


if __name__ == "__main__":
    print("=" * 62)
    print("  🚨 HFT Market Manipulation Detection System v2.0")
    print("=" * 62)
    print("  Exchanges   : NYSE · NASDAQ · CBOE · CME")
    print("  Schemes     : Spoofing · Layering · Wash Trading")
    print("  Audit trail : data/audit_trail.jsonl (SHA-256 chained)")
    print()
    print("  ► Dashboard → http://localhost:8501")
    print("  ► API Docs  → http://localhost:8501/api/stats")
    print("  ► Audit DL  → http://localhost:8501/api/audit/export")
    print("=" * 62)

    start_background_threads()

    app.run(
        host="0.0.0.0",
        port=8501,
        debug=False,
        threaded=True,
        use_reloader=False,
    )