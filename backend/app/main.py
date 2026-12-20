from datetime import datetime
from pathlib import Path
from uuid import uuid4
import json
from fastapi import FastAPI, Depends, HTTPException, Query, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
from sqlalchemy import func
import csv, io
from openpyxl import load_workbook
from .database import Base, engine, get_db
from . import models, schemas

Base.metadata.create_all(bind=engine)
app = FastAPI(title="Atelier CRM API", version="0.1.0", description="Backend foundation for Atelier's operational and analytical CRM.")
origins = [x.strip() for x in __import__('os').getenv("CORS_ORIGINS", "http://localhost:5500,http://127.0.0.1:5500,http://localhost:8000").split(",") if x.strip()]
app.add_middleware(CORSMiddleware, allow_origins=origins, allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

@app.get("/")
def root(): return {"app":"Atelier CRM API", "status":"running", "docs":"/docs"}

@app.get("/api/health")
def health(): return {"status":"ok", "database":"connected"}

@app.post("/api/customers", response_model=schemas.CustomerOut, status_code=201)
def create_customer(payload: schemas.CustomerCreate, db: Session = Depends(get_db)):
    if payload.email and db.query(models.Customer).filter(models.Customer.email == payload.email).first():
        raise HTTPException(409, "A customer with this email already exists.")
    customer = models.Customer(**payload.model_dump(), source_type="live")
    db.add(customer); db.commit(); db.refresh(customer)
    return customer

@app.get("/api/customers", response_model=list[schemas.CustomerOut])
def list_customers(q: str | None = None, source_type: str | None = None, limit: int = Query(100, ge=1, le=500), offset: int = 0, db: Session = Depends(get_db)):
    query = db.query(models.Customer)
    if q: query = query.filter((models.Customer.name.ilike(f"%{q}%")) | (models.Customer.email.ilike(f"%{q}%")) | (models.Customer.city.ilike(f"%{q}%")))
    if source_type in {"live", "sample"}: query = query.filter(models.Customer.source_type == source_type)
    return query.order_by(models.Customer.created_at.desc()).offset(offset).limit(limit).all()

@app.get("/api/customers/{customer_id}", response_model=schemas.CustomerOut)
def get_customer(customer_id: int, db: Session = Depends(get_db)):
    obj = db.get(models.Customer, customer_id)
    if not obj: raise HTTPException(404, "Customer not found")
    return obj

@app.patch("/api/customers/{customer_id}", response_model=schemas.CustomerOut)
def update_customer(customer_id: int, payload: schemas.CustomerCreate, db: Session = Depends(get_db)):
    obj = db.get(models.Customer, customer_id)
    if not obj: raise HTTPException(404, "Customer not found")
    if payload.email and db.query(models.Customer).filter(models.Customer.email == payload.email, models.Customer.id != customer_id).first():
        raise HTTPException(409, "Email is already used by another customer")
    for key, value in payload.model_dump().items(): setattr(obj, key, value)
    db.commit(); db.refresh(obj); return obj

@app.post("/api/products", response_model=schemas.ProductOut, status_code=201)
def create_product(payload: schemas.ProductCreate, db: Session = Depends(get_db)):
    if db.query(models.Product).filter_by(sku=payload.sku).first(): raise HTTPException(409, "SKU already exists")
    obj = models.Product(**payload.model_dump()); db.add(obj); db.commit(); db.refresh(obj); return obj

@app.get("/api/products", response_model=list[schemas.ProductOut])
def list_products(db: Session = Depends(get_db)):
    return db.query(models.Product).filter_by(active=True).order_by(models.Product.name).all()

@app.patch("/api/products/{product_id}", response_model=schemas.ProductOut)
def update_product(product_id: int, payload: dict, db: Session = Depends(get_db)):
    allowed = {"name", "category", "price", "stock_quantity", "active"}
    if not payload or set(payload) - allowed:
        raise HTTPException(400, "Provide valid product fields only")
    obj = db.get(models.Product, product_id)
    if not obj: raise HTTPException(404, "Product not found")
    if "price" in payload and float(payload["price"]) < 0:
        raise HTTPException(400, "Price cannot be negative")
    if "stock_quantity" in payload and int(payload["stock_quantity"]) < 0:
        raise HTTPException(400, "Stock cannot be negative")
    for key, value in payload.items(): setattr(obj, key, value)
    db.commit(); db.refresh(obj); return obj

@app.delete("/api/products/{product_id}")
def deactivate_product(product_id: int, db: Session = Depends(get_db)):
    obj = db.get(models.Product, product_id)
    if not obj: raise HTTPException(404, "Product not found")
    obj.active = False
    db.commit()
    return {"message": "Product deactivated", "id": product_id}

@app.post("/api/orders", response_model=schemas.OrderOut, status_code=201)
def create_order(payload: schemas.OrderCreate, db: Session = Depends(get_db)):
    customer = db.get(models.Customer, payload.customer_id)
    if not customer: raise HTTPException(404, "Customer not found")
    order = models.Order(order_number=f"ATL-{datetime.utcnow():%Y%m%d}-{uuid4().hex[:6].upper()}", customer_id=customer.id, channel=payload.channel, status="Pending")
    total = 0.0
    for line in payload.items:
        product = db.get(models.Product, line.product_id)
        if not product or not product.active: raise HTTPException(404, f"Product {line.product_id} not found")
        if product.stock_quantity < line.quantity: raise HTTPException(400, f"Insufficient stock for {product.name}")
        product.stock_quantity -= line.quantity
        total += product.price * line.quantity
        order.items.append(models.OrderItem(product_id=product.id, quantity=line.quantity, unit_price=product.price))
    order.total_amount = round(total, 2)
    db.add(order); db.commit(); db.refresh(order); return order

@app.get("/api/orders", response_model=list[schemas.OrderOut])
def list_orders(customer_id: int | None = None, db: Session = Depends(get_db)):
    query = db.query(models.Order)
    if customer_id: query = query.filter(models.Order.customer_id == customer_id)
    return query.order_by(models.Order.order_date.desc()).limit(500).all()

@app.patch("/api/orders/{order_id}/status", response_model=schemas.OrderOut)
def update_order_status(order_id: int, payload: schemas.OrderStatusUpdate, db: Session = Depends(get_db)):
    allowed = {"Pending", "Confirmed", "Processing", "Shipped", "Delivered", "Cancelled"}
    if payload.status not in allowed: raise HTTPException(400, f"Status must be one of: {', '.join(sorted(allowed))}")
    obj = db.get(models.Order, order_id)
    if not obj: raise HTTPException(404, "Order not found")
    obj.status = payload.status; db.commit(); db.refresh(obj); return obj

@app.post("/api/touchpoints", response_model=schemas.TouchpointOut, status_code=201)
def create_touchpoint(payload: schemas.TouchpointCreate, db: Session = Depends(get_db)):
    if not db.get(models.Customer, payload.customer_id): raise HTTPException(404, "Customer not found")
    obj = models.Touchpoint(**payload.model_dump()); db.add(obj); db.commit(); db.refresh(obj); return obj

@app.get("/api/touchpoints", response_model=list[schemas.TouchpointOut])
def list_touchpoints(customer_id: int | None = None, db: Session = Depends(get_db)):
    query = db.query(models.Touchpoint)
    if customer_id: query = query.filter(models.Touchpoint.customer_id == customer_id)
    return query.order_by(models.Touchpoint.created_at.desc()).limit(500).all()

@app.get("/api/dashboard")
def dashboard(db: Session = Depends(get_db)):
    customers = db.query(func.count(models.Customer.id)).filter(models.Customer.source_type == "live").scalar() or 0
    orders = db.query(func.count(models.Order.id)).scalar() or 0
    revenue = db.query(func.coalesce(func.sum(models.Order.total_amount), 0)).filter(models.Order.status != "Cancelled").scalar() or 0
    aov = float(revenue / orders) if orders else 0
    return {"live_customers": customers, "orders": orders, "revenue": round(float(revenue),2), "average_order_value": round(aov,2), "data_mode":"database_live_records"}

@app.post("/api/dev/seed-sample-customers")
def seed_sample_customers(db: Session = Depends(get_db)):
    """Optional import of the original 1,200 TheLook-style demo records. Never labels them as live."""
    file = Path(__file__).resolve().parent.parent / "data" / "sample_customers.json"
    rows = json.loads(file.read_text(encoding="utf-8"))
    existing = db.query(models.Customer).filter_by(source_type="sample").count()
    if existing: return {"inserted": 0, "already_present": existing, "source_type":"sample"}
    inserted = 0
    for row in rows:
        email = f"sample_{row['id']}@atelier-demo.invalid"
        obj = models.Customer(id=int(row["id"]), name=row.get("name") or "Sample Customer", email=email, city=row.get("city"), gender=row.get("gender"), age=row.get("age"), preferred_channel=row.get("pref_src"), preferred_category=row.get("fav_cat"), source_type="sample", consent_marketing=False)
        db.add(obj); inserted += 1
    db.commit()
    return {"inserted": inserted, "source_type":"sample", "message":"Imported historical demo records; these are not real Atelier customers."}


# -------------------- BULK IMPORTS --------------------
def _read_tabular_upload(upload: UploadFile):
    """Read CSV or Excel workbook into a list of dictionaries."""
    filename = (upload.filename or "").lower()
    raw = upload.file.read()
    if filename.endswith(".csv"):
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1252")
        return list(csv.DictReader(io.StringIO(text)))
    if filename.endswith((".xlsx", ".xlsm")):
        wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        ws = wb.active
        values = ws.iter_rows(values_only=True)
        headers = next(values, None)
        if not headers:
            return []
        keys = [str(h).strip() if h is not None else "" for h in headers]
        return [dict(zip(keys, row)) for row in values if any(v is not None for v in row)]
    raise HTTPException(400, "Upload a .csv or .xlsx file.")

def _clean(value):
    if value is None:
        return None
    value = str(value).strip()
    return value if value else None

@app.post("/api/import/customers")
def import_customers(file: UploadFile = File(...), db: Session = Depends(get_db)):
    """Bulk import customers. Required column: name. Duplicate emails are skipped."""
    rows = _read_tabular_upload(file)
    inserted, skipped, errors = 0, 0, []
    allowed = {"name","email","phone","city","gender","age","preferred_channel",
               "preferred_category","size_preference","consent_marketing"}
    for line, row in enumerate(rows, start=2):
        try:
            data = {str(k).strip().lower(): _clean(v) for k,v in row.items() if k}
            if not data.get("name"):
                raise ValueError("name is required")
            email = data.get("email")
            if email and db.query(models.Customer).filter(func.lower(models.Customer.email) == email.lower()).first():
                skipped += 1
                continue
            clean = {k:v for k,v in data.items() if k in allowed and v is not None}
            if "age" in clean: clean["age"] = int(float(clean["age"]))
            if "consent_marketing" in clean:
                clean["consent_marketing"] = str(clean["consent_marketing"]).lower() in {"true","1","yes","y"}
            clean.setdefault("consent_marketing", False)
            clean["source_type"] = "live"
            obj = models.Customer(**clean)
            db.add(obj)
            db.commit()
            inserted += 1
        except Exception as exc:
            db.rollback()
            errors.append({"row": line, "error": str(exc)})
    db.commit()
    return {"entity":"customers","inserted":inserted,"skipped_duplicates":skipped,
            "errors":errors,"total_rows":len(rows),"source_type":"live"}

@app.post("/api/import/products")
def import_products(file: UploadFile = File(...), db: Session = Depends(get_db)):
    """Bulk import products. Required columns: sku, name, category, price, stock_quantity."""
    rows = _read_tabular_upload(file)
    inserted, skipped, errors = 0, 0, []
    for line, row in enumerate(rows, start=2):
        try:
            data = {str(k).strip().lower(): _clean(v) for k,v in row.items() if k}
            required = ["sku","name","category","price"]
            missing = [k for k in required if not data.get(k)]
            if missing: raise ValueError("Missing required columns/values: " + ", ".join(missing))
            if db.query(models.Product).filter_by(sku=data["sku"]).first():
                skipped += 1
                continue
            obj = models.Product(
                sku=data["sku"], name=data["name"], category=data["category"],
                price=float(data["price"]), stock_quantity=int(float(data.get("stock_quantity") or 0)),
                active=str(data.get("active","true")).lower() not in {"false","0","no"}
            )
            if obj.price < 0 or obj.stock_quantity < 0: raise ValueError("price and stock_quantity cannot be negative")
            db.add(obj); db.commit(); inserted += 1
        except Exception as exc:
            db.rollback()
            errors.append({"row":line,"error":str(exc)})
    db.commit()
    return {"entity":"products","inserted":inserted,"skipped_duplicates":skipped,
            "errors":errors,"total_rows":len(rows)}

@app.post("/api/import/orders")
def import_orders(file: UploadFile = File(...), db: Session = Depends(get_db)):
    """Import orders from CSV/XLSX. One row per order line; group by order_ref."""
    rows = _read_tabular_upload(file)
    grouped = {}
    errors = []
    for line, row in enumerate(rows, start=2):
        data = {str(k).strip().lower(): _clean(v) for k,v in row.items() if k}
        missing = [k for k in ("order_ref","customer_email","sku","quantity") if not data.get(k)]
        if missing:
            errors.append({"row":line,"error":"Missing: "+", ".join(missing)}); continue
        try:
            qty = int(float(data["quantity"]))
            if qty <= 0: raise ValueError("quantity must be positive")
            grouped.setdefault(data["order_ref"], {"customer_email":data["customer_email"].lower(),
                "channel":data.get("channel") or "Website","lines":[]})
            if grouped[data["order_ref"]]["customer_email"] != data["customer_email"].lower():
                raise ValueError("One order_ref cannot contain multiple customers")
            grouped[data["order_ref"]]["lines"].append((data["sku"],qty))
        except Exception as exc:
            errors.append({"row":line,"error":str(exc)})
    inserted, skipped = 0, 0
    for ref, info in grouped.items():
        try:
            customer = db.query(models.Customer).filter(func.lower(models.Customer.email)==info["customer_email"]).first()
            if not customer: raise ValueError(f"Customer email not found: {info['customer_email']}")
            # Avoid duplicate external references by checking existing order number.
            if db.query(models.Order).filter_by(order_number=ref).first():
                skipped += 1; continue
            order = models.Order(order_number=ref, customer_id=customer.id, channel=info["channel"], status="Pending")
            total = 0.0
            for sku, qty in info["lines"]:
                product = db.query(models.Product).filter_by(sku=sku,active=True).first()
                if not product: raise ValueError(f"Active product SKU not found: {sku}")
                if product.stock_quantity < qty: raise ValueError(f"Insufficient stock for {sku}")
                product.stock_quantity -= qty
                total += product.price * qty
                order.items.append(models.OrderItem(product_id=product.id,quantity=qty,unit_price=product.price))
            order.total_amount=round(total,2)
            db.add(order); db.commit(); inserted += 1
        except Exception as exc:
            db.rollback()
            errors.append({"order_ref":ref,"error":str(exc)})
    db.commit()
    return {"entity":"orders","inserted":inserted,"skipped_duplicates":skipped,
            "errors":errors,"total_orders_in_file":len(grouped)}
