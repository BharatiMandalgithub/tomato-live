from decimal import Decimal
from typing import Annotated, Literal
from pydantic import AliasChoices, BaseModel, Field, model_validator

Lat = Annotated[float, Field(ge=-90, le=90, allow_inf_nan=False)]
Lng = Annotated[float, Field(ge=-180, le=180, allow_inf_nan=False)]
Money = Annotated[Decimal, Field(gt=0, le=10000000, decimal_places=2, max_digits=10, allow_inf_nan=False)]
Identifier = Annotated[str, Field(min_length=1, max_length=200)]


class LocationPing(BaseModel):
    lat: Lat = Field(validation_alias=AliasChoices("lat", "latitude"))
    lng: Lng = Field(validation_alias=AliasChoices("lng", "lon", "longitude"))


class Item(BaseModel):
    quantity: int = Field(default=1, ge=1, le=10000, validation_alias=AliasChoices("quantity", "qty"))
    price: Money | None = Field(default=None, validation_alias=AliasChoices("price", "unit_price"))


class OrderCreate(BaseModel):
    restaurant_id: Identifier
    total: Money | None = Field(default=None, validation_alias=AliasChoices("total", "amount", "total_amount"))
    pickup_lat: Lat | None = None
    pickup_lng: Lng | None = None
    dropoff_lat: Lat | None = Field(default=None, validation_alias=AliasChoices("dropoff_lat", "delivery_lat"))
    dropoff_lng: Lng | None = Field(default=None, validation_alias=AliasChoices("dropoff_lng", "delivery_lng"))
    pickup: LocationPing | None = Field(default=None, validation_alias=AliasChoices("pickup", "pickup_location", "restaurant_location"))
    dropoff: LocationPing | None = Field(default=None, validation_alias=AliasChoices("dropoff", "dropoff_location", "delivery", "delivery_location", "customer_location"))
    items: list[Item] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def normalize(self):
        for name in ("pickup", "dropoff"):
            lat, lng = getattr(self, name+"_lat"), getattr(self, name+"_lng")
            obj = getattr(self, name)
            if (lat is None) != (lng is None):
                raise ValueError(name + " requires both latitude and longitude")
            if obj:
                if lat is not None and (lat != obj.lat or lng != obj.lng):
                    raise ValueError("Conflicting " + name + " coordinates")
                setattr(self, name+"_lat", obj.lat)
                setattr(self, name+"_lng", obj.lng)
        if self.items and all(x.price is not None for x in self.items):
            calculated = sum(x.price * x.quantity for x in self.items)
            if calculated > Decimal("10000000"):
                raise ValueError("Order total exceeds limit")
            if self.total is None:
                self.total = calculated
            elif self.total != calculated:
                raise ValueError("total does not match item prices")
        if self.total is None:
            raise ValueError("Provide a positive total or priced items")
        return self


class StatusUpdate(BaseModel):
    status: Literal["ACCEPTED", "READY", "PICKED_UP", "DELIVERED", "CANCELLED", "CANCELED"]


class ActorsRequest(BaseModel):
    riders: int = Field(default=0, ge=0, le=1000)
    restaurants: int = Field(default=0, ge=0, le=1000)
    customers: int = Field(default=0, ge=0, le=1000)
    near: LocationPing
    rider_capacity: int = Field(default=2, ge=1, le=20)


class PaymentData(BaseModel):
    order_id: Identifier
    amount: Money


class PaymentWebhook(BaseModel):
    id: Identifier
    type: Literal["payment.succeeded"]
    data: PaymentData


class SupportAsk(BaseModel):
    question: str = Field(min_length=1, max_length=1000, validation_alias=AliasChoices("question", "message", "query"))
    order_id: Identifier | None = None


# Explicit response contracts so /docs describes actual JSON, not an empty schema.
class ActorResponse(BaseModel):
    id: str
    token: str


class RiderActorResponse(ActorResponse):
    capacity: int


class ActorsResponse(BaseModel):
    riders: list[RiderActorResponse]
    restaurants: list[ActorResponse]
    customers: list[ActorResponse]


class OfferResponse(BaseModel):
    offer_id: str
    order_id: str


class OffersResponse(BaseModel):
    offers: list[OfferResponse]


class OrderSummary(BaseModel):
    id: str
    status: str
    total: float
    rider_id: str | None
    payment_status: Literal["PAID", "PENDING"]


class TrackedLocation(LocationPing):
    last_seen: str


class OrderSnapshot(OrderSummary):
    order_id: str
    rider_online: bool | None
    lat: float | None
    lng: float | None
    rider_location: TrackedLocation | None
    eta_minutes: int | None
    eta_seconds: int | None
    pickup: LocationPing
    dropoff: LocationPing
    created_at: str
    promised_at: str


class PaymentResult(BaseModel):
    received: bool
    processed: bool
    duplicate: bool


class AcceptResult(BaseModel):
    accepted: bool
    offer_id: str
    order_id: str
    rider_id: str
    order: OrderSnapshot


class ErrorDetail(BaseModel):
    code: int
    message: str
    details: list[dict[str, str]] | None = None


class ErrorResponse(BaseModel):
    error: ErrorDetail
