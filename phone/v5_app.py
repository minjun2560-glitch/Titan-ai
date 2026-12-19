"""TITAN AI 5.0 API entry point; keeps the 4.1 server module untouched."""

from fastapi import FastAPI
from fastapi.routing import APIRoute

import db
import server as legacy_server
from auth_v5 import router as auth_router


app = FastAPI(title="TITAN AI 5.0 API")
app.include_router(auth_router)

# Reuse the existing API endpoint objects to preserve their paths, methods,
# request handling, and response contracts. Do not copy server lifecycle hooks:
# those start the legacy market scanner and its legacy database writer.
app.router.routes.extend(
    route for route in legacy_server.app.routes
    if isinstance(route, APIRoute) and route.path.startswith("/api/")
)


@app.on_event("startup")
def initialize_v5_database():
    db.initialize_db()
