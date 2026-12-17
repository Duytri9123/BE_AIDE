import logging
import secrets
from datetime import timezone
import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, or_
from app.db.session import get_db
from app.models.user import User
from app.models.user_profile import UserProfile
from app.core.security import verify_password, get_password_hash, create_access_token, create_refresh_token, decode_token
from pydantic import BaseModel, EmailStr
import os
from typing import Optional
from app.services.auth.otp_service import OTPService
from app.services.user_presence import clear_user_presence, extract_client_ip, record_user_activity

logger = logging.getLogger(__name__)

router = APIRouter()

class LoginRequest(BaseModel):
    email: str
    password: str

class SendOtpRequest(BaseModel):
    email: EmailStr
    purpose: Optional[str] = "register"

class RegisterRequest(BaseModel):
    email: EmailStr
    password: str
    name: Optional[str] = None
    otp: Optional[str] = None

class GoogleAuthRequest(BaseModel):
    credential: Optional[str] = None
    token: Optional[str] = None
    email: Optional[EmailStr] = None
    name: Optional[str] = None
    picture: Optional[str] = None

class TokenResponse(BaseModel):
    token: str
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    avatar_url: Optional[str] = None

class RefreshRequest(BaseModel):
    refresh_token: str

@router.post("/send-otp")
async def send_otp(request: SendOtpRequest, db: AsyncSession = Depends(get_db)):
    """Gửi mã xác thực OTP 6 số đến Gmail người dùng."""
    clean_email = request.email.lower().strip()

    # Nếu gửi OTP cho mục đích đăng ký tài khoản, kiểm tra trùng email
    if request.purpose == "register":
        stmt = select(User).where(User.email == clean_email)
        result = await db.execute(stmt)
        if result.scalar_one_or_none():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Email này đã được đăng ký tài khoản trong hệ thống. Vui lòng đăng nhập!",
            )

    success, message, dev_otp = OTPService.send_otp(clean_email)
    if not success:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=message,
        )

    response_data = {"message": message, "email": clean_email}
    if os.getenv("DEBUG", "true").lower() == "true" and dev_otp:
        response_data["dev_otp"] = dev_otp

    return response_data

@router.post("/register")
async def register(request: RegisterRequest, db: AsyncSession = Depends(get_db)):
    clean_email = request.email.lower().strip()

    # Kiểm tra mã OTP bắt buộc khi đăng ký email
    if not request.otp:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Vui lòng nhập mã xác thực OTP được gửi đến hòm thư Gmail của bạn.",
        )

    if not OTPService.verify_otp(clean_email, request.otp):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Mã OTP không chính xác hoặc đã hết hạn. Vui lòng kiểm tra lại Gmail hoặc gửi lại mã mới!",
        )

    stmt = select(User).where(User.email == clean_email)
    result = await db.execute(stmt)
    existing_user = result.scalar_one_or_none()
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email đã được đăng ký trong hệ thống",
        )

    user = User(
        email=clean_email,
        name=request.name.strip() if request.name else clean_email.split("@")[0],
        hashed_password=get_password_hash(request.password),
        status="active",
        role="user",
        tokens=1000000,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)

    try:
        from app.services.activity_logger import log_activity
        await log_activity(
            db=db,
            action=f"Người dùng mới đăng ký: {user.name or user.email}",
            user_id=user.id,
            entity_type="Người dùng",
            entity_id=str(user.id),
            details={"email": user.email, "role": user.role},
            create_notification=True,
            notification_title="Người dùng mới đăng ký",
            notification_body=f"Kỹ sư điện {user.name or user.email} vừa đăng ký tài khoản",
            notification_type="new-user",
            notification_link="/admin/user/list"
        )
    except Exception as e:
        logger.warning(f"Lỗi log hoạt động đăng ký: {e}")

    return {
        "message": "Đăng ký tài khoản thành công",
        "user_id": user.id,
        "email": user.email,
    }

@router.post("/login", response_model=TokenResponse)
async def login(request: LoginRequest, http_request: Request, db: AsyncSession = Depends(get_db)):
    login_identifier = request.email.strip()
    # Support login with either email or name
    stmt = select(User).where(
        or_(
            User.email == login_identifier.lower(),
            User.name == login_identifier
        )
    )
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()

    if not user or not verify_password(request.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Email/Tên đăng nhập hoặc mật khẩu không chính xác",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Tài khoản của bạn đã bị vô hiệu hóa",
        )

    access_token = create_access_token(user.id)
    refresh_token = create_refresh_token(user.id)

    client_ip = extract_client_ip(http_request)
    await record_user_activity(
        db=db,
        user=user,
        ip=client_ip,
        path=http_request.url.path,
        user_agent=http_request.headers.get("user-agent"),
        force_db=True,
        is_login=True,
    )
    try:
        from app.services.activity_logger import log_activity
        await log_activity(
            db=db,
            action=f"Đăng nhập hệ thống: {user.name or user.email}",
            user_id=user.id,
            entity_type="Người dùng",
            entity_id=str(user.id),
            ip_address=client_ip,
            user_agent=http_request.headers.get("user-agent"),
            create_notification=False,
        )
    except Exception as e:
        logger.warning(f"Lỗi log đăng nhập: {e}")

    return {
        "token": access_token,
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
    }

@router.post("/refresh")
async def refresh(http_request: Request, refresh_token: Optional[str] = None, request: Optional[RefreshRequest] = None, db: AsyncSession = Depends(get_db)):
    payload = decode_token(request.refresh_token if request else (refresh_token or ""))
    user_id = payload.get("sub")
    if not user_id or payload.get("type") != "refresh":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token không hợp lệ",
        )

    stmt = select(User).where(User.id == int(user_id))
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()
    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Người dùng không tồn tại hoặc đã bị vô hiệu hóa",
        )

    if user.token_valid_after is not None:
        valid_after = user.token_valid_after
        if valid_after.tzinfo is None:
            valid_after = valid_after.replace(tzinfo=timezone.utc)
        token_iat = payload.get("iat")
        if token_iat is None or int(token_iat) < int(valid_after.timestamp()):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Phiên đăng nhập đã hết hiệu lực, vui lòng đăng nhập lại",
            )

    await record_user_activity(
        db=db,
        user=user,
        ip=extract_client_ip(http_request),
        path=http_request.url.path,
        user_agent=http_request.headers.get("user-agent"),
    )

    new_access_token = create_access_token(user.id)
    return {
        "access_token": new_access_token,
        "token": new_access_token,
        "token_type": "bearer",
    }

@router.post("/logout")
async def logout(http_request: Request, db: AsyncSession = Depends(get_db)):
    authorization = http_request.headers.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        payload = decode_token(authorization.split(" ", 1)[1].strip())
        uid = payload.get("sub")
        if uid and str(uid).isdigit():
            uid_int = int(uid)
            clear_user_presence(uid_int)
            try:
                from app.services.activity_logger import log_activity
                await log_activity(
                    db=db,
                    action="Đăng xuất khỏi hệ thống",
                    user_id=uid_int,
                    entity_type="Người dùng",
                    entity_id=str(uid_int),
                    ip_address=extract_client_ip(http_request),
                    create_notification=False,
                )
            except Exception:
                pass
    return {"message": "Đăng xuất thành công"}

@router.post("/google", response_model=TokenResponse)
async def google_auth(request: GoogleAuthRequest, http_request: Request, db: AsyncSession = Depends(get_db)):
    """Đăng nhập hoặc tự động đăng ký qua Google OAuth ID Token."""
    from app.core.config import settings
    if not settings.GOOGLE_CLIENT_ID:
        raise HTTPException(503, "Đăng nhập Google chưa được cấu hình xác thực.")
    email = None
    name = None
    picture = None
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            if request.credential:
                res = await client.get("https://oauth2.googleapis.com/tokeninfo", params={"id_token": request.credential})
                data = res.json() if res.status_code == 200 else {}
                valid = (data.get("aud") == settings.GOOGLE_CLIENT_ID
                         and data.get("iss") in ("accounts.google.com", "https://accounts.google.com")
                         and str(data.get("email_verified")).lower() == "true")
            elif request.token:
                info = await client.get("https://oauth2.googleapis.com/tokeninfo", params={"access_token": request.token})
                token_data = info.json() if info.status_code == 200 else {}
                res = await client.get("https://www.googleapis.com/oauth2/v3/userinfo", headers={"Authorization": f"Bearer {request.token}"})
                data = res.json() if res.status_code == 200 else {}
                valid = (token_data.get("aud") == settings.GOOGLE_CLIENT_ID
                         and str(data.get("email_verified")).lower() == "true")
            else:
                data = {}; valid = False
            if valid:
                email = data.get("email")
                name = data.get("name") or data.get("given_name")
                picture = data.get("picture")
    except (httpx.HTTPError, ValueError):
        raise HTTPException(503, "Không thể xác thực Google lúc này.")
    if not email:
        raise HTTPException(401, "Không thể xác thực tài khoản Google.")

    clean_email = email.lower().strip()

    # 2. Tìm kiếm user theo email
    stmt = select(User).where(User.email == clean_email)
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()
    is_new_google_user = False

    if user:
        if not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Tài khoản của bạn đã bị vô hiệu hóa",
            )
        if not user.name and name:
            user.name = name
            await db.commit()
            await db.refresh(user)
    else:
        # 3. Tự động tạo user mới cho tài khoản Google
        random_pwd = secrets.token_urlsafe(24)
        user = User(
            email=clean_email,
            name=name or clean_email.split("@")[0],
            hashed_password=get_password_hash(random_pwd),
            status="active",
            role="user",
            tokens=1000000,
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        is_new_google_user = True

    # 3b. Lưu hoặc cập nhật avatar vào UserProfile
    user_avatar = None
    try:
        stmt_prof = select(UserProfile).where(UserProfile.user_id == user.id)
        prof_res = await db.execute(stmt_prof)
        profile = prof_res.scalar_one_or_none()
        if profile:
            if picture and not profile.avatar_url:
                profile.avatar_url = picture
                await db.commit()
            user_avatar = profile.avatar_url or picture
        else:
            profile = UserProfile(
                user_id=user.id,
                full_name=user.name,
                avatar_url=picture,
            )
            db.add(profile)
            await db.commit()
            user_avatar = picture
    except Exception:
        pass

    # 4. Sinh access token và refresh token
    access_token = create_access_token(user.id)
    refresh_token = create_refresh_token(user.id)

    client_ip = extract_client_ip(http_request)
    await record_user_activity(
        db=db,
        user=user,
        ip=client_ip,
        path=http_request.url.path,
        user_agent=http_request.headers.get("user-agent"),
        force_db=True,
        is_login=True,
    )
    try:
        from app.services.activity_logger import log_activity
        await log_activity(
            db=db,
            action=(
                f"Đăng ký qua Google: {user.name or user.email}"
                if is_new_google_user
                else f"Đăng nhập qua Google: {user.name or user.email}"
            ),
            user_id=user.id,
            entity_type="Người dùng",
            entity_id=str(user.id),
            ip_address=client_ip,
            user_agent=http_request.headers.get("user-agent"),
            create_notification=is_new_google_user,
            notification_title="Người dùng mới đăng ký (Google)" if is_new_google_user else None,
            notification_body=f"Kỹ sư điện {user.name or user.email} vừa tham gia qua Google" if is_new_google_user else None,
            notification_type="new-user" if is_new_google_user else "info",
            notification_link="/admin/user/list",
        )
    except Exception as e:
        logger.warning(f"Lỗi log Google auth: {e}")

    return {
        "token": access_token,
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "avatar_url": user_avatar,
    }
