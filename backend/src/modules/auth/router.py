import random
import uuid
import bcrypt
import pymysql
from datetime import datetime
from fastapi import APIRouter, HTTPException, Depends
from backend.src.config.database import get_db_connection
from backend.src.config.settings import is_production
from backend.schemas import LoginRequest, RegisterRequest
from backend.src.middlewares.auth_middleware import create_access_token, get_current_user

router = APIRouter(prefix="/api/auth", tags=["Auth"])

DEFAULT_AVATAR = "https://images.unsplash.com/photo-1535713875002-d1d0cf377fde?auto=format&fit=crop&w=80&h=80&q=80"


# ==============================================================================
# HÀM TIỆN ÍCH: HASH & KIỂM TRA MẬT KHẨU (BCRYPT)
# ==============================================================================
def hash_password(plain_password: str) -> str:
    """Băm mật khẩu bằng bcrypt với salt tự động."""
    pwd_bytes = plain_password.encode("utf-8")
    hashed = bcrypt.hashpw(pwd_bytes, bcrypt.gensalt())
    return hashed.decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """So sánh mật khẩu người dùng nhập với mật khẩu đã băm trong DB."""
    pwd_bytes = plain_password.encode("utf-8")
    hashed_bytes = hashed_password.encode("utf-8")
    return bcrypt.checkpw(pwd_bytes, hashed_bytes)


# ==============================================================================
# API ĐĂNG NHẬP (LOGIN) — Cấp JWT, trả 401 khi sai thông tin
# ==============================================================================
@router.post("/login")
def auth_login(payload: LoginRequest):
    """Đăng nhập đa vai trò: Khách hàng (Buyer), Chủ Shop (Seller), Quản trị viên (Admin).
    Xác thực bằng mật khẩu đã băm (bcrypt), cấp JWT Access Token.
    Trả lỗi 401 khi sai tài khoản hoặc mật khẩu.
    """
    conn = get_db_connection()
    cursor = conn.cursor()

    # Kiểm tra nghiêm ngặt: KHÔNG cho phép dấu cách thừa đầu/cuối/giữa ở cả tài khoản và mật khẩu
    raw_identifier = payload.username
    raw_password = payload.password

    if not raw_identifier or not raw_password or any(ch.isspace() for ch in raw_identifier) or any(ch.isspace() for ch in raw_password):
        conn.close()
        raise HTTPException(
            status_code=401,
            detail="Tài khoản, email, số điện thoại hoặc mật khẩu không chính xác!"
        )

    cursor.execute("""
        SELECT * FROM users
        WHERE username = ?
           OR phone = ?
           OR (email IS NOT NULL AND email != '' AND LOWER(email) = LOWER(?));
    """, (raw_identifier, raw_identifier, raw_identifier))
    candidates = cursor.fetchall()

    # So khớp chính xác từng ký tự trong Python (tránh MySQL collation ai_ci bỏ qua dấu/hoa-thường/khoảng trắng)
    user_row = None
    for cand in candidates:
        db_user = cand.get("username") or ""
        db_phone = cand.get("phone") or ""
        db_email = cand.get("email") or ""
        if raw_identifier == db_user or raw_identifier == db_phone or (db_email and raw_identifier.lower() == db_email.lower() and "@" in raw_identifier):
            user_row = cand
            break

    if not user_row:
        conn.close()
        raise HTTPException(
            status_code=401,
            detail="Tài khoản, email, số điện thoại hoặc mật khẩu không chính xác!"
        )

    # Kiểm tra mật khẩu chính xác đến từng ký tự (KHÔNG .strip() mật khẩu)
    stored_password = user_row["password"]
    password_valid = False

    if stored_password.startswith(("$2b$", "$2a$", "$2y$")):
        password_valid = verify_password(raw_password, stored_password)
    elif not is_production():
        password_valid = (raw_password == stored_password)
    else:
        password_valid = False

    if not password_valid:
        conn.close()
        raise HTTPException(
            status_code=401,
            detail="Tài khoản, email, số điện thoại hoặc mật khẩu không chính xác!"
        )

    # Tính hạng thành viên (Đồng / Bạc / Vàng / Kim Cương) dựa trên tổng tiền đã mua thực tế
    cust_rank = "Đồng"
    total_spent = 0
    try:
        from backend.src.modules.user.router import compute_user_membership
        mem = compute_user_membership(cursor, user_row["id"], user_row["phone"], sync_db=True)
        conn.commit()
        cust_rank = mem["rank"]
        total_spent = mem["total_spent"]
    except Exception:
        if user_row["phone"]:
            cursor.execute("SELECT `rank` FROM customers WHERE phone = ?;", (user_row["phone"],))
            c_row = cursor.fetchone()
            if c_row and c_row["rank"]:
                cust_rank = c_row["rank"]

    conn.close()

    # Tạo JWT Access Token chứa vai trò và thông tin định danh
    access_token = create_access_token({
        "sub": str(user_row["id"]),
        "user_id": user_row["id"],
        "username": user_row["username"],
        "role": user_row["role"],
        "email": user_row["email"] or "",
        "full_name": user_row["full_name"],
    })

    return {
        "message": "Đăng nhập thành công!",
        "access_token": access_token,
        "token_type": "bearer",
        "user": {
            "id": user_row["id"],
            "username": user_row["username"],
            "role": user_row["role"],
            "full_name": user_row["full_name"],
            "phone": user_row["phone"],
            "email": user_row["email"],
            "address": user_row["address"] or "",
            "shop_key": user_row["shop_key"] or "",
            "shop_name": user_row["shop_name"] or "",
            "cust_key": user_row["cust_key"] or "",
            "rank": cust_rank,
            "total_spent": total_spent,
        }
    }


# ==============================================================================
# API ĐĂNG KÝ (REGISTER) — Kiểm tra trùng email, hash mật khẩu
# ==============================================================================
@router.post("/register")
def auth_register(payload: RegisterRequest):
    """Đăng ký tài khoản người mua hoặc người bán mới.
    - Kiểm tra trùng email, username, phone trước khi tạo tài khoản.
    - Mật khẩu được băm bằng bcrypt trước khi lưu vào database.
    - Tự động cấp JWT Access Token sau khi đăng ký thành công.
    """
    if is_production() and payload.role == "admin":
        raise HTTPException(
            status_code=403,
            detail="Không được phép tự đăng ký tài khoản Quản trị viên trên môi trường vận hành!",
        )

    conn = get_db_connection()
    cursor = conn.cursor()

    # Kiểm tra trùng username hoặc phone
    cursor.execute(
        "SELECT id FROM users WHERE username = ? OR phone = ?;",
        (payload.username.strip(), payload.phone.strip())
    )
    if cursor.fetchone():
        conn.close()
        raise HTTPException(
            status_code=400,
            detail="Tên đăng nhập hoặc số điện thoại đã tồn tại trên hệ thống!"
        )

    # Kiểm tra trùng email (nếu email được cung cấp)
    if payload.email and payload.email.strip():
        cursor.execute(
            "SELECT id FROM users WHERE email = ? AND email != '';",
            (payload.email.strip(),)
        )
        if cursor.fetchone():
            conn.close()
            raise HTTPException(
                status_code=400,
                detail="Email đã được sử dụng bởi tài khoản khác!"
            )

    # Băm mật khẩu trước khi lưu vào database
    hashed_pwd = hash_password(payload.password.strip())

    now_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    date_only = datetime.now().strftime("%d/%m/%Y")
    cust_key = f"CUST-{uuid.uuid4().hex[:8].upper()}"

    try:
        # Email rỗng được lưu là NULL để không vi phạm ràng buộc UNIQUE (uq_users_email)
        cursor.execute("""
            INSERT INTO users (username, password, role, full_name, phone, email, address, cust_key, created_at)
            VALUES (?, ?, ?, ?, ?, ?, '', ?, ?);
        """, (
            payload.username.strip(),
            hashed_pwd,
            payload.role,
            payload.full_name.strip(),
            payload.phone.strip(),
            payload.email.strip() or None,
            cust_key,
            now_str,
        ))
        new_user_id = cursor.lastrowid

        cursor.execute("""
            INSERT INTO customers (cust_key, id_display, name, phone, email, avatar, `rank`, rank_badge, joined, orders_count, total_spent, status, status_badge, address, is_banned)
            VALUES (?, ?, ?, ?, ?, ?, 'Đồng', 'bg-neutral-100 text-neutral-600 border-neutral-200', ?, 0, '0 ₫', 'Hoạt động', 'bg-emerald-50 text-emerald-600', '', 0);
        """, (cust_key, f"#{cust_key}", payload.full_name.strip(), payload.phone.strip(), payload.email.strip(), DEFAULT_AVATAR, date_only))

        conn.commit()
    except pymysql.err.IntegrityError:
        # Hai request đăng ký đồng thời có thể lọt qua bước kiểm tra ở trên:
        # ràng buộc UNIQUE của database là chốt chặn cuối cùng.
        conn.rollback()
        raise HTTPException(
            status_code=400,
            detail="Tên đăng nhập, số điện thoại hoặc email đã tồn tại trên hệ thống!"
        )
    finally:
        conn.close()

    # Tạo JWT Token cho người dùng mới đăng ký
    access_token = create_access_token({
        "sub": str(new_user_id),
        "user_id": new_user_id,
        "username": payload.username.strip(),
        "role": payload.role,
        "email": payload.email.strip(),
        "full_name": payload.full_name.strip(),
    })

    return {
        "message": "Đăng ký tài khoản thành công!",
        "username": payload.username,
        "access_token": access_token,
        "token_type": "bearer",
        "user": {
            "id": new_user_id,
            "username": payload.username.strip(),
            "role": payload.role,
            "full_name": payload.full_name.strip(),
            "phone": payload.phone.strip(),
            "email": payload.email.strip(),
            "address": "",
            "shop_key": "",
            "shop_name": "",
            "cust_key": cust_key,
            "rank": "Đồng",
        },
    }


# ==============================================================================
# API LẤY THÔNG TIN TÀI KHOẢN HIỆN TẠI (PROFILE)
# ==============================================================================
@router.get("/me")
def get_current_user_profile(current_user: dict = Depends(get_current_user)):
    """Lấy thông tin tài khoản hiện tại từ JWT Token xác thực."""
    return {"user": current_user}
