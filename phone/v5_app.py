"""TITAN AI 5.0 API entry point; keeps the 4.1 server module untouched."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.routing import APIRoute

import db
import server as legacy_server
from auth_v5 import router as auth_router
from alerts_v5 import router as alerts_router
from user_data_v5 import router as user_data_router


@asynccontextmanager
async def lifespan(_app):
    db.initialize_db()
    yield


app = FastAPI(title="TITAN AI 5.0 API", lifespan=lifespan)
app.include_router(auth_router)
app.include_router(user_data_router)
app.include_router(alerts_router)

# Reuse the existing API endpoint objects to preserve their paths, methods,
# request handling, and response contracts. Do not copy server lifecycle hooks:
# those start the legacy market scanner and its legacy database writer.
app.router.routes.extend(
    route for route in legacy_server.app.routes
    if isinstance(route, APIRoute) and route.path.startswith("/api/")
)
