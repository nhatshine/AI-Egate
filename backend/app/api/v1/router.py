from fastapi import APIRouter

from app.api.v1 import admin, face, health, liveness, qr, sessions, tickets

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(admin.router)
api_router.include_router(health.router)
api_router.include_router(sessions.router)
api_router.include_router(tickets.router)
api_router.include_router(qr.router)
api_router.include_router(liveness.router)
api_router.include_router(face.router)