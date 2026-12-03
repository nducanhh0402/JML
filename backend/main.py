import os
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from backend.database import init_db
from backend.src.config.settings import (
    get_app_env,
    get_cors_origins,
    is_docs_enabled,
    validate_production_config,
)
from backend.src.middlewares.auth_middleware import (
    AuthRateLimitMiddleware,
    SecurityHeadersMiddleware,
    RoleAuthMiddleware,
)

# Import modular routers
from backend.src.modules.auth.router import router as auth_router
from backend.src.modules.user.router import router as user_router
from backend.src.modules.category.router import router as category_router
from backend.src.modules.product.router import router as product_router
from backend.src.modules.order.router import router as order_router
from backend.src.modules.seller.router import router as seller_router
from backend.src.modules.voucher.router import router as voucher_router, admin_router as voucher_admin_router
from backend.src.modules.cart.router import router as cart_router
from backend.src.modules.payment.router import router as payment_router
from backend.src.modules.review.router import router as review_router
from backend.src.modules.admin.router import router as admin_router
from backend.src.modules.homepage.router import router as homepage_router
from backend.src.modules.address.router import router as address_router, alias_router as address_alias_router

docs_enabled = is_docs_enabled()
app = FastAPI(
    title="JML Store Multi-Vendor Marketplace API",
    description="Hệ thống Backend FastAPI + MySQL kiến trúc Modular Monorepo quản lý Sàn TMĐT (Buyer, Seller, Admin, Escrow)",
    version="2.0.0",
    docs_url="/docs" if docs_enabled else None,
    redoc_url="/redoc" if docs_enabled else None,
    openapi_url="/openapi.json" if docs_enabled else None,
)

# Cấu hình Middleware bảo mật, phân quyền RBAC, rate-limit và CORS
app.add_middleware(RoleAuthMiddleware)
app.add_middleware(AuthRateLimitMiddleware)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Tự động khởi tạo và kiểm tra database MySQL
@app.on_event("startup")
def on_startup():
    validate_production_config()
    init_db()

# Đăng ký các module nghiệp vụ (Routers)
app.include_router(auth_router)
app.include_router(user_router)
app.include_router(category_router)
app.include_router(product_router)
app.include_router(order_router)
app.include_router(seller_router)
app.include_router(voucher_router)
app.include_router(voucher_admin_router)
app.include_router(cart_router)
app.include_router(payment_router)
app.include_router(review_router)
app.include_router(admin_router)
app.include_router(homepage_router)
app.include_router(address_router)
app.include_router(address_alias_router)

# Mount static files cho Frontend (UI người dùng, checkout, kết quả thanh toán VNPAY)
if os.path.exists("frontend"):
    app.mount("/frontend", StaticFiles(directory="frontend"), name="frontend")

# Mount thư mục uploads cho ảnh/video sản phẩm tải lên từ Seller Center
os.makedirs("uploads/products", exist_ok=True)
app.mount("/uploads", StaticFiles(directory="uploads"), name="uploads")

@app.get("/api/health", tags=["System"])
def health_check():
    return {
        "status": "ok",
        "env": get_app_env(),
        "version": "2.0.0",
    }

@app.get("/", include_in_schema=False)
def root():
    return {
        "system": "JML Store Marketplace API",
        "version": "2.0.0 (Modular Monorepo Architecture)",
        "docs_url": "/docs",
        "status": "online"
    }
