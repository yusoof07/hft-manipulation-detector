"""
tick_engine.py — Multi-Exchange Level 3 HFT Tick Data Generator
Simulates terabyte-scale order book data across 4 exchanges and 3 asset classes.
Probabilistically injects spoofing, layering, and wash trading patterns.
"""
import time
import uuid
import random
import threading
from collections import defaultdict, deque
from datetime import datetime, timezone

# ── Exchange & Asset Universe ───────────────────────────────────────────────
EXCHANGES = ["NYSE", "NASDAQ", "CBOE", "CME"]

SYMBOLS = {
    "equity":  ["AAPL", "MSFT", "TSLA", "AMZN", "NVDA", "META", "GOOGL", "JPM"],
    "futures": ["ES", "NQ", "CL", "GC", "SI", "ZB"],
    "options": ["SPY_C", "SPY_P", "QQQ_C", "QQQ_P", "AAPL_C", "AAPL_P"],
}

ALL_SYMBOLS = [s for syms in SYMBOLS.values() for s in syms]

# Traders: 50 normal + 10 manipulators (IDs 1001–1010)
NORMAL_TRADERS    = [f"TRD-{i:04d}" for i in range(1, 51)]
MANIPULATOR_IDS   = [f"MNP-{i:04d}" for i in range(1001, 1011)]
ALL_TRADERS       = NORMAL_TRADERS + MANIPULATOR_IDS

# Wash-trading rings: groups of traders who trade among themselves
WASH_RINGS = [
    ["MNP-1001", "MNP-1002", "MNP-1003"],
    ["MNP-1004", "MNP-1005"],
    ["MNP-1006", "MNP-1007", "MNP-1008"],
]

# ── Order Book State ────────────────────────────────────────────────────────
_order_registry: dict[str, dict] = {}          # order_id → order dict
_trader_open_orders: dict[str, deque] = defaultdict(lambda: deque(maxlen=200))
_lock = threading.Lock()


def _asset_class_for(symbol: str) -> str:
    for cls, syms in SYMBOLS.items():
        if symbol in syms:
            return cls
    return "equity"


def _base_price(symbol: str) -> float:
    """Stable reference prices for each symbol."""
    prices = {
        "AAPL": 185.0, "MSFT": 420.0, "TSLA": 175.0, "AMZN": 195.0,
        "NVDA": 875.0, "META": 510.0, "GOOGL": 175.0, "JPM": 215.0,
        "ES": 5230.0,  "NQ": 18350.0, "CL": 83.0,  "GC": 2340.0,
        "SI": 27.0,    "ZB": 118.0,
        "SPY_C": 12.5, "SPY_P": 9.8,  "QQQ_C": 11.0, "QQQ_P": 8.5,
        "AAPL_C": 6.2, "AAPL_P": 4.1,
    }
    return prices.get(symbol, 100.0)


# ── Pattern Generators ──────────────────────────────────────────────────────

def _make_order(
    trader_id: str,
    exchange: str,
    symbol: str,
    side: str,
    price: float,
    quantity: int,
    order_type: str = "limit",
    status: str = "placed",
    related_order_ids: list | None = None,
    pattern: str | None = None,
) -> dict:
    """Construct a single Level-3 order tick record."""
    order_id = str(uuid.uuid4())
    asset_class = _asset_class_for(symbol)
    order = {
        "order_id":          order_id,
        "timestamp":         datetime.now(timezone.utc).isoformat(),
        "epoch_ms":          int(time.time() * 1000),
        "exchange":          exchange,
        "symbol":            symbol,
        "asset_class":       asset_class,
        "trader_id":         trader_id,
        "side":              side,
        "price":             round(price, 4),
        "quantity":          quantity,
        "order_type":        order_type,
        "status":            status,
        "related_order_ids": related_order_ids or [],
        "pattern":           pattern,   # internal label for injected patterns
        "buyer_id":          trader_id if side == "buy"  else None,
        "seller_id":         trader_id if side == "sell" else None,
    }
    with _lock:
        _order_registry[order_id] = order
        _trader_open_orders[trader_id].append(order_id)
    return order


def generate_normal_tick() -> dict:
    """Generate a legitimate Level-3 order tick."""
    trader  = random.choice(NORMAL_TRADERS)
    symbol  = random.choice(ALL_SYMBOLS)
    exch    = random.choice(EXCHANGES)
    base    = _base_price(symbol)
    price   = round(base * random.uniform(0.995, 1.005), 4)
    qty     = random.randint(1, 300)
    side    = random.choice(["buy", "sell"])
    status  = random.choices(
        ["placed", "executed", "cancelled"],
        weights=[0.6, 0.3, 0.1]
    )[0]
    return _make_order(trader, exch, symbol, side, price, qty, status=status)


# ── Spoofing Pattern ─────────────────────────────────────────────────────────
def generate_spoof_sequence() -> list[dict]:
    """
    Spoofer places a large fake order, waits a moment (simulated by
    successive ticks), then cancels it — potentially across 2 exchanges.
    """
    manipulator = random.choice(MANIPULATOR_IDS)
    symbol = random.choice(SYMBOLS["equity"] + SYMBOLS["futures"])
    base   = _base_price(symbol)
    exchanges = random.sample(EXCHANGES, k=random.randint(1, 2))
    ticks  = []

    for exch in exchanges:
        # Place a massive order far from mid to move book
        spoof_qty   = random.randint(800, 5000)
        spoof_side  = random.choice(["buy", "sell"])
        spoof_price = base * (0.99 if spoof_side == "buy" else 1.01)
        place = _make_order(
            manipulator, exch, symbol, spoof_side,
            spoof_price, spoof_qty,
            status="placed", pattern="spoof_place"
        )
        ticks.append(place)

        # Tiny real order on opposite side (the true intent)
        real_qty  = random.randint(10, 100)
        real_side = "sell" if spoof_side == "buy" else "buy"
        real_price = base * random.uniform(0.999, 1.001)
        real = _make_order(
            manipulator, exch, symbol, real_side,
            real_price, real_qty,
            status="executed", pattern="spoof_real_trade",
            related_order_ids=[place["order_id"]]
        )
        ticks.append(real)

        # Cancel the spoof order
        cancel = dict(place)
        cancel["order_id"]  = str(uuid.uuid4())
        cancel["status"]    = "cancelled"
        cancel["timestamp"] = datetime.now(timezone.utc).isoformat()
        cancel["pattern"]   = "spoof_cancel"
        cancel["related_order_ids"] = [place["order_id"]]
        ticks.append(cancel)

    return ticks


# ── Layering Pattern ─────────────────────────────────────────────────────────
def generate_layering_sequence() -> list[dict]:
    """
    Manipulator stacks 3–7 limit orders within 1% price band on one side,
    then cancels them all after a small favorable price move.
    Optionally cross-asset: equity layers + futures hedge.
    """
    manipulator = random.choice(MANIPULATOR_IDS)
    symbol  = random.choice(SYMBOLS["equity"])
    exch    = random.choice(EXCHANGES)
    base    = _base_price(symbol)
    side    = random.choice(["buy", "sell"])
    n_layers = random.randint(3, 7)
    ticks   = []
    layer_ids = []

    for i in range(n_layers):
        offset = i * 0.001 * (-1 if side == "buy" else 1)
        price  = base * (1 + offset)
        qty    = random.randint(200, 1000)
        layer  = _make_order(
            manipulator, exch, symbol, side,
            price, qty,
            status="placed", pattern="layer_place"
        )
        layer_ids.append(layer["order_id"])
        ticks.append(layer)

    # Optional futures hedge on CME
    if random.random() < 0.5:
        fut_sym  = random.choice(SYMBOLS["futures"])
        fut_side = "sell" if side == "buy" else "buy"
        hedge    = _make_order(
            manipulator, "CME", fut_sym, fut_side,
            _base_price(fut_sym) * random.uniform(0.999, 1.001),
            random.randint(1, 20),
            status="executed", pattern="layer_hedge",
            related_order_ids=layer_ids
        )
        ticks.append(hedge)

    # Cancel all layers
    for oid in layer_ids:
        orig = _order_registry.get(oid, {})
        cancel = dict(orig)
        cancel["order_id"]  = str(uuid.uuid4())
        cancel["status"]    = "cancelled"
        cancel["timestamp"] = datetime.now(timezone.utc).isoformat()
        cancel["pattern"]   = "layer_cancel"
        cancel["related_order_ids"] = layer_ids
        ticks.append(cancel)

    return ticks


# ── Wash Trading Pattern ─────────────────────────────────────────────────────
def generate_wash_sequence() -> list[dict]:
    """
    Ring of 2–3 colluding traders execute circular trades to inflate
    volume, potentially across exchanges.
    """
    ring = random.choice(WASH_RINGS)
    n    = min(len(ring), random.randint(2, 3))
    ring_members = ring[:n]
    symbol  = random.choice(ALL_SYMBOLS)
    base    = _base_price(symbol)
    ticks   = []
    prev_ids = []

    for i, trader in enumerate(ring_members):
        exch  = random.choice(EXCHANGES)        # can differ — cross-exchange wash
        price = base * random.uniform(0.999, 1.001)
        qty   = random.randint(100, 500)
        side  = "buy" if i % 2 == 0 else "sell"
        t     = _make_order(
            trader, exch, symbol, side,
            price, qty,
            status="executed",
            pattern="wash_trade",
            related_order_ids=prev_ids.copy()
        )
        # cross-fill: buyer_id / seller_id reflect the ring
        t["buyer_id"]  = ring_members[(i + 1) % n]
        t["seller_id"] = trader
        prev_ids = [t["order_id"]]
        ticks.append(t)

    return ticks


# ── Main Generator ───────────────────────────────────────────────────────────
def tick_stream(
    ticks_per_second: int = 500,
    spoof_prob:  float = 0.04,
    layer_prob:  float = 0.03,
    wash_prob:   float = 0.03,
):
    """
    Infinite generator that yields Level-3 tick dicts.
    Mixes normal flow with injected manipulation patterns.
    Designed for high throughput (default 500 ticks/sec ≈ terabyte-scale data over time).
    """
    interval = 1.0 / ticks_per_second
    while True:
        r = random.random()
        if r < spoof_prob:
            for tick in generate_spoof_sequence():
                yield tick
                time.sleep(interval * 0.1)
        elif r < spoof_prob + layer_prob:
            for tick in generate_layering_sequence():
                yield tick
                time.sleep(interval * 0.1)
        elif r < spoof_prob + layer_prob + wash_prob:
            for tick in generate_wash_sequence():
                yield tick
                time.sleep(interval * 0.1)
        else:
            yield generate_normal_tick()
            time.sleep(interval)
