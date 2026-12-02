from typing import Optional
from fastapi import APIRouter, HTTPException, Query, Depends
from pydantic import BaseModel
from backend.src.config.database import get_db_connection
from backend.src.middlewares.auth_middleware import get_current_user
from backend.src.modules.auth.router import hash_password, verify_password

router = APIRouter(prefix="/api/user", tags=["User"])

MIN_PASSWORD_LENGTH = 6

MEMBER_TIERS = [
    {
        "level": 0,
        "code": "dong",
        "rank": "Đồng",
        "icon": "🥉",
        "min_spent": 0,
        "badge_class": "bg-amber-50 text-amber-700 border-amber-200",
        "perks": "Tặng gói voucher khởi đầu giảm 15K phí ship & 50K sản phẩm",
    },
    {
        "level": 1,
        "code": "bac",
        "rank": "Bạc",
        "icon": "🥈",
        "min_spent": 2_000_000,
        "badge_class": "bg-slate-100 text-slate-700 border-slate-300",
        "perks": "Miễn phí ship 30K, giảm 80K & voucher giảm 10% sản phẩm",
    },
    {
        "level": 2,
        "code": "vang",
        "rank": "Vàng",
        "icon": "🥇",
        "min_spent": 10_000_000,
        "badge_class": "bg-yellow-50 text-yellow-700 border-yellow-300",
        "perks": "Hỗ trợ 50K ship hỏa tốc, giảm 150K & voucher 15% tối đa 250K",
    },
    {
        "level": 3,
        "code": "kim_cuong",
        "rank": "Kim Cương",
        "icon": "💎",
        "min_spent": 30_000_000,
        "badge_class": "bg-cyan-50 text-cyan-700 border-cyan-300",
        "perks": "Đặc quyền VIP: Miễn 60K mọi phí ship, giảm 300K & voucher 20% tối đa 500K",
    },
]

TIER_VOUCHER_PACKAGES = [
    {
        "level": 0,
        "tier_code": "dong",
        "tier_name": "Đồng",
        "icon": "🥉",
        "min_spent": 0,
        "vouchers": [
            {"code": "SHIP15K", "type": "shipping", "label": "Giảm 15K phí ship", "desc": "Áp dụng cho mọi đơn hàng"},
            {"code": "JML50K", "type": "product", "label": "Giảm 50K sản phẩm", "desc": "Đơn tối thiểu 100.000 ₫"},
        ],
    },
    {
        "level": 1,
        "tier_code": "bac",
        "tier_name": "Bạc",
        "icon": "🥈",
        "min_spent": 2_000_000,
        "vouchers": [
            {"code": "FREESHIP", "type": "shipping", "label": "Freeship 30K", "desc": "Miễn 100% phí vận chuyển tiêu chuẩn"},
            {"code": "BAC80K", "type": "product", "label": "Giảm 80K Hạng Bạc", "desc": "Đơn tối thiểu 300.000 ₫"},
            {"code": "GIAM10", "type": "product", "label": "Giảm 10% (tối đa 100K)", "desc": "Áp dụng mọi sản phẩm"},
        ],
    },
    {
        "level": 2,
        "tier_code": "vang",
        "tier_name": "Vàng",
        "icon": "🥇",
        "min_spent": 10_000_000,
        "vouchers": [
            {"code": "SHIP50K", "type": "shipping", "label": "Giảm 50K Ship Hỏa Tốc", "desc": "Miễn phí cả giao nhanh & hỏa tốc"},
            {"code": "VANG150K", "type": "product", "label": "Giảm 150K Hạng Vàng", "desc": "Đơn tối thiểu 500.000 ₫"},
            {"code": "VANG15", "type": "product", "label": "Giảm 15% (tối đa 250K)", "desc": "Đơn tối thiểu 500.000 ₫"},
        ],
    },
    {
        "level": 3,
        "tier_code": "kim_cuong",
        "tier_name": "Kim Cương",
        "icon": "💎",
        "min_spent": 30_000_000,
        "vouchers": [
            {"code": "SHIPVIP", "type": "shipping", "label": "Giảm 60K VIP Freeship", "desc": "Miễn phí mọi hình thức vận chuyển"},
            {"code": "KIMCUONG300K", "type": "product", "label": "Giảm 300K Kim Cương", "desc": "Đơn tối thiểu 1.000.000 ₫"},
            {"code": "KIMCUONG20", "type": "product", "label": "Giảm 20% (tối đa 500K)", "desc": "Đơn tối thiểu 1.000.000 ₫"},
        ],
    },
]


def resolve_tier_by_spent(total_spent: int) -> dict:
    """Xác định hạng thành viên Đồng / Bạc / Vàng / Kim Cương dựa trên tổng tiền đã mua."""
    spent = max(0, int(total_spent or 0))
    current = MEMBER_TIERS[0]
    for t in MEMBER_TIERS:
        if spent >= t["min_spent"]:
            current = t
    return current


def compute_user_membership(cursor, user_id: Optional[int], phone: Optional[str], sync_db: bool = True) -> dict:
    """Tính tổng tiền đã mua thực tế (không tính đơn hủy), phân hạng và trả về gói voucher theo hạng."""
    clauses = []
    params = []
    if user_id:
        clauses.append("user_id = ?")
        params.append(int(user_id))
    clean_phone = (phone or "").strip()
    if clean_phone:
        clauses.append("buyer_phone = ?")
        params.append(clean_phone)

    total_spent = 0
    orders_count = 0
    if clauses:
        where_owner = "(" + " OR ".join(clauses) + ")"
        cursor.execute(
            f"""
            SELECT COUNT(*) AS cnt,
                   COALESCE(SUM(CASE WHEN LOWER(status) != 'cancelled' THEN numeric_total ELSE 0 END), 0) AS spent
            FROM orders
            WHERE {where_owner};
            """,
            tuple(params),
        )
        stat = cursor.fetchone()
        if stat:
            orders_count = int(stat.get("cnt") or 0) if isinstance(stat, dict) else int(stat[0] or 0)
            total_spent = int(stat.get("spent") or 0) if isinstance(stat, dict) else int(stat[1] or 0)

    curr_tier = resolve_tier_by_spent(total_spent)
    curr_level = curr_tier["level"]
    next_tier = MEMBER_TIERS[curr_level + 1] if (curr_level + 1) < len(MEMBER_TIERS) else None

    if next_tier:
        span = max(1, next_tier["min_spent"] - curr_tier["min_spent"])
        gained = max(0, total_spent - curr_tier["min_spent"])
        progress_pct = min(100, round((gained / span) * 100, 1))
        amount_to_next = max(0, next_tier["min_spent"] - total_spent)
    else:
        progress_pct = 100.0
        amount_to_next = 0

    spent_formatted = f"{total_spent:,} ₫".replace(",", ".")

    if sync_db and clean_phone:
        try:
            cursor.execute(
                """
                UPDATE customers
                SET `rank` = ?, rank_badge = ?, orders_count = ?, total_spent = ?
                WHERE phone = ?;
                """,
                (curr_tier["rank"], curr_tier["badge_class"], orders_count, spent_formatted, clean_phone),
            )
        except Exception:
            pass

    packages = []
    for pkg in TIER_VOUCHER_PACKAGES:
        packages.append({
            **pkg,
            "unlocked": curr_level >= pkg["level"],
        })

    return {
        "rank": curr_tier["rank"],
        "tier_code": curr_tier["code"],
        "tier_level": curr_level,
        "icon": curr_tier["icon"],
        "perks": curr_tier["perks"],
        "total_spent": total_spent,
        "total_spent_formatted": spent_formatted,
        "orders_count": orders_count,
        "next_rank": next_tier["rank"] if next_tier else None,
        "next_icon": next_tier["icon"] if next_tier else None,
        "next_threshold": next_tier["min_spent"] if next_tier else None,
        "amount_to_next": amount_to_next,
        "progress_percent": progress_pct,
        "tiers": MEMBER_TIERS,
        "voucher_packages": packages,
    }


class AddressUpdateRequest(BaseModel):
    phone: str
    address: str


class ProfileUpdateRequest(BaseModel):
    full_name: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    address: Optional[str] = None


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str


def _profile_dict(row, membership: Optional[dict] = None) -> dict:
    """Trả về thông tin hồ sơ công khai kèm phân hạng thành viên và gói voucher (không bao gồm mật khẩu)."""
    data = {
        "id": row["id"],
        "username": row["username"],
        "role": row["role"],
        "full_name": row["full_name"],
        "phone": row["phone"],
        "email": row["email"] or "",
        "address": row["address"] or "",
        "shop_key": row["shop_key"] or "",
        "shop_name": row["shop_name"] or "",
        "cust_key": row["cust_key"] or "",
        "created_at": row["created_at"],
    }
    if membership:
        data["rank"] = membership["rank"]
        data["total_spent"] = membership["total_spent"]
        data["total_spent_formatted"] = membership["total_spent_formatted"]
        data["orders_count"] = membership["orders_count"]
        data["membership"] = membership
    return data


def _get_user_row(cursor, current_user: dict):
    user_id = current_user.get("user_id") or current_user.get("sub")
    try:
        user_id = int(user_id)
    except (TypeError, ValueError):
        raise HTTPException(status_code=401, detail="Token xác thực không hợp lệ!")
    cursor.execute("SELECT * FROM users WHERE id = ?;", (user_id,))
    row = cursor.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Không tìm thấy tài khoản!")
    return row


@router.get("/me")
def get_my_profile(current_user: dict = Depends(get_current_user)):
    """Xem hồ sơ cá nhân kèm phân hạng thành viên & gói voucher của tài khoản đang đăng nhập."""
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        row = _get_user_row(cursor, current_user)
        membership = compute_user_membership(cursor, row["id"], row["phone"], sync_db=True)
        conn.commit()
        return {"user": _profile_dict(row, membership)}
    finally:
        conn.close()


@router.get("/membership")
def get_my_membership(current_user: dict = Depends(get_current_user)):
    """Lấy chi tiết hạng thành viên (Đồng/Bạc/Vàng/Kim Cương) và các gói voucher theo hạng."""
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        row = _get_user_row(cursor, current_user)
        membership = compute_user_membership(cursor, row["id"], row["phone"], sync_db=True)
        conn.commit()
        return {"success": True, "membership": membership}
    finally:
        conn.close()


@router.put("/me")
def update_my_profile(payload: ProfileUpdateRequest, current_user: dict = Depends(get_current_user)):
    """Sửa thông tin cá nhân (họ tên, SĐT, email, địa chỉ). Kiểm tra trùng SĐT/email."""
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        row = _get_user_row(cursor, current_user)
        old_phone = row["phone"]

        full_name = payload.full_name.strip() if payload.full_name is not None else row["full_name"]
        phone = payload.phone.strip() if payload.phone is not None else row["phone"]
        email = payload.email.strip() if payload.email is not None else (row["email"] or "")
        address = payload.address.strip() if payload.address is not None else (row["address"] or "")

        if not full_name:
            raise HTTPException(status_code=400, detail="Họ tên không được để trống!")
        if not phone:
            raise HTTPException(status_code=400, detail="Số điện thoại không được để trống!")

        cursor.execute("SELECT id FROM users WHERE phone = ? AND id != ?;", (phone, row["id"]))
        if cursor.fetchone():
            raise HTTPException(status_code=400, detail="Số điện thoại đã được sử dụng bởi tài khoản khác!")

        if email:
            cursor.execute("SELECT id FROM users WHERE email = ? AND id != ?;", (email, row["id"]))
            if cursor.fetchone():
                raise HTTPException(status_code=400, detail="Email đã được sử dụng bởi tài khoản khác!")

        cursor.execute("""
            UPDATE users SET full_name = ?, phone = ?, email = ?, address = ?
            WHERE id = ?;
        """, (full_name, phone, email or None, address, row["id"]))  # email rong = NULL (UNIQUE uq_users_email)

        # Đồng bộ bảng customers (liên kết theo số điện thoại)
        cursor.execute("""
            UPDATE customers SET name = ?, phone = ?, email = ?, address = ?
            WHERE phone = ?;
        """, (full_name, phone, email, address, old_phone))
        conn.commit()

        cursor.execute("SELECT * FROM users WHERE id = ?;", (row["id"],))
        updated_row = cursor.fetchone()
        membership = compute_user_membership(cursor, updated_row["id"], updated_row["phone"], sync_db=True)
        conn.commit()
        return {"message": "Cập nhật hồ sơ thành công!", "user": _profile_dict(updated_row, membership)}
    finally:
        conn.close()


@router.put("/change-password")
def change_password(payload: ChangePasswordRequest, current_user: dict = Depends(get_current_user)):
    """Đổi mật khẩu: kiểm tra mật khẩu cũ (401 nếu sai), băm mật khẩu mới bằng bcrypt."""
    old_pwd = payload.old_password.strip()
    new_pwd = payload.new_password.strip()

    if len(new_pwd) < MIN_PASSWORD_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"Mật khẩu mới phải có ít nhất {MIN_PASSWORD_LENGTH} ký tự!"
        )
    if new_pwd == old_pwd:
        raise HTTPException(status_code=400, detail="Mật khẩu mới phải khác mật khẩu cũ!")

    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        row = _get_user_row(cursor, current_user)
        stored = row["password"] or ""

        if stored.startswith("$2b$") or stored.startswith("$2a$"):
            valid = verify_password(old_pwd, stored)
        else:
            valid = (old_pwd == stored)  # tương thích tài khoản cũ lưu plain text

        if not valid:
            raise HTTPException(status_code=401, detail="Mật khẩu cũ không chính xác!")

        cursor.execute("UPDATE users SET password = ? WHERE id = ?;", (hash_password(new_pwd), row["id"]))
        conn.commit()
        return {"message": "Đổi mật khẩu thành công!"}
    finally:
        conn.close()

@router.get("/profile")
def get_user_profile(phone: str = Query("")):
    """Lấy thông tin cá nhân và địa chỉ giao hàng của khách hàng."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM customers WHERE phone = ?;", (phone.strip(),))
    cust = cursor.fetchone()
    conn.close()

    if not cust:
        raise HTTPException(status_code=404, detail="Không tìm thấy thông tin khách hàng!")

    return {"customer": dict(cust)}

@router.put("/address")
def update_user_address(payload: AddressUpdateRequest):
    """Cập nhật địa chỉ nhận hàng của người dùng."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
        UPDATE customers
        SET address = ?
        WHERE phone = ?;
    """, (payload.address.strip(), payload.phone.strip()))
    cursor.execute("""
        UPDATE users
        SET address = ?
        WHERE phone = ?;
    """, (payload.address.strip(), payload.phone.strip()))
    conn.commit()
    conn.close()

    return {"message": "Cập nhật địa chỉ nhận hàng thành công!", "address": payload.address}
