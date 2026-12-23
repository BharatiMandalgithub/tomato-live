from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from app.config import settings

is_sqlite = settings.database_url.startswith("sqlite")
engine = create_engine(
    settings.database_url, pool_pre_ping=True,
    **({"connect_args": {"check_same_thread": False, "timeout": 15}} if is_sqlite
       else {"pool_size": settings.db_pool_size, "max_overflow": settings.db_max_overflow,
             "pool_recycle": 1800}),
)
if is_sqlite:
    @event.listens_for(engine, "connect")
    def configure_sqlite(dbapi_connection, connection_record):
        dbapi_connection.execute("PRAGMA foreign_keys=ON")
        dbapi_connection.execute("PRAGMA journal_mode=WAL")

SessionLocal = sessionmaker(bind=engine, autoflush=True, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def initialize_database():
    from app.models import Offer, Order, RiderLocation, PaymentEvent
    Base.metadata.create_all(bind=engine)
    # create_all does not add indexes to existing tables, so explicitly install
    # indexes on upgrade. A legacy duplicated offer must be repaired, not hidden.
    for model in (Offer, Order, RiderLocation, PaymentEvent):
        for index in model.__table__.indexes:
            index.create(bind=engine, checkfirst=True)
