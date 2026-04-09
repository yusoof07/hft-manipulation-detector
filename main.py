"""
main.py — HFT Manipulation Detector Launcher (Flask + SSE edition)
"""
import os
import sys

def main():
    print("=" * 62)
    print("  🚨 HFT Market Manipulation Detection System v2.0")
    print("=" * 62)
    print("  Exchanges   : NYSE · NASDAQ · CBOE · CME")
    print("  Schemes     : Spoofing · Layering · Wash Trading")
    print("  Audit trail : data/audit_trail.jsonl (SHA-256 chained)")
    print()
    print("  ► Dashboard → http://localhost:8501")
    print("  ► Live feed → http://localhost:8501/stream  (SSE)")
    print("  ► Audit DL  → http://localhost:8501/api/audit/export")
    print("=" * 62)
    print()

    # Change to the project directory so relative paths resolve
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    os.makedirs("data", exist_ok=True)

    # Import and launch the Flask app (which starts its own threads)
    from app import app, start_background_threads
    start_background_threads()

    app.run(
        host="0.0.0.0",
        port=8501,
        debug=False,
        threaded=True,
        use_reloader=False,
    )

if __name__ == "__main__":
    main()
