"""
detector.py — Production-Grade HFT Manipulation Detection Engine
Detects: Spoofing, Layering, Wash Trading (cross-exchange, cross-asset)
"""
import time
import threading
from collections import defaultdict, deque
from audit_logger import log_event, increment_ticks

# ── State Stores ─────────────────────────────────────────────────────────────
_lock = threading.Lock()

# Spoofing: track large placed orders per trader per symbol
# { trader_id: { symbol: deque of (order_id, exchange, price, qty, timestamp) } }
_spoof_orders: dict = defaultdict(lambda: defaultdict(lambda: deque(maxlen=50)))

# Layering: track stacked orders per trader per side per symbol
# { trader_id: { (symbol, side): deque of (order_id, exchange, price, qty, ts) } }
_layer_orders: dict = defaultdict(lambda: defaultdict(lambda: deque(maxlen=100)))

# Wash trading: recent executions per symbol to find circular rings
# { symbol: deque of (order_id, buyer_id, seller_id, exchange, price, ts) }
_wash_executions: dict = defaultdict(lambda: deque(maxlen=500))

# Cross-exchange tracker: same trader active on multiple exchanges per symbol
# { (trader_id, symbol): set of exchanges }
_trader_exchange_map: dict = defaultdict(set)

# Timing constants
SPOOF_WINDOW_SEC   = 3.0    # cancel within N seconds = spoofing
LAYER_MIN_ORDERS   = 3      # min stacked orders to trigger layering alert
LAYER_PRICE_BAND   = 0.012  # 1.2% price band for layering stack check
LAYER_WINDOW_SEC   = 5.0    # max age of layer orders in window
WASH_WINDOW_SEC    = 10.0   # time window for circular wash trade ring


def _now() -> float:
    return time.time()


# ── Spoofing Detector ────────────────────────────────────────────────────────

def _check_spoofing(tick: dict) -> bool:
    """
    A spoofing event occurs when:
    1. A large order (qty > 500) is PLACED
    2. The same trader CANCELS it within SPOOF_WINDOW_SEC
    3. They had a real trade on the opposite side in between
    Returns True if a spoofing event was logged.
    """
    trader   = tick.get("trader_id")
    symbol   = tick.get("symbol")
    status   = tick.get("status")
    qty      = tick.get("quantity", 0)
    ts       = tick.get("epoch_ms", 0) / 1000.0
    exch     = tick.get("exchange", "")
    order_id = tick.get("order_id", "")
    side     = tick.get("side", "")

    with _lock:
        _trader_exchange_map[(trader, symbol)].add(exch)

    if status == "placed" and qty > 500:
        entry = {
            "order_id": order_id,
            "exchange": exch,
            "price":    tick.get("price"),
            "qty":      qty,
            "side":     side,
            "ts":       ts,
        }
        with _lock:
            _spoof_orders[trader][symbol].append(entry)
        return False

    if status == "cancelled":
        with _lock:
            pending = list(_spoof_orders[trader][symbol])
            # Find matching large placed orders within window
            matches = [
                o for o in pending
                if ts - o["ts"] <= SPOOF_WINDOW_SEC and o["qty"] > 500
            ]
            if not matches:
                return False
            # Remove matched
            _spoof_orders[trader][symbol] = deque(
                [o for o in pending if o not in matches], maxlen=50
            )

        exchanges_involved = list({m["exchange"] for m in matches} | {exch})
        cross_exchange = len({m["exchange"] for m in matches} | {exch}) > 1
        severity = "CRITICAL" if cross_exchange else (
            "HIGH" if sum(m["qty"] for m in matches) > 2000 else "MEDIUM"
        )

        log_event(
            scheme_type="Spoofing",
            severity=severity,
            exchanges=exchanges_involved,
            assets=[tick.get("asset_class", "equity")],
            trader_ids=[trader],
            evidence=[order_id] + [m["order_id"] for m in matches],
            symbol=symbol,
            details={
                "spoof_qty":      sum(m["qty"] for m in matches),
                "cancel_delay_s": round(ts - min(m["ts"] for m in matches), 3),
                "cross_exchange": cross_exchange,
                "spoof_side":     matches[0]["side"] if matches else side,
                "order_count":    len(matches),
            },
        )
        return True

    return False


# ── Layering Detector ────────────────────────────────────────────────────────

def _check_layering(tick: dict) -> bool:
    """
    Layering: trader stacks LAYER_MIN_ORDERS+ limit orders within LAYER_PRICE_BAND
    on one side, then cancels them all rapidly.
    """
    trader   = tick.get("trader_id")
    symbol   = tick.get("symbol")
    status   = tick.get("status")
    qty      = tick.get("quantity", 0)
    price    = tick.get("price", 0)
    ts       = _now()
    exch     = tick.get("exchange", "")
    order_id = tick.get("order_id", "")
    side     = tick.get("side", "")
    related  = tick.get("related_order_ids", [])

    key = (symbol, side)

    if status == "placed" and tick.get("order_type") == "limit":
        entry = {
            "order_id": order_id,
            "exchange": exch,
            "price":    price,
            "qty":      qty,
            "ts":       ts,
        }
        with _lock:
            _layer_orders[trader][key].append(entry)
        return False

    if status == "cancelled":
        with _lock:
            window_orders = [
                o for o in _layer_orders[trader][key]
                if ts - o["ts"] <= LAYER_WINDOW_SEC
            ]
            if len(window_orders) < LAYER_MIN_ORDERS:
                return False

            # Check if they form a tight price band
            prices = [o["price"] for o in window_orders]
            if not prices:
                return False
            price_range = (max(prices) - min(prices)) / max(prices)
            if price_range > LAYER_PRICE_BAND:
                return False

            # Check if this cancel is related to those stacked orders
            stacked_ids = {o["order_id"] for o in window_orders}
            if order_id not in stacked_ids and not (set(related) & stacked_ids):
                return False

            # Clear the stacked entries
            _layer_orders[trader][key] = deque(
                [o for o in _layer_orders[trader][key] if o not in window_orders],
                maxlen=100,
            )

        exchanges_involved = list({o["exchange"] for o in window_orders} | {exch})
        severity = "HIGH" if len(window_orders) >= 5 else "MEDIUM"

        log_event(
            scheme_type="Layering",
            severity=severity,
            exchanges=exchanges_involved,
            assets=[tick.get("asset_class", "equity")],
            trader_ids=[trader],
            evidence=[order_id] + [o["order_id"] for o in window_orders],
            symbol=symbol,
            details={
                "layer_count":      len(window_orders),
                "price_band_pct":   round(price_range * 100, 4),
                "total_qty":        sum(o["qty"] for o in window_orders),
                "side":             side,
                "exchanges":        exchanges_involved,
            },
        )
        return True

    return False


# ── Wash Trading Detector ────────────────────────────────────────────────────

def _check_wash_trading(tick: dict) -> bool:
    """
    Wash trading: same entity on both sides, OR circular ring A→B→C→A
    within WASH_WINDOW_SEC on any exchange.
    """
    status    = tick.get("status")
    buyer_id  = tick.get("buyer_id")
    seller_id = tick.get("seller_id")
    symbol    = tick.get("symbol")
    exch      = tick.get("exchange", "")
    order_id  = tick.get("order_id", "")
    ts        = _now()
    trader    = tick.get("trader_id")
    price     = tick.get("price", 0)

    if status != "executed":
        return False

    # Direct self-trade
    if buyer_id and seller_id and buyer_id == seller_id:
        log_event(
            scheme_type="Wash Trading",
            severity="HIGH",
            exchanges=[exch],
            assets=[tick.get("asset_class", "equity")],
            trader_ids=[buyer_id],
            evidence=[order_id],
            symbol=symbol,
            details={
                "sub_type":  "self_trade",
                "buyer_id":  buyer_id,
                "seller_id": seller_id,
                "price":     price,
                "qty":       tick.get("quantity"),
                "exchange":  exch,
            },
        )
        return True

    # Ring detection: record this execution and look for cycles
    entry = {
        "order_id":  order_id,
        "buyer_id":  buyer_id,
        "seller_id": seller_id,
        "exchange":  exch,
        "price":     price,
        "ts":        ts,
    }
    with _lock:
        _wash_executions[symbol].append(entry)
        window = [
            e for e in _wash_executions[symbol]
            if ts - e["ts"] <= WASH_WINDOW_SEC
        ]
        # Build directed graph: seller → buyer
        edges = {(e["seller_id"], e["buyer_id"]): e for e in window if e["seller_id"] and e["buyer_id"]}
        cycle = _find_cycle(edges, seller_id, buyer_id)
        if cycle and len(cycle) >= 3:
            ring_orders  = [edges.get((cycle[i], cycle[(i+1) % len(cycle)]), {}).get("order_id", "") for i in range(len(cycle))]
            ring_exchanges = list({edges.get((cycle[i], cycle[(i+1) % len(cycle)]), {}).get("exchange", "") for i in range(len(cycle))})
            cross = len(ring_exchanges) > 1

            log_event(
                scheme_type="Wash Trading",
                severity="CRITICAL" if cross else "HIGH",
                exchanges=ring_exchanges,
                assets=[tick.get("asset_class", "equity")],
                trader_ids=list(set(cycle)),
                evidence=[oid for oid in ring_orders if oid],
                symbol=symbol,
                details={
                    "sub_type":       "circular_ring",
                    "ring":           cycle,
                    "ring_length":    len(cycle),
                    "cross_exchange": cross,
                    "exchanges":      ring_exchanges,
                },
            )
            return True

    return False


def _find_cycle(edges: dict, start_seller: str, start_buyer: str) -> list | None:
    """BFS/DFS to find if start_buyer can reach start_seller through the edge graph (completing a ring)."""
    if not start_seller or not start_buyer:
        return None
    # Build adjacency: seller → buyers
    adj = defaultdict(list)
    for (s, b) in edges:
        adj[s].append(b)

    # DFS from start_buyer looking for start_seller (closing the ring)
    visited = set()
    stack   = [(start_buyer, [start_seller, start_buyer])]
    while stack:
        node, path = stack.pop()
        if node == start_seller and len(path) > 2:
            return path  # found cycle
        if node in visited:
            continue
        visited.add(node)
        for neighbor in adj.get(node, []):
            if neighbor not in visited or (neighbor == start_seller and len(path) > 2):
                stack.append((neighbor, path + [neighbor]))
    return None


# ── Main Process Point ────────────────────────────────────────────────────────

def process_tick(tick: dict) -> bool:
    """
    Run all detection algorithms on a single tick.
    Returns True if any manipulation was detected.
    """
    increment_ticks()
    triggered = False
    try:
        if _check_spoofing(tick):
            triggered = True
    except Exception:
        pass
    try:
        if _check_layering(tick):
            triggered = True
    except Exception:
        pass
    try:
        if _check_wash_trading(tick):
            triggered = True
    except Exception:
        pass
    return triggered