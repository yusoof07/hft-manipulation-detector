from sklearn.ensemble import IsolationForest

model = IsolationForest(contamination=0.05, random_state=42)

data_buffer = []

def train_model():
    if len(data_buffer) >= 10:
        X = [[d["price"], d["quantity"]] for d in data_buffer]
        model.fit(X)

def predict(order):
    data_buffer.append(order)

    if len(data_buffer) < 10:
        return False

    train_model()

    X = [[order["price"], order["quantity"]]]
    result = model.predict(X)

    return result[0] == -1