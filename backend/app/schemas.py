from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field

class CustomerCreate(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    email: str | None = None
    phone: str | None = None
    city: str | None = None
    gender: str | None = None
    age: int | None = Field(default=None, ge=13, le=110)
    preferred_channel: str | None = None
    preferred_category: str | None = None
    size_preference: str | None = None
    consent_marketing: bool = False

class CustomerOut(CustomerCreate):
    model_config = ConfigDict(from_attributes=True)
    id: int
    source_type: str
    created_at: datetime

class ProductCreate(BaseModel):
    sku: str
    name: str
    category: str
    price: float = Field(ge=0)
    stock_quantity: int = Field(default=0, ge=0)

class ProductOut(ProductCreate):
    model_config = ConfigDict(from_attributes=True)
    id: int
    active: bool

class OrderItemCreate(BaseModel):
    product_id: int
    quantity: int = Field(gt=0)

class OrderCreate(BaseModel):
    customer_id: int
    channel: str = "Website"
    items: list[OrderItemCreate] = Field(min_length=1)

class OrderStatusUpdate(BaseModel):
    status: str

class OrderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    order_number: str
    customer_id: int
    order_date: datetime
    status: str
    channel: str
    total_amount: float

class TouchpointCreate(BaseModel):
    customer_id: int
    channel: str
    interaction_type: str
    note: str = Field(min_length=2, max_length=500)

class TouchpointOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    customer_id: int
    channel: str
    interaction_type: str
    note: str
    follow_up_status: str
    created_at: datetime
