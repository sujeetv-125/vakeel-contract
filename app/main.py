from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.database import close_db, init_db
from app.logging_config import configure_logging
from app.middleware import RequestIdMiddleware
from app.routes.analysis import router as analysis_router
from app.routes.contracts import router as contracts_router


configure_logging()


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()      # runs on startup
    try:
        yield
    finally:
        await close_db()  # runs on shutdown


app = FastAPI(
    title="Vakeel Contract API",
    description="A simple API for contract management and analysis.",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(RequestIdMiddleware)


@app.get("/")
def root():
    return {
        "app_name": "Vakeel Contract API",
        "version": "1.0.0",
        "docs": "/docs",
    }


app.include_router(contracts_router)
app.include_router(analysis_router)
