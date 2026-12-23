"""Helper for the evaluation-only mock provider."""
import hashlib
import hmac
import json
import time
import uuid


def auth(actor):
    return {"Authorization":"Bearer "+actor["token"]}


def signed_payment(order_id, amount, secret="whsec_aiopen_r2_test", event_id=None, timestamp=None):
    body = json.dumps({"id":event_id or str(uuid.uuid4()),"type":"payment.succeeded",
                       "data":{"order_id":order_id,"amount":amount}}, separators=(",",":")).encode()
    stamp = str(int(time.time()) if timestamp is None else timestamp)
    signature = hmac.new(secret.encode(), stamp.encode()+b"."+body, hashlib.sha256).hexdigest()
    return body, {"Content-Type":"application/json","X-Signature":f"t={stamp},v1={signature}"}
