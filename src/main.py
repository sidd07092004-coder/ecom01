# src/main.py

from fastapi import FastAPI, Depends
from .database import check_database_connection, get_db
from .routers import auth, items, cart, orders, admin
from .dependencies import get_current_user
from fastapi.middleware.cors import CORSMiddleware

# FastAPI application instance
app = FastAPI(
    title="E-commerce API",
    description="A FastAPI backend for an e-commerce website.",
    version="1.0.0",
)

origins = [
    "http://192.168.1.122:7020",
    "http://localhost:3000",
    "http://memory.netbird.cloud:3000",
    "https://memory.netbird.cloud:3000",
    "http://memory.netbird.cloud:4001",
    "https://memory.netbird.cloud:4001",
    "http://jugnuarts.aumbl.com",
    "https://jugnuarts.aumbl.com",
    "http://api-jugnu.aumbl.com",
    "https://api-jugnu.aumbl.com"

]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,  # Make sure this is specific if allow_credentials is True
    allow_credentials=True,  # Set to True if your frontend sends auth headers/cookies
    allow_methods=["*"],  # Allow all common methods, including OPTIONS
    allow_headers=["*"],  # Allow all headers your frontend might send
)

# Include the API routers
app.include_router(auth.router)
app.include_router(items.router)
app.include_router(cart.router, dependencies=[Depends(get_current_user)])
app.include_router(orders.router, dependencies=[Depends(get_current_user)])
app.include_router(admin.router)


@app.on_event("startup")
async def on_startup():
    await check_database_connection()
    print(
        "Swagger UI available at http://0.0.0.0:4001/docs "
        "(host: http://127.0.0.1:5004/docs)",
        flush=True,
    )
