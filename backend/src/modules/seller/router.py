import base64
import json
import os
import random
import re
import uuid
from datetime import datetime
from fastapi import APIRouter, Query, HTTPException, Request
from pydantic import BaseModel
from backend.src.config.database import get_db_connection
from backend.schemas import ProductCreate, ShopUpdateRequest, OrderStatusUpdate, MallApplicationCreate

router = APIRouter(tags=["Seller"])


class SellerMediaUpload(BaseModel):
    filename: str = "media.jpg"
    data_url: str


@router.post("/api/seller/upload-media")
def upload_seller_media(payload: SellerMediaUpload, request: Request):
    """Lưu file ảnh hoặc video sản phẩm do Chủ Shop chọn từ máy tính vào thư mục uploads/products/ và trả về URL tĩnh."""
    raw = (payload.data_url or "").strip()
    match = re.match(r"^data:([a-zA-Z0-9/+.-]+);base64,(.+)$", raw, re.DOTALL)
    if not match:
        raise HTTPException(status_code=400, detail="Định dạng tệp tải lên không hợp lệ!")

    mime_type, b64_data = match.group(1).lower(), match.group(2)
    allowed_exts = {
        "image/jpeg": ".jpg",
        "image/jpg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp",
        "image/gif": ".gif",
        "video/mp4": ".mp4",
        "video/webm": ".webm",
        "video/quicktime": ".mov",
    }
    ext = allowed_exts.get(mime_type)
    if not ext:
        _, orig_ext = os.path.splitext(payload.filename or "")
        ext = orig_ext.lower() if orig_ext.lower() in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".mp4", ".webm", ".mov") else ".jpg"

    try:
        file_bytes = base64.b64decode(b64_data)
    except Exception:
        raise HTTPException(status_code=400, detail="Không thể giải mã dữ liệu tệp tải lên!")

    if len(file_bytes) > 25 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Dung lượng tệp vượt quá giới hạn 25MB!")

    upload_dir = os.path.join("uploads", "products")
    os.makedirs(upload_dir, exist_ok=True)
    safe_name = f"{uuid.uuid4().hex}{ext}"
    file_path = os.path.join(upload_dir, safe_name)
    with open(file_path, "wb") as f:
        f.write(file_bytes)

    base_url = str(request.base_url).rstrip("/")
    return {
        "url": f"{base_url}/uploads/products/{safe_name}",
        "filename": safe_name,
        "mime_type": mime_type,
    }


def _format_vnd(val: int) -> str:
    return f"{int(val or 0):,} ₫".replace(",", ".")


def _ensure_seller_upgrade_schema(cursor):
    """Đảm bảo bảng mall_applications và cột products.video_url đã tồn tại trên MySQL."""
    try:
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS mall_applications (
                id INT AUTO_INCREMENT PRIMARY KEY,
                shop_key VARCHAR(64) NOT NULL,
                shop_name VARCHAR(255) NOT NULL,
                tax_code VARCHAR(100) DEFAULT '',
                business_license VARCHAR(500) DEFAULT '',
                brand_cert VARCHAR(500) DEFAULT '',
                note TEXT,
                auto_submitted TINYINT(1) DEFAULT 1,
                status VARCHAR(32) DEFAULT 'pending',
                created_at VARCHAR(64) DEFAULT '',
                updated_at VARCHAR(64) DEFAULT '',
                UNIQUE KEY uq_mall_shop_key (shop_key)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
        """)
    except Exception:
        pass
    try:
        cursor.execute("SHOW COLUMNS FROM products LIKE 'video_url';")
        if not cursor.fetchone():
            cursor.execute("ALTER TABLE products ADD COLUMN video_url TEXT NULL;")
    except Exception:
        pass


def _auto_evaluate_shop_tier(cursor, shop: dict, valid_orders_count: int, total_gmv: int) -> dict:
    """
    Quy tắc xét duyệt hạng gian hàng tự động:
    - Từ Shop (TIÊU CHUẨN) -> Shop Yêu Thích (YÊU THÍCH+): Hệ thống tự động duyệt khi đạt >= 3 đơn hợp lệ hoặc GMV >= 5.000.000 ₫.
    - Lên Shop Mall (JML MALL): Hệ thống tự động nộp hồ sơ đăng ký vào hàng đợi KYC của Admin khi đạt >= 5 đơn hợp lệ hoặc GMV >= 20.000.000 ₫.
    """
    current_badge = (shop.get("badge") or "TIÊU CHUẨN").strip()
    upper_badge = current_badge.upper()
    shop_key = shop["shop_key"]
    shop_name = shop["name"]
    now_str = datetime.now().strftime("%d/%m/%Y %H:%M")

    # 1. Tự động duyệt từ Shop thường lên Shop Yêu Thích
    if "MALL" not in upper_badge and "YÊU THÍCH" not in upper_badge:
        if valid_orders_count >= 3 or total_gmv >= 5_000_000:
            new_badge = "YÊU THÍCH+"
            new_badge_class = "bg-orange-500 text-white"
            cursor.execute(
                "UPDATE shops SET badge = ?, badge_class = ? WHERE shop_key = ?;",
                (new_badge, new_badge_class, shop_key),
            )
            shop["badge"] = new_badge
            shop["badge_class"] = new_badge_class
            upper_badge = new_badge.upper()

    # Kiểm tra hồ sơ đăng ký JML Mall hiện có
    cursor.execute("SELECT * FROM mall_applications WHERE shop_key = ?;", (shop_key,))
    mall_app = cursor.fetchone()

    # 2. Lên Shop Mall: Hệ thống tự động nộp hồ sơ đăng ký nếu đủ điều kiện và chưa nộp
    if "MALL" not in upper_badge and not mall_app:
        if valid_orders_count >= 5 or total_gmv >= 20_000_000:
            auto_tax = f"MST-{shop_key.upper()}-AUTO"
            auto_license = f"GPKD điện tử - {shop_name} (Hệ thống tự động trích xuất)"
            auto_cert = f"Chứng nhận phân phối chính hãng - {shop_name}"
            auto_note = (
                f"Hệ thống tự động nộp hồ sơ đăng ký JML Mall do gian hàng đạt "
                f"{valid_orders_count} đơn hợp lệ & doanh thu {_format_vnd(total_gmv)}."
            )
            cursor.execute("""
                INSERT INTO mall_applications (shop_key, shop_name, tax_code, business_license, brand_cert, note, auto_submitted, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 1, 'pending', ?, ?);
            """, (shop_key, shop_name, auto_tax, auto_license, auto_cert, auto_note, now_str, now_str))
            cursor.execute("SELECT * FROM mall_applications WHERE shop_key = ?;", (shop_key,))
            mall_app = cursor.fetchone()

    return {
        "badge": shop.get("badge") or "TIÊU CHUẨN",
        "badge_class": shop.get("badge_class") or "bg-neutral-200 text-neutral-700",
        "mall_application": {
            "id": mall_app["id"],
            "status": mall_app["status"],
            "tax_code": mall_app.get("tax_code") or "",
            "business_license": mall_app.get("business_license") or "",
            "brand_cert": mall_app.get("brand_cert") or "",
            "note": mall_app.get("note") or "",
            "auto_submitted": bool(mall_app.get("auto_submitted")),
            "created_at": mall_app.get("created_at") or "",
        } if mall_app else None,
        "valid_orders_count": valid_orders_count,
        "total_gmv": total_gmv,
        "favorite_threshold_orders": 3,
        "favorite_threshold_gmv": 5_000_000,
        "mall_threshold_orders": 5,
        "mall_threshold_gmv": 20_000_000,
    }

@router.get("/api/seller/dashboard")
def get_seller_dashboard(shop_key: str = Query(""), shop_name: str = Query("")):
    """Lấy toàn bộ dữ liệu Tổng quan, Sản phẩm, Đơn hàng, Ví tiền của một Cửa hàng (Chủ Shop)."""
    conn = get_db_connection()
    cursor = conn.cursor()

    shop_row = None
    if shop_key:
        cursor.execute("SELECT * FROM shops WHERE shop_key = ?;", (shop_key,))
        shop_row = cursor.fetchone()
    if not shop_row and shop_name:
        cursor.execute("SELECT * FROM shops WHERE name = ?;", (shop_name,))
        shop_row = cursor.fetchone()

    if not shop_row:
        conn.close()
        return {
            "shop": None,
            "metrics": {
                "total_gmv": 0,
                "total_net": 0,
                "total_fee": 0,
                "total_orders": 0,
                "total_products": 0,
                "escrow_balance": 0,
                "available_balance": 0
            },
            "products": [],
            "orders": []
        }

    actual_name = shop_row["name"]
    actual_key = shop_row["shop_key"]
    _ensure_seller_upgrade_schema(cursor)

    # 1. Sản phẩm của Shop (pre-aggregate order_items 1 lần để đồng bộ và nhanh)
    cursor.execute("""
        SELECT oi.name AS item_name, COALESCE(SUM(CAST(oi.qty AS UNSIGNED)), 0) AS sold_qty
        FROM order_items oi
        JOIN orders o ON oi.order_key = o.order_key
        WHERE o.status != 'cancelled'
        GROUP BY oi.name;
    """)
    sold_map = {
        (row.get("item_name") or "").strip().lower(): int(row.get("sold_qty") or 0)
        for row in cursor.fetchall()
        if row.get("item_name")
    }

    cursor.execute("SELECT * FROM products WHERE shop_name LIKE ? ORDER BY id DESC;", (f"%{actual_name}%",))
    prod_rows = cursor.fetchall()
    products = []
    for p in prod_rows:
        imgs = json.loads(p["images_json"]) if p["images_json"] else []
        actual_sold_qty = sold_map.get((p.get("title") or "").strip().lower(), 0)
        sold_count = max(actual_sold_qty, int(p.get("sold") or 0))

        avail_stock = int(p["stock"]) if (p.get("stock") is not None) else int(p.get("total_stock") or 0)
        products.append({
            "id": p["id"],
            "title": p["title"],
            "category": p["category"],
            "price": p["price"],
            "original_price": p["original_price"],
            "discount": p["discount"],
            "stock": avail_stock,
            "total_stock": avail_stock,
            "sold": sold_count,
            "rating": p["rating"],
            "is_flash_sale": p["is_flash_sale"] == 1,
            "image": imgs[0] if imgs else "",
            "images_count": len(imgs),
            "video_url": p.get("video_url") or "",
            "status": p["status"],
            "is_locked": p.get("status") == "locked",
        })

    # 2. Đơn hàng của Shop
    cursor.execute("SELECT * FROM orders WHERE shop_name LIKE ? ORDER BY order_key DESC;", (f"%{actual_name}%",))
    ord_rows = cursor.fetchall()
    orders = []
    total_gmv = 0
    escrow_balance = 0
    available_balance = 0

    for o in ord_rows:
        cursor.execute("SELECT * FROM order_items WHERE order_key = ?;", (o["order_key"],))
        items_rows = cursor.fetchall()
        items = [
            {
                "name": it["name"],
                "variant": it["variant"],
                "price": it["price"],
                "qty": it["qty"],
                "subtotal": it["subtotal"]
            }
            for it in items_rows
        ]
        num_tot = int(o["numeric_total"] or 0)
        net_val = round(num_tot * 0.93)
        ord_status = (o.get("status") or "").lower()
        if ord_status != "cancelled":
            total_gmv += num_tot
            if ord_status in ("delivered", "released"):
                available_balance += net_val
            else:
                escrow_balance += net_val

        orders.append({
            "order_key": o["order_key"],
            "id_display": o["id_display"],
            "buyer_name": o["buyer_name"],
            "buyer_phone": o["buyer_phone"],
            "buyer_address": o["buyer_address"],
            "total": o["total"],
            "numeric_total": num_tot,
            "fee": o["fee"],
            "net": o["net"],
            "status": o["status"],
            "escrow_badge": o["escrow_badge"],
            "time_info": o["time_info"],
            "created_at": o["created_at"],
            "items": items
        })

    total_fee = round(total_gmv * 0.07)
    total_net = total_gmv - total_fee
    valid_orders_count = sum(1 for o in orders if (o.get("status") or "").lower() != "cancelled")

    tier_info = _auto_evaluate_shop_tier(cursor, shop_row, valid_orders_count, total_gmv)
    conn.commit()
    conn.close()

    return {
        "shop": {
            "shop_key": shop_row["shop_key"],
            "id_display": shop_row["id_display"],
            "name": shop_row["name"],
            "badge": tier_info["badge"],
            "badge_class": tier_info["badge_class"],
            "meta": shop_row["meta"],
            "rating": shop_row["rating"],
            "status": shop_row["status"],
            "mall_application": tier_info["mall_application"],
            "tier_progress": {
                "valid_orders_count": tier_info["valid_orders_count"],
                "total_gmv": tier_info["total_gmv"],
                "favorite_threshold_orders": tier_info["favorite_threshold_orders"],
                "favorite_threshold_gmv": tier_info["favorite_threshold_gmv"],
                "mall_threshold_orders": tier_info["mall_threshold_orders"],
                "mall_threshold_gmv": tier_info["mall_threshold_gmv"],
            },
        },
        "metrics": {
            "total_gmv": total_gmv,
            "total_net": total_net,
            "total_fee": total_fee,
            "total_orders": len(orders),
            "total_products": len(products),
            "escrow_balance": escrow_balance,
            "available_balance": available_balance
        },
        "products": products,
        "orders": orders
    }

@router.post("/api/seller/products")
def seller_submit_product(payload: ProductCreate):
    """Chủ Shop đăng sản phẩm mới: bắt buộc >= 5 ảnh; riêng Shop JML Mall bắt buộc thêm 1 video giới thiệu <= 30 giây."""
    orig_price = payload.original_price or int(payload.price * 1.2)
    discount_pct = max(1, round((1 - payload.price / max(orig_price, 1)) * 100))
    discount_str = f"-{discount_pct}%"

    # 1. Bắt buộc tối thiểu 5 ảnh sản phẩm
    raw_images = payload.images if payload.images is not None else ([payload.image] if payload.image else [])
    valid_images = [str(url).strip() for url in raw_images if str(url or "").strip()]
    if len(valid_images) < 5:
        raise HTTPException(
            status_code=400,
            detail=f"Sản phẩm mới bắt buộc phải có từ 5 ảnh trở lên! (Hiện tại mới có {len(valid_images)} ảnh)",
        )

    angle_defaults = ["Chính diện", "Góc nghiêng", "Cận cảnh", "Thực tế", "Chi tiết hộp"]
    angles = [angle_defaults[i] if i < len(angle_defaults) else f"Góc chụp {i + 1}" for i in range(len(valid_images))]

    conn = get_db_connection()
    cursor = conn.cursor()
    _ensure_seller_upgrade_schema(cursor)

    clean_shop_name = (payload.shop_name or "JML Official Store").strip()
    cursor.execute("SELECT shop_key, badge FROM shops WHERE name = ?;", (clean_shop_name,))
    shop_row = cursor.fetchone()
    if not shop_row:
        sh_key = f"SH-{random.randint(100, 999)}"
        words = [w[0].upper() for w in clean_shop_name.split() if w]
        initials = "".join(words[:2]) if words else "SH"
        cursor.execute("""
            INSERT INTO shops (shop_key, id_display, initials, name, badge, badge_class, meta, gmv, fee, product_count, rating, status)
            VALUES (?, ?, ?, ?, 'TIÊU CHUẨN', 'bg-neutral-200 text-neutral-700', ?, '0 ₫', '0 ₫', '1 sản phẩm', '★ 5.0 (Mới)', 'active');
        """, (sh_key, f"#{sh_key}", initials, clean_shop_name, f"Mã Shop: #{sh_key} • Đối tác trên Sàn"))
        shop_badge = "TIÊU CHUẨN"
    else:
        shop_badge = shop_row.get("badge") or "TIÊU CHUẨN"

    # 2. Riêng Shop JML Mall bắt buộc có thêm 1 video giới thiệu sản phẩm (<= 30 giây)
    clean_video_url = (payload.video_url or "").strip()
    is_mall_shop = "MALL" in shop_badge.upper()
    if is_mall_shop:
        if not clean_video_url:
            conn.close()
            raise HTTPException(
                status_code=400,
                detail="Gian hàng JML Mall bắt buộc phải có thêm 1 video giới thiệu sản phẩm 30 giây!",
            )
        if payload.video_duration is not None and (payload.video_duration <= 0 or payload.video_duration > 30.5):
            conn.close()
            raise HTTPException(
                status_code=400,
                detail=f"Video giới thiệu sản phẩm của Shop Mall phải có thời lượng tối đa 30 giây! (Hiện tại: {payload.video_duration:.1f}s)",
            )
    elif clean_video_url and payload.video_duration is not None and payload.video_duration > 30.5:
        conn.close()
        raise HTTPException(
            status_code=400,
            detail=f"Video giới thiệu sản phẩm không được vượt quá 30 giây! (Hiện tại: {payload.video_duration:.1f}s)",
        )

    stock_val = payload.stock if (payload.stock is not None and payload.stock >= 0) else 50
    cursor.execute("""
        INSERT INTO products (category, title, price, original_price, discount, rating, sold, total_stock, images_json, angles_json, exclusive, shop_name, is_flash_sale, status)
        VALUES (?, ?, ?, ?, ?, 5.0, 0, ?, ?, ?, 'Chính Hãng', ?, ?, 'approved');
    """, (
        payload.category,
        payload.title,
        payload.price,
        orig_price,
        discount_str,
        stock_val,
        json.dumps(valid_images),
        json.dumps(angles),
        clean_shop_name,
        1 if payload.is_flash_sale else 0
    ))
    new_id = cursor.lastrowid
    try:
        cursor.execute("UPDATE products SET stock = ? WHERE id = ?;", (stock_val, new_id))
    except Exception:
        pass
    if clean_video_url:
        try:
            cursor.execute("UPDATE products SET video_url = ? WHERE id = ?;", (clean_video_url, new_id))
        except Exception:
            pass
    conn.commit()
    conn.close()

    return {
        "message": f"Sản phẩm '{payload.title}' đã được đăng thành công lên sàn!",
        "product_id": new_id,
        "images_count": len(valid_images),
        "video_url": clean_video_url,
        "status": "approved"
    }


@router.put("/api/seller/products/{product_id}/toggle-lock")
def toggle_seller_product_lock(product_id: int):
    """Chủ Shop khóa hoặc mở khóa sản phẩm. Khi khóa (status='locked'), người mua sẽ nhận thông báo 'Sản phẩm đang tạm ngưng bán'."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT id, title, status FROM products WHERE id = ?;", (product_id,))
    prod = cursor.fetchone()
    if not prod:
        conn.close()
        raise HTTPException(status_code=404, detail="Không tìm thấy sản phẩm!")

    current_status = (prod.get("status") or "approved").lower()
    next_status = "approved" if current_status == "locked" else "locked"
    cursor.execute("UPDATE products SET status = ? WHERE id = ?;", (next_status, product_id))
    conn.commit()
    conn.close()

    action_text = "Đã khóa sản phẩm (tạm ngưng bán)" if next_status == "locked" else "Đã mở khóa sản phẩm (đang bán trở lại)"
    return {
        "message": f"{action_text}: {prod['title']}",
        "product_id": product_id,
        "status": next_status,
        "is_locked": next_status == "locked",
    }


@router.post("/api/seller/mall-application")
def submit_mall_application(payload: MallApplicationCreate):
    """Nộp hoặc cập nhật hồ sơ đăng ký nâng cấp lên gian hàng JML Mall (gửi vào hàng đợi KYC Admin)."""
    conn = get_db_connection()
    cursor = conn.cursor()
    _ensure_seller_upgrade_schema(cursor)

    cursor.execute("SELECT * FROM shops WHERE shop_key = ?;", (payload.shop_key,))
    shop = cursor.fetchone()
    if not shop:
        conn.close()
        raise HTTPException(status_code=404, detail="Không tìm thấy thông tin Cửa hàng!")

    if "MALL" in (shop.get("badge") or "").upper():
        conn.close()
        raise HTTPException(status_code=400, detail="Gian hàng này đã đạt hạng JML MALL!")

    now_str = datetime.now().strftime("%d/%m/%Y %H:%M")
    tax_code = (payload.tax_code or "").strip() or f"MST-{shop['shop_key'].upper()}"
    business_license = (payload.business_license or "").strip() or f"GPKD - {shop['name']}"
    brand_cert = (payload.brand_cert or "").strip() or f"Giấy ủy quyền thương hiệu - {shop['name']}"
    note = (payload.note or "").strip() or "Chủ Shop gửi hồ sơ xét duyệt lên JML Mall."

    cursor.execute("SELECT id FROM mall_applications WHERE shop_key = ?;", (payload.shop_key,))
    existing = cursor.fetchone()
    if existing:
        cursor.execute("""
            UPDATE mall_applications
            SET shop_name = ?, tax_code = ?, business_license = ?, brand_cert = ?, note = ?, status = 'pending', updated_at = ?
            WHERE shop_key = ?;
        """, (shop["name"], tax_code, business_license, brand_cert, note, now_str, payload.shop_key))
        app_id = existing["id"]
    else:
        cursor.execute("""
            INSERT INTO mall_applications (shop_key, shop_name, tax_code, business_license, brand_cert, note, auto_submitted, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, 0, 'pending', ?, ?);
        """, (shop["shop_key"], shop["name"], tax_code, business_license, brand_cert, note, now_str, now_str))
        app_id = cursor.lastrowid

    conn.commit()
    conn.close()
    return {
        "message": "Đã nộp hồ sơ đăng ký JML Mall thành công! Hệ thống đã chuyển hồ sơ tới Quản trị viên (Admin) xét duyệt.",
        "application_id": app_id,
        "status": "pending",
    }

@router.put("/api/seller/orders/{order_key}/status")
def update_seller_order_status(order_key: str, payload: OrderStatusUpdate):
    """Chủ Shop cập nhật tiến độ giao hàng và ghi lịch sử trạng thái."""
    clean_key = order_key.replace("#", "")
    new_status = str(payload.status).strip().lower()
    note = str(payload.note).strip()

    status_map = {
        "preparing": ("📦 Shop đang chuẩn bị đơn", "bg-amber-50 text-amber-600"),
        "shipping": ("🚚 Đang vận chuyển", "bg-blue-50 text-blue-600"),
        "delivered": ("✓ Đã nhận được hàng", "bg-emerald-50 text-emerald-600"),
        "released": ("✓ Đã giải ngân", "bg-emerald-50 text-emerald-600")
    }
    if new_status not in status_map:
        raise HTTPException(
            status_code=400,
            detail=f"Trạng thái không hợp lệ. Hỗ trợ: {', '.join(status_map.keys())}",
        )

    badge, badge_class = status_map[new_status]

    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT status FROM orders WHERE order_key = ?;", (clean_key,))
    order_row = cursor.fetchone()
    if not order_row:
        conn.close()
        raise HTTPException(status_code=404, detail="Không tìm thấy đơn hàng")

    old_status = order_row["status"]
    cursor.execute("""
        UPDATE orders
        SET status = ?,
            escrow_badge = ?,
            escrow_class = ?
        WHERE order_key = ?;
    """, (new_status, badge, badge_class, clean_key))

    cursor.execute("SHOW TABLES LIKE 'order_status_history';")
    if cursor.fetchone():
        cursor.execute("""
            INSERT INTO order_status_history (order_key, old_status, new_status, changed_by, note)
            VALUES (?, ?, ?, NULL, ?);
        """, (clean_key, old_status, new_status, note or "Người bán cập nhật trạng thái đơn hàng"))

    conn.commit()
    conn.close()

    return {
        "message": f"Cập nhật trạng thái đơn hàng #{clean_key} thành '{new_status}' thành công!",
        "order_key": clean_key,
        "old_status": old_status,
        "status": new_status,
        "badge": badge
    }

@router.put("/api/seller/profile")
def update_seller_profile(payload: ShopUpdateRequest):
    """Chủ Shop cập nhật thông tin cửa hàng: tên shop, địa chỉ kho, số điện thoại."""
    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("SELECT * FROM shops WHERE shop_key = ?;", (payload.shop_key,))
    existing_shop = cursor.fetchone()
    if not existing_shop:
        conn.close()
        raise HTTPException(status_code=404, detail="Không tìm thấy thông tin Cửa hàng!")

    new_meta = f"Chủ Shop: {payload.owner_name} ({payload.phone}) • Kho: {payload.address}"
    words = [w[0].upper() for w in payload.name.split() if w]
    initials = "".join(words[:2]) if words else existing_shop["initials"]

    cursor.execute("""
        UPDATE shops
        SET name = ?, initials = ?, meta = ?
        WHERE shop_key = ?;
    """, (payload.name, initials, new_meta, payload.shop_key))

    old_name = existing_shop["name"]
    cursor.execute("UPDATE products SET shop_name = ? WHERE shop_name = ?;", (payload.name, old_name))
    cursor.execute("UPDATE users SET shop_name = ? WHERE shop_key = ?;", (payload.name, payload.shop_key))

    conn.commit()
    conn.close()

    # Lưu ý: Không cho phép Chủ Shop tùy chỉnh phân loại gian hàng (badge / badge_class)
    return {
        "message": "Cập nhật hồ sơ Cửa hàng thành công!",
        "shop": {
            "shop_key": payload.shop_key,
            "name": payload.name,
            "badge": existing_shop.get("badge") or "TIÊU CHUẨN",
            "meta": new_meta
        }
    }
