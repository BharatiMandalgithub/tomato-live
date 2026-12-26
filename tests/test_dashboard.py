"""Static UI routes and preservation of the public OpenAPI contract."""
import os
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_tomato.db")
os.environ.setdefault("EVAL_ENABLED", "true")
os.environ.setdefault("JWT_SECRET", "test-secret")
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)


def test_dashboard_html_and_assets():
    response = client.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert 'id="order-form"' in response.text
    assert 'id="stream-state"' in response.text
    assert client.get("/ui-assets/style.css").status_code == 200
    javascript = client.get("/ui-assets/dashboard.js")
    assert javascript.status_code == 200
    assert "text/event-stream" in javascript.text
    assert "localStorage" not in javascript.text
    assert "JWT_SECRET" not in javascript.text


def test_ui_does_not_change_required_api_schema():
    response = client.get("/openapi.json")
    assert response.status_code == 200
    paths = response.json()["paths"]
    assert "/" not in paths
    for path, method in {
        "/health": "get", "/api/eval/actors": "post",
        "/api/orders": "post", "/api/orders/{order_id}": "get",
        "/api/orders/{order_id}/status": "post", "/api/orders/{order_id}/track": "get",
        "/api/payments/webhook": "post", "/api/riders/{rider_id}/location": "post",
        "/api/riders/{rider_id}/offers": "get",
        "/api/riders/{rider_id}/offers/{offer_id}/accept": "post",
        "/api/support/ask": "post",
    }.items():
        assert method in paths[path]
    signature = [p for p in paths["/api/payments/webhook"]["post"]["parameters"]
                 if p["name"].lower() == "x-signature" and p["in"] == "header"]
    assert len(signature) == 1 and signature[0]["required"] is True
    assert client.get("/api/orders/not-an-order").status_code == 401
