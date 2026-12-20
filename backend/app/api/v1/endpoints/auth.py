from datetime import datetime, timedelta, timezone
from typing import Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db, get_optional_current_user
from app.core.config import settings
from app.core.rate_limit import get_real_client_ip, limiter
from app.core.security import (
    create_access_token,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)
from app.models.user import RefreshToken, User
from app.schemas.user import RefreshRequest, Token, UserCreate, UserLogin, UserResponse
from app.services.audit_service import log_audit

router = APIRouter()

REFRESH_COOKIE_NAME = "nexavault_refresh_token"


def _set_refresh_cookie(response: Response, raw_refresh_token: str) -> None:
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=raw_refresh_token,
        httponly=True,
        samesite="lax",
        secure=settings.ENVIRONMENT.lower() in ("production", "staging"),
        max_age=settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400,
        path=f"{settings.API_V1_STR}/auth",
    )


def _clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        path=f"{settings.API_V1_STR}/auth",
    )


def _enforce_same_origin_csrf(request: Request) -> None:
    """Reject cookie-bearing POST requests whose Origin header is not in trusted CORS_ORIGINS."""
    origin = request.headers.get("origin")
    if origin:
        clean_origin = origin.rstrip("/")
        allowed = {o.rstrip("/") for o in settings.CORS_ORIGINS}
        host = request.headers.get("host")
        if host:
            allowed.add(f"{request.url.scheme}://{host}")
        if clean_origin not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Untrusted request origin.",
            )


def _issue_session_tokens(
    db: Session,
    user: User,
    response: Response,
    family_id: Optional[str] = None,
) -> tuple[str, str]:
    raw_refresh = generate_refresh_token()
    token_hash = hash_refresh_token(raw_refresh)
    assigned_family = family_id or uuid.uuid4().hex
    expires_at = datetime.now(timezone.utc) + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)

    db.add(
        RefreshToken(
            user_id=user.id,
            token_hash=token_hash,
            family_id=assigned_family,
            expires_at=expires_at,
        )
    )
    access_token = create_access_token(
        subject=user.email,
        role=user.role,
        extra_claims={
            "id": user.id,
            "department": user.department,
            "full_name": user.full_name,
            "tv": user.token_version or 0,
        },
    )
    _set_refresh_cookie(response, raw_refresh)
    return access_token, raw_refresh


@router.post("/register", response_model=Token, status_code=status.HTTP_201_CREATED)
@limiter.limit(settings.RATE_LIMIT_REGISTER)
def register_student(
    user_in: UserCreate,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    """
    Public student registration endpoint.
    PUBLIC REGISTRATION = STUDENT ONLY.
    Staff and Administrator accounts cannot self-register through this endpoint.
    """
    email_clean = user_in.email.lower().strip()
    
    # Check if email is already registered
    existing_user = db.query(User).filter(User.email == email_clean).first()
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="An account with this email address already exists."
        )

    # Force role to student for public registration
    db_user = User(
        email=email_clean,
        hashed_password=hash_password(user_in.password),
        full_name=user_in.full_name.strip(),
        role="student",
        is_active=True
    )
    db.add(db_user)
    db.flush()

    # Log audit entry in the same transaction
    client_ip = get_real_client_ip(request)
    log_audit(
        db=db,
        actor_id=db_user.id,
        action_type="USER_REGISTERED",
        category="SECURITY",
        entity_type="USER",
        entity_id=db_user.id,
        new_value={"email": db_user.email, "role": db_user.role, "full_name": db_user.full_name},
        ip_address=client_ip,
    )

    access_token, raw_refresh = _issue_session_tokens(db, db_user, response)
    db.commit()
    db.refresh(db_user)

    return Token(
        access_token=access_token,
        refresh_token=raw_refresh,
        token_type="bearer",
        user=UserResponse.model_validate(db_user),
    )


@router.post("/login", response_model=Token)
@limiter.limit(settings.RATE_LIMIT_LOGIN)
def login_user(
    credentials: UserLogin,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    """Authenticates a user and returns a signed JWT access token and rotated refresh token."""
    email_clean = credentials.email.lower().strip()
    user = db.query(User).filter(User.email == email_clean).first()

    client_ip = get_real_client_ip(request)

    if not user or not verify_password(credentials.password, user.hashed_password):
        log_audit(
            db=db,
            actor_id=user.id if user else None,
            action_type="USER_LOGIN_FAILED",
            category="SECURITY",
            status="FAILURE",
            entity_type="USER",
            resource_type="USER",
            resource_name=email_clean,
            description=f"Failed login attempt for {email_clean}",
            entity_id=user.id if user else None,
            error_reason="Invalid email or password",
            new_value={"attempted_email": email_clean},
            ip_address=client_ip,
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="The email or password you entered is incorrect. Please try again.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.is_active:
        log_audit(
            db=db,
            actor_id=user.id,
            action_type="USER_LOGIN_FAILED",
            entity_type="USER",
            entity_id=user.id,
            status="FAILURE",
            error_reason="User account is inactive",
            new_value={"email": email_clean},
            ip_address=client_ip,
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Your user account is inactive. Please contact support."
        )

    log_audit(
        db=db,
        actor_id=user.id,
        action_type="USER_LOGIN_SUCCESS",
        category="SECURITY",
        entity_type="USER",
        entity_id=user.id,
        status="SUCCESS",
        new_value={"email": user.email, "role": user.role},
        ip_address=client_ip,
    )
    access_token, raw_refresh = _issue_session_tokens(db, user, response)
    db.commit()

    return Token(
        access_token=access_token,
        refresh_token=raw_refresh,
        token_type="bearer",
        user=UserResponse.model_validate(user),
    )


@router.post("/refresh", response_model=Token)
@limiter.limit(settings.RATE_LIMIT_REFRESH)
def refresh_access_token(
    request: Request,
    response: Response,
    payload: Optional[RefreshRequest] = None,
    db: Session = Depends(get_db),
):
    """Rotates a valid refresh token and issues a new short-lived access token."""
    _enforce_same_origin_csrf(request)
    raw_token = (payload.refresh_token if payload and payload.refresh_token else None) or request.cookies.get(REFRESH_COOKIE_NAME)
    if not raw_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token missing.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token_hash = hash_refresh_token(raw_token)
    db_token = (
        db.query(RefreshToken)
        .filter(RefreshToken.token_hash == token_hash)
        .with_for_update()
        .first()
    )
    if not db_token:
        _clear_refresh_cookie(response)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    now = datetime.now(timezone.utc)
    client_ip = get_real_client_ip(request)
    user = db.query(User).filter(User.id == db_token.user_id).first()

    # Replay / revoked token detection: revoke the entire token family and bump token_version
    if db_token.revoked_at is not None or db_token.replaced_by_hash is not None:
        db.query(RefreshToken).filter(
            RefreshToken.family_id == db_token.family_id,
            RefreshToken.revoked_at.is_(None),
        ).update({"revoked_at": now}, synchronize_session=False)
        if user:
            user.token_version = (user.token_version or 0) + 1
        log_audit(
            db=db,
            actor_id=user.id if user else None,
            action_type="REFRESH_TOKEN_REPLAY_DETECTED",
            category="SECURITY",
            status="FAILURE",
            entity_type="USER",
            entity_id=db_token.user_id,
            error_reason="Attempted reuse of rotated or revoked refresh token",
            new_value={"family_id": db_token.family_id},
            ip_address=client_ip,
        )
        db.commit()
        _clear_refresh_cookie(response)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token reuse detected. Session has been revoked.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    expires_at = db_token.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= now:
        db_token.revoked_at = now
        db.commit()
        _clear_refresh_cookie(response)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token has expired.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user or not user.is_active:
        db_token.revoked_at = now
        db.commit()
        _clear_refresh_cookie(response)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account is inactive or unavailable.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    access_token, new_raw_refresh = _issue_session_tokens(
        db,
        user,
        response,
        family_id=db_token.family_id,
    )
    db_token.revoked_at = now
    db_token.replaced_by_hash = hash_refresh_token(new_raw_refresh)

    log_audit(
        db=db,
        actor_id=user.id,
        action_type="TOKEN_REFRESHED",
        category="SECURITY",
        entity_type="USER",
        entity_id=user.id,
        status="SUCCESS",
        new_value={"family_id": db_token.family_id},
        ip_address=client_ip,
    )
    db.commit()

    return Token(
        access_token=access_token,
        refresh_token=new_raw_refresh,
        token_type="bearer",
        user=UserResponse.model_validate(user),
    )


@router.post("/logout")
def logout_user(
    request: Request,
    response: Response,
    payload: Optional[RefreshRequest] = None,
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_current_user),
):
    """Revokes the active refresh token family and increments token_version to invalidate access tokens."""
    _enforce_same_origin_csrf(request)
    now = datetime.now(timezone.utc)
    client_ip = get_real_client_ip(request)
    raw_token = (payload.refresh_token if payload and payload.refresh_token else None) or request.cookies.get(REFRESH_COOKIE_NAME)

    target_user = current_user
    revoked_family = None

    if raw_token:
        db_token = db.query(RefreshToken).filter(RefreshToken.token_hash == hash_refresh_token(raw_token)).first()
        if db_token:
            revoked_family = db_token.family_id
            db.query(RefreshToken).filter(
                RefreshToken.family_id == db_token.family_id,
                RefreshToken.revoked_at.is_(None),
            ).update({"revoked_at": now}, synchronize_session=False)
            if target_user is None:
                target_user = db.query(User).filter(User.id == db_token.user_id).first()

    if target_user:
        target_user.token_version = (target_user.token_version or 0) + 1
        if not revoked_family:
            db.query(RefreshToken).filter(
                RefreshToken.user_id == target_user.id,
                RefreshToken.revoked_at.is_(None),
            ).update({"revoked_at": now}, synchronize_session=False)
        log_audit(
            db=db,
            actor_id=target_user.id,
            action_type="USER_LOGOUT",
            category="SECURITY",
            entity_type="USER",
            entity_id=target_user.id,
            status="SUCCESS",
            new_value={"family_id": revoked_family, "token_version": target_user.token_version},
            ip_address=client_ip,
        )
        db.commit()

    _clear_refresh_cookie(response)
    return {"detail": "Successfully logged out."}


@router.get("/me", response_model=UserResponse)
def get_authenticated_user_profile(current_user: User = Depends(get_current_user)):
    """Returns the profile of the currently authenticated user."""
    return current_user
