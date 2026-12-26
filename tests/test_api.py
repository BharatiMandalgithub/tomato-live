import os, time, hmac, hashlib, json
os.environ["DATABASE_URL"] = "sqlite:///./test_tomato.db"
os.environ["EVAL_ENABLED"] = "true"
os.environ["JWT_SECRET"] = "test-secret"
os.environ["WEBHOOK_SECRET"] = "whsec_aiopen_r2_test"
from fastapi.testclient import TestClient
from app.main import app
from app.database import Base, engine
Base.metadata.drop_all(engine); Base.metadata.create_all(engine)
client = TestClient(app)

def actors():
    return client.post("/api/eval/actors",json={"riders":2,"restaurants":1,"customers":1,"near":{"lat":18.5204,"lng":73.8567},"rider_capacity":2}).json()

def test_eval_hook_and_order_idempotency():
    a=actors()
    headers={"Authorization":"Bearer "+a["customers"][0]["token"],"Idempotency-Key":"same-key"}
    payload={"restaurant_id":a["restaurants"][0]["id"],"total":250,"pickup_lat":18.5204,"pickup_lng":73.8567,"dropoff_lat":18.53,"dropoff_lng":73.86}
    first=client.post("/api/orders",json=payload,headers=headers)
    second=client.post("/api/orders",json=payload,headers=headers)
    assert first.status_code==201 and first.json()["id"]==second.json()["id"]

def test_payment_signature():
    a=actors()
    headers={"Authorization":"Bearer "+a["customers"][0]["token"],"Idempotency-Key":"pay-key"}
    payload={"restaurant_id":a["restaurants"][0]["id"],"total":50,"pickup_lat":18.52,"pickup_lng":73.85,"dropoff_lat":18.53,"dropoff_lng":73.86}
    order=client.post("/api/orders",json=payload,headers=headers).json()
    body=json.dumps({"id":"evt-test-1","type":"payment.succeeded","data":{"order_id":order["id"],"amount":50}},separators=(",",":")).encode()
    ts=str(int(time.time()))
    sig=hmac.new(b"whsec_aiopen_r2_test",ts.encode()+b"."+body,hashlib.sha256).hexdigest()
    r=client.post("/api/payments/webhook",content=body,headers={"Content-Type":"application/json","X-Signature":f"t={ts},v1={sig}"})
    assert r.status_code==200
    replay=client.post("/api/payments/webhook",content=body,headers={"Content-Type":"application/json","X-Signature":f"t={ts},v1={sig}"})
    assert replay.status_code==409 and replay.json()["error"]["code"]==409
    assert client.post("/api/payments/webhook",content=body,headers={"Content-Type":"application/json"}).status_code==401
    actual=client.get(f"/api/orders/{order['id']}",headers={"Authorization":headers["Authorization"]})
    assert actual.json()["payment_status"]=="PAID"


def test_validation_role_and_unpaid_transition():
    a = actors()
    customer = a["customers"][0]
    restaurant = a["restaurants"][0]
    headers = {"Authorization":"Bearer "+customer["token"],"Idempotency-Key":"validation-test"}
    payload = {"restaurant_id":restaurant["id"],"total":99}
    created = client.post("/api/orders",json=payload,headers=headers)
    assert created.status_code == 201, created.text
    order_id = created.json()["id"]
    assert client.get(f"/api/orders/{order_id}").status_code == 401
    assert client.post(f"/api/orders/{order_id}/status",json={"status":"ACCEPTED"},
                       headers={"Authorization":"Bearer "+restaurant["token"]}).status_code == 409
    assert client.post("/api/orders",json={**payload,"total":100},headers=headers).status_code == 409
    invalid=client.post("/api/orders",json={**payload,"total":-1},headers=headers)
    assert invalid.status_code==422 and "error" in invalid.json()
    other=actors()["customers"][0]
    assert client.get(f"/api/orders/{order_id}",headers={"Authorization":"Bearer "+other["token"]}).status_code==403


def test_webhook_amount_and_stale_signature():
    from scripts.client import signed_payment
    a=actors()
    customer=a["customers"][0]
    order=client.post("/api/orders",headers={"Authorization":"Bearer "+customer["token"],"Idempotency-Key":"amount"},
                      json={"restaurant_id":a["restaurants"][0]["id"],"total":50}).json()
    body,headers=signed_payment(order["id"],49)
    assert client.post("/api/payments/webhook",content=body,headers=headers).status_code==409
    body,headers=signed_payment(order["id"],50,timestamp=int(time.time())-301)
    assert client.post("/api/payments/webhook",content=body,headers=headers).status_code==401


def test_exact_initial_state_payment_gate_and_cancellation():
    from scripts.client import signed_payment
    a = actors()
    customer, restaurant = a["customers"][0], a["restaurants"][0]
    ch = {"Authorization":"Bearer "+customer["token"], "Idempotency-Key":"initial-state"}
    rh = {"Authorization":"Bearer "+restaurant["token"]}
    payload = {"restaurant_id":restaurant["id"],"total":50}
    created = client.post("/api/orders", headers=ch, json=payload)
    assert created.status_code == 201
    order = created.json()
    assert order["status"] == "PLACED" and order["payment_status"] == "PENDING"
    path = f"/api/orders/{order['id']}/status"
    assert client.post(path,headers=rh,json={"status":"ACCEPTED"}).status_code == 409
    body,h = signed_payment(order["id"],50)
    assert client.post("/api/payments/webhook",content=body,headers=h).status_code == 200
    replay=client.post("/api/orders",headers=ch,json=payload)
    assert replay.json()["id"] == order["id"] and replay.json()["payment_status"] == "PAID"
    assert client.post(path,headers=rh,json={"status":"READY"}).status_code == 409
    assert client.post(path,headers=rh,json={"status":"ACCEPTED"}).status_code == 200
    assert client.post(path,headers=ch,json={"status":"CANCELLED"}).status_code == 200
    assert client.post(path,headers=rh,json={"status":"READY"}).status_code == 409


def test_grounded_support_implicit_order_and_model_routing(monkeypatch):
    from app import support
    a=actors()
    customer, restaurant = a["customers"][0], a["restaurants"][0]
    ch={"Authorization":"Bearer "+customer["token"],"Idempotency-Key":"support"}
    order=client.post("/api/orders",headers=ch,json={"restaurant_id":restaurant["id"],"total":50}).json()
    monkeypatch.setattr(support,"choose_tool",lambda question:None)
    body={"question":"Where is my order?"}
    r=client.post("/api/support/ask",headers=ch,json=body)
    assert r.status_code == 200
    result=r.json()
    assert result["order_id"] == order["id"]
    assert result["status"] == "PLACED" and result["delay_reason"] == "payment_pending"
    other=actors()["customers"][0]
    r=client.post("/api/support/ask",headers={"Authorization":"Bearer "+other["token"]},
                  json={"order_id":order["id"],"question":"Where is my order?"})
    assert r.status_code==404
    # The model can select a tool; it cannot supply a false order state.
    monkeypatch.setattr(support,"choose_tool",lambda question:"classify_delay")
    result=client.post("/api/support/ask",headers=ch,json={"question":"Why is it late?"}).json()
    assert result["status"]=="PLACED" and result["support_mode"]=="model_tool_routing"
    assert result["delay_reason"]=="payment_pending" and result["tool_calls"][0]["name"]=="fetch_order"


def test_model_only_accepts_allowlisted_function_calls(monkeypatch):
    from app import support_model
    monkeypatch.setattr(support_model.settings,"openai_api_key","mock-model-key")
    class MockClient:
        def __init__(self,**kwargs): pass
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def post(self,url,headers,json):
            import httpx
            assert json["tool_choice"]=="required" and json["store"] is False
            assert len(json["tools"])==2
            return httpx.Response(200,request=httpx.Request("POST",url),
                                  json={"output":[{"type":"function_call","name":"classify_delay",
                                                   "arguments":"{}"}]})
    monkeypatch.setattr(support_model.httpx,"Client",MockClient)
    assert support_model.choose_tool("Why is it late?")=="classify_delay"


def test_offline_intent_model_and_admin_delay_reports(monkeypatch):
    from app import support
    from app.actors import add_actor
    from app.database import SessionLocal
    from app.models import Role
    from app.support_intent import select_intent
    assert select_intent("where is my delivery now") == "fetch_order"
    assert select_intent("what is holding up the delivery") == "classify_delay"
    monkeypatch.setattr(support,"choose_tool",lambda question:None)
    a=actors()
    customer,restaurant=a["customers"][0],a["restaurants"][0]
    ch={"Authorization":"Bearer "+customer["token"],"Idempotency-Key":"ops-test"}
    order=client.post("/api/orders",headers=ch,json={"restaurant_id":restaurant["id"],"total":50}).json()
    response=client.post("/api/support/ask",headers=ch,json={"order_id":order["id"],"question":"What is holding up the delivery?"})
    assert response.status_code==200 and response.json()["selected_tool"]=="classify_delay"
    assert response.json()["support_mode"]=="local_intent_model"
    path="/api/admin/delays?order_id="+order["id"]
    assert client.get(path,headers=ch).status_code==403
    with SessionLocal() as db:
        admin=add_actor(db,Role.admin)
        db.commit()
    reports=client.get(path,headers={"Authorization":"Bearer "+admin["token"]}).json()["reports"]
    assert len(reports)==1 and reports[0]["reason"]=="payment_pending"
