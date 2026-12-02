"""Tests for 1-step Back navigation across Admin, Seller, and Buyer/User portals."""

import pathlib
import re
import urllib.request

import pytest

ROOT_DIR = pathlib.Path(__file__).resolve().parents[2]
FRONTEND_DIR = ROOT_DIR / "frontend"


def _read(rel_path: str) -> str:
    return (FRONTEND_DIR / rel_path).read_text(encoding="utf-8")


def test_admin_portal_uses_push_state_for_tabs_and_modals():
    admin_js = _read("admin/script.js")
    admin_html = _read("admin/index.html")

    assert "window.addEventListener('popstate', handleAdminPopState);" in admin_js
    assert "function switchTab(tabId, pushHistory = true)" in admin_js
    assert "history.pushState(" in admin_js

    # initSidebarTabs & switchTab must NOT overwrite history via replaceState
    init_block = re.search(r"function initSidebarTabs\(\)\s*\{(.*?)\n\}", admin_js, re.S)
    assert init_block is not None
    assert "replaceState" not in init_block.group(1)
    assert "switchTab(targetTab, true)" in init_block.group(1)

    switch_block = re.search(r"function switchTab\(tabId, pushHistory = true\)\s*\{(.*?)\n\}", admin_js, re.S)
    assert switch_block is not None
    assert "replaceState" not in switch_block.group(1)
    assert "history.pushState(" in switch_block.group(1)

    # Modal toggles push on open and pop on UI close
    toggle_block = re.search(r"function toggleModal\(modalId, options = \{\}\)\s*\{(.*?)\n\}", admin_js, re.S)
    assert toggle_block is not None
    assert "history.pushState(" in toggle_block.group(1)
    assert "history.back()" in toggle_block.group(1)
    assert "script.js?v=20261203" in admin_html


def test_admin_subpages_support_popstate_and_push_state():
    cat_html = _read("admin/categories_brands.html")
    prod_html = _read("admin/products.html")

    assert "window.addEventListener('popstate'" in cat_html
    assert "pushCatalogHistory(" in cat_html
    assert "history.pushState(" in cat_html
    assert "history.back()" in cat_html

    assert "window.addEventListener('popstate'" in prod_html
    assert "history.pushState(" in prod_html
    assert "history.back()" in prod_html


def test_seller_portal_pushes_tabs_and_modals_and_handles_popstate():
    seller_html = _read("seller/index.html")

    assert "SELLER_HASH_TO_TAB" in seller_html
    assert "window.addEventListener('popstate'" in seller_html
    assert "switchSellerTab('view-dashboard'); return false;" in seller_html

    switch_block = re.search(r"function switchSellerTab\(tabId, options = \{\}\)\s*\{(.*?)\n        \}", seller_html, re.S)
    assert switch_block is not None
    assert "history.pushState(" in switch_block.group(1)

    open_modal_block = re.search(r"function openAddProductModal\(fromHistory = false\)\s*\{(.*?)\n        \}", seller_html, re.S)
    assert open_modal_block is not None
    assert "history.pushState(" in open_modal_block.group(1)


def test_buyer_and_user_pages_push_history_instead_of_overwriting():
    bp_js = _read("buyer/buyer-products.js")
    bp_html = _read("buyer/products.html")
    bi_js = _read("buyer/buyer-index.js")
    bi_html = _read("buyer/index.html")
    orders_html = _read("user/orders.html")
    addr_html = _read("user/addresses.html")

    # buyer-products.js: syncStateToUrl must pushState, not replaceState
    sync_block = re.search(r"function syncStateToUrl\(\)\s*\{(.*?)\n      \}", bp_js, re.S)
    assert sync_block is not None
    assert "window.history.pushState(" in sync_block.group(1)
    assert "replaceState" not in sync_block.group(1)
    assert 'window.addEventListener("popstate"' in bp_js
    assert "buyer-products.js?v=20261203" in bp_html

    # buyer-index.js: category filter + product detail pushState & popstate
    assert 'window.addEventListener("popstate", handleBuyerIndexPopState);' in bi_js
    assert "history.pushState(" in bi_js
    assert "buyer-index.js?v=20261203b" in bi_html

    # user/orders.html & user/addresses.html
    assert 'window.addEventListener("popstate"' in orders_html
    assert "history.pushState(" in orders_html
    assert "history.go(-stepsToPop)" in orders_html

    assert 'window.addEventListener("popstate"' in addr_html
    assert "history.pushState(" in addr_html
    assert "history.back()" in addr_html


def test_local_frontend_server_serves_all_updated_pages():
    paths = [
        "/admin/index.html",
        "/admin/script.js",
        "/admin/categories_brands.html",
        "/admin/products.html",
        "/seller/index.html",
        "/buyer/index.html",
        "/buyer/buyer-index.js",
        "/buyer/products.html",
        "/buyer/buyer-products.js",
        "/user/orders.html",
        "/user/addresses.html",
    ]
    try:
        urllib.request.urlopen("http://127.0.0.1:5500/buyer/index.html", timeout=2).close()
    except Exception:
        pytest.skip("Local frontend server on :5500 is not running")

    for p in paths:
        with urllib.request.urlopen(f"http://127.0.0.1:5500{p}", timeout=3) as resp:
            assert resp.status == 200, f"Expected 200 for {p}, got {resp.status}"
