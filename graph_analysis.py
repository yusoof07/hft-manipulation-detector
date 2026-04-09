import networkx as nx

G = nx.Graph()

def update_graph(order):
    G.add_edge(order["buyer_id"], order["seller_id"])

def get_most_active_trader():
    if len(G.nodes) == 0:
        return None
    degrees = dict(G.degree())
    return max(degrees, key=degrees.get)

def get_all_connections():
    return list(G.edges())

def get_trader_connections(trader_id):
    if trader_id in G:
        return list(G.neighbors(trader_id))
    return []

if __name__ == "__main__":
    print("--- Running Graph Analysis Tests ---")
    
    # Example 1: Basic connections
    print("\n[Test 1: Adding basic connections]")
    update_graph({"buyer_id": "TraderA", "seller_id": "TraderB"})
    update_graph({"buyer_id": "TraderA", "seller_id": "TraderC"})
    update_graph({"buyer_id": "TraderB", "seller_id": "TraderC"})
    
    print("All connections:", get_all_connections())
    print("Most active trader:", get_most_active_trader())
    print("Trader A's connections:", get_trader_connections("TraderA"))
    print("Trader C's connections:", get_trader_connections("TraderC"))

    # Example 2: Introducing a new highly active trader
    print("\n[Test 2: Introducing a highly active trader 'TraderX']")
    update_graph({"buyer_id": "TraderX", "seller_id": "TraderA"})
    update_graph({"buyer_id": "TraderX", "seller_id": "TraderB"})
    update_graph({"buyer_id": "TraderX", "seller_id": "TraderC"})
    update_graph({"buyer_id": "TraderX", "seller_id": "TraderY"})
    update_graph({"buyer_id": "TraderX", "seller_id": "TraderZ"})

    print("All connections:", get_all_connections())
    print("Most active trader:", get_most_active_trader())
    print("Trader X's connections:", get_trader_connections("TraderX"))
    print("Connections for non-existent trader (TraderQ):", get_trader_connections("TraderQ"))