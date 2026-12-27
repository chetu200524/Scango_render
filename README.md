"""
ScanGo Django backend for Flutter billing app.

## Setup
```
cd backend
venv\\Scripts\\activate          # Windows
pip install -r requirements.txt
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver 0.0.0.0:8000
```

## Super admin
1. Create a Django superuser.
2. Open http://127.0.0.1:8000/admin/
3. Create **Shop Owners** (login ID = username, set password).
4. Create **Subscription Plans** (visible to all shop owners in the app).
5. Assign **Shop Subscription** (plan + expire date) per owner.

## API (JWT)
- POST /api/auth/login/            { "username", "password" }
- POST /api/auth/refresh/          { "refresh" }
- POST /api/auth/logout/
- GET  /api/auth/me/
- POST /api/auth/change-password/  { "current_password", "new_password" }
- GET/PUT /api/shop/
- GET/PUT /api/low-stock/
- CRUD  /api/products/
- POST  /api/products/sync/
- CRUD  /api/orders/
- GET   /api/subscription/
- GET   /api/plans/
- GET   /api/sales/summary/

Each shop owner only sees their own products, orders, shop, low-stock, sales.

## Multi-mart + customer self-checkout
- CRUD /api/marts/                 shop-owner JWT — generate store QR payload
- POST /api/verify/exit/           staff scans customer exit QR
- POST /api/customer/mart/resolve/ public — decode mart QR
- POST /api/customer/visit/enter/  public — start shopping session
- GET  /api/customer/session/      header X-Customer-Session
- GET  /api/customer/products/lookup/?barcode=
- POST /api/customer/checkout/
- POST /api/customer/pay/
- POST /api/customer/leave/        after exit QR is verified
"""
