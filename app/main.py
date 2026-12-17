import contextlib
from fastapi import FastAPI
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.sessions import SessionMiddleware
from fastapi.staticfiles import StaticFiles

from app.admin.setup import create_admin
from app.api.v1.api_router import api_router
from app.core.config import settings
from app.db.session import engine
from app.db.session import AsyncSessionLocal
from app.db.seed_prompt_templates import seed_default_prompt_templates
from app.db.seed_plans import seed_default_plans
from app.services.activity_logger import sync_initial_activities_and_notifications
from app.services.branding_service import load_branding_into_cache

async def _ensure_user_presence_columns(db) -> None:
    """Idempotently add online presence & session invalidation columns to users table if missing."""
    from sqlalchemy import inspect, text

    def _sync_migrate(sync_conn):
        inspector = inspect(sync_conn)
        if "users" not in inspector.get_table_names():
            return
        existing = {col["name"] for col in inspector.get_columns("users")}
        alters = [
            ("last_active_at", "TIMESTAMP WITH TIME ZONE" if sync_conn.dialect.name == "postgresql" else "DATETIME"),
            ("last_login_at", "TIMESTAMP WITH TIME ZONE" if sync_conn.dialect.name == "postgresql" else "DATETIME"),
            ("last_ip", "VARCHAR(64)"),
            ("token_valid_after", "TIMESTAMP WITH TIME ZONE" if sync_conn.dialect.name == "postgresql" else "DATETIME"),
        ]
        for col_name, col_type in alters:
            if col_name not in existing:
                sync_conn.execute(text(f"ALTER TABLE users ADD COLUMN {col_name} {col_type}"))

    conn = await db.connection()
    await conn.run_sync(_sync_migrate)
    await db.commit()

async def _ensure_notification_columns(db) -> None:
    """Idempotently add article-style columns to notifications table if missing."""
    from sqlalchemy import inspect, text

    def _sync_migrate(sync_conn):
        inspector = inspect(sync_conn)
        if "notifications" not in inspector.get_table_names():
            return
        existing = {col["name"] for col in inspector.get_columns("notifications")}
        alters = [
            ("category", "VARCHAR(100)"),
            ("summary", "TEXT"),
            ("content_html", "TEXT"),
            ("cover_image_url", "VARCHAR(2000)"),
        ]
        for col_name, col_type in alters:
            if col_name not in existing:
                sync_conn.execute(text(f"ALTER TABLE notifications ADD COLUMN {col_name} {col_type}"))

    conn = await db.connection()
    await conn.run_sync(_sync_migrate)
    await db.commit()


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    async with AsyncSessionLocal() as db:
        await _ensure_notification_columns(db)
        await _ensure_user_presence_columns(db)
        await seed_default_prompt_templates(db)
        await seed_default_plans(db)
        await sync_initial_activities_and_notifications(db)
        await load_branding_into_cache(db)
    yield
    await engine.dispose()

app = FastAPI(title=settings.PROJECT_NAME, version=settings.VERSION, lifespan=lifespan,
              docs_url='/docs' if settings.DEBUG and settings.EXPOSE_API_DOCS else None,
              redoc_url='/redoc' if settings.DEBUG and settings.EXPOSE_API_DOCS else None,
              openapi_url='/openapi.json' if settings.DEBUG and settings.EXPOSE_API_DOCS else None)

from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware
app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=['127.0.0.1', '::1'])

# Filter out wildcard '*' from explicit origins when allow_credentials=True to satisfy Starlette CORS constraints
cors_origins = [o.strip() for o in settings.CORS_ORIGINS if o.strip() != "*"] if isinstance(settings.CORS_ORIGINS, list) else []

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins or ['http://localhost:5173', 'http://127.0.0.1:5173', 'https://elquote.top', 'https://www.elquote.top'],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Task-ID", "Content-Disposition"],
)

app.add_middleware(SessionMiddleware, secret_key=settings.SECRET_KEY)
from app.services.saved_analysis_compression import SavedAnalysisCompression
app.add_middleware(SavedAnalysisCompression, prefix=settings.API_V1_STR + '/analyze/iteration/')

import os
_admin_static = os.path.join(os.path.dirname(__file__), "admin", "static")
if os.path.isdir(_admin_static):
    app.mount("/admin/static", StaticFiles(directory=_admin_static), name="admin-static")

_catalog_static = os.path.join(os.path.dirname(os.path.dirname(__file__)), "storage", "catalog-images")
if os.path.isdir(_catalog_static):
    app.mount("/catalog-images", StaticFiles(directory=_catalog_static), name="catalog-images")

_fe_cad_dist = os.path.abspath(os.path.join(os.path.dirname(os.path.dirname(__file__)), "..", "AIDE", "packages", "cad-viewer-example", "dist"))
_fe_cad_assets = os.path.join(_fe_cad_dist, "assets")
_fe_cad_preview = os.path.join(_fe_cad_dist, "cabinet-preview.html")
if os.path.isdir(_fe_cad_assets):
    app.mount("/assets", StaticFiles(directory=_fe_cad_assets), name="fe-cad-assets")

if os.path.isfile(_fe_cad_preview):
    @app.get("/cabinet-preview.html", include_in_schema=False)
    async def serve_cad_preview_html():
        return FileResponse(_fe_cad_preview, media_type="text/html")

admin = create_admin(app, engine)

app.include_router(api_router, prefix=settings.API_V1_STR)

from app.services.request_metrics import RequestMetricsMiddleware, instrument_engine
instrument_engine(engine.sync_engine)
app.add_middleware(RequestMetricsMiddleware, slow_ms=1000)


@app.middleware('http')
async def protect_private_library(request, call_next):
    from fastapi.responses import JSONResponse
    path = request.url.path.lower()
    if path.startswith(('/data/', '/@fs/', '/src/', '/.git', '/.env')):
        return JSONResponse({'detail': 'Not found'}, status_code=404)
    response = await call_next(request)
    if any(path.startswith(settings.API_V1_STR + '/' + name) for name in
           ('library-access', 'equipment-library', 'cad-library', 'curated-library',
            'cabinet-templates', 'device-library', 'catalog-prices')):
        response.headers['Cache-Control'] = 'private, no-store'
        response.headers['Vary'] = 'Authorization, Cookie, Origin'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response
# app.include_router(websocket_router, prefix="/ws")

@app.get("/")
async def root():
    return RedirectResponse(url="/admin", status_code=302)

@app.get("/health")
async def health_check():
    return {"status": "ok"}
