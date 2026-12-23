from datetime import datetime, timedelta, timezone
from jose import jwt, JWTError
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session
from app.config import settings
from app.database import get_db
from app.models import User
from app.redis_client import rate_allowed

bearer = HTTPBearer(auto_error=False)


def create_token(user: User) -> str:
    payload = {"sub": user.id, "role": user.role.value, "ver": user.token_version,
               "exp": datetime.now(timezone.utc) + timedelta(minutes=settings.access_token_minutes)}
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def current_user(request: Request, creds: HTTPAuthorizationCredentials | None = Depends(bearer),
                 db: Session = Depends(get_db)):
    if not creds:
        raise HTTPException(401, "Missing bearer token")
    try:
        data = jwt.decode(creds.credentials, settings.jwt_secret, algorithms=[settings.jwt_algorithm],
                          options={"require_exp": True, "require_sub": True})
        user = db.get(User, data.get("sub"))
        if not user or not user.is_active or data.get("ver") != user.token_version or data.get("role") != user.role.value:
            raise HTTPException(401, "Invalid or revoked token")
    except JWTError:
        raise HTTPException(401, "Invalid or expired token")
    if not rate_allowed(user.id, "api", settings.rate_limit_per_minute):
        raise HTTPException(429, "Rate limit exceeded", headers={"Retry-After": "60"})
    if request.url.path == "/api/support/ask" and not rate_allowed(user.id, "support", settings.support_rate_limit_per_minute):
        raise HTTPException(429, "Support rate limit exceeded", headers={"Retry-After": "60"})
    return user


def require_roles(*roles):
    def dependency(user: User = Depends(current_user)):
        if user.role.value not in roles:
            raise HTTPException(403, "Insufficient role")
        return user
    return dependency


def authorize_order(user, order):
    if user.role.value != "admin" and user.id not in (order.customer_id, order.restaurant_id, order.rider_id):
        raise HTTPException(403, "Not allowed")
