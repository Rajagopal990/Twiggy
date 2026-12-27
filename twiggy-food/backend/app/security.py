from datetime import datetime, timedelta, timezone
import jwt
from pwdlib import PasswordHash
from fastapi import Depends, HTTPException
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session
from app.config import JWT_SECRET
from app.database import get_db
from app.models import User

hasher = PasswordHash.recommended()
bearer = HTTPBearer(auto_error=False)
def make_token(user_id: str) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode({"sub": user_id, "iat": now, "exp": now + timedelta(hours=12)}, JWT_SECRET, algorithm="HS256")
def current_user(credentials: HTTPAuthorizationCredentials | None = Depends(bearer), db: Session = Depends(get_db)) -> User:
    if not credentials:
        raise HTTPException(401, "Bearer token required")
    try:
        user_id = jwt.decode(credentials.credentials, JWT_SECRET, algorithms=["HS256"]).get("sub")
    except jwt.PyJWTError as exc:
        raise HTTPException(401, "Invalid or expired bearer token") from exc
    user = db.get(User, user_id) if user_id else None
    if user is None:
        raise HTTPException(401, "Invalid or expired bearer token")
    return user
