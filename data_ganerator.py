import random
import time

def generate_data():
    trader = random.randint(1, 5)
    return {
        "timestamp": time.time(),
        "trader_id": trader,
        "buyer_id": trader,
        "seller_id": random.randint(1, 5),
        "order_type": random.choice(["buy", "sell"]),
        "price": random.randint(100, 200),
        "quantity": random.randint(10, 1000),
        "status": random.choice(["placed", "cancelled", "executed"])
    }