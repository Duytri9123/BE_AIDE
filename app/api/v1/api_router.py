from fastapi import APIRouter, Depends
from app.api.library_access import require_library_access, library_entitlement
from .endpoints import analyze, analyze_multi_agent, bom, export, chat, user_library, auth, users, projects, devices, providers, admin_helpers, plans, payments, branding
from .endpoints import articles

api_router = APIRouter()
from app.api.v1.endpoints import task_control
api_router.include_router(task_control.router,prefix='/analyze',tags=['Analyze'])
from .endpoints import cad_agent
api_router.include_router(cad_agent.router, prefix='/cad-agent', tags=['CAD Agent'])
from .endpoints import notifications
api_router.include_router(notifications.router,prefix='/notifications',tags=['Notifications'])
from .endpoints import device_catalog
api_router.include_router(device_catalog.router, prefix="/device-catalog", tags=["Device Catalog"])
@api_router.get('/library-access',tags=['Library Access'])
async def library_access_status(access=Depends(library_entitlement)):
    return {**access, 'can_view': True, 'can_download': access['full_access']}
api_router.include_router(articles.router, prefix="/articles", tags=["Articles"])
from .endpoints import curated_library
api_router.include_router(curated_library.router, dependencies=[Depends(require_library_access)], prefix="/curated-library", tags=["Curated CAD Library"])
from .endpoints import cad_library
api_router.include_router(cad_library.router, dependencies=[Depends(require_library_access)], prefix="/cad-library", tags=["CAD Library"])
from .endpoints import cabinet_templates
api_router.include_router(cabinet_templates.router, dependencies=[Depends(require_library_access)], prefix="/cabinet-templates", tags=["Cabinet Templates"])
from .endpoints import catalog_prices
api_router.include_router(catalog_prices.router, dependencies=[Depends(require_library_access)], prefix="/catalog-prices", tags=["Catalog & Custom Prices"])
from .endpoints import equipment_library
api_router.include_router(equipment_library.router, dependencies=[Depends(require_library_access)], prefix="/equipment-library", tags=["Equipment Library 2026"])
from .endpoints import ads
api_router.include_router(ads.router, prefix="/ads", tags=["Ads"])

api_router.include_router(auth.router, prefix="/auth", tags=["Auth"])
api_router.include_router(branding.router, prefix="/branding", tags=["Branding"])
api_router.include_router(users.router, prefix="/users", tags=["Users"])
api_router.include_router(plans.router, prefix="/plans", tags=["Plans"])
api_router.include_router(payments.router, prefix="/payments", tags=["Payments"])
api_router.include_router(projects.router, prefix="/projects", tags=["Projects"])
api_router.include_router(devices.router, dependencies=[Depends(require_library_access)], prefix="/device-library", tags=["Devices"])
api_router.include_router(analyze.router, prefix="/analyze", tags=["Analyze"])
api_router.include_router(analyze_multi_agent.router, prefix="/analyze", tags=["Multi-Agent Analyze"])
api_router.include_router(bom.router, prefix="/bom", tags=["BOM"])
api_router.include_router(export.router, prefix="/export", tags=["Export"])
api_router.include_router(chat.router, prefix="/chat", tags=["Chat"])
from .endpoints import el_agent
api_router.include_router(el_agent.router, prefix='/chat/el', tags=['EL Agent'])
api_router.include_router(providers.router, prefix="/providers", tags=["Providers"])
api_router.include_router(user_library.router, prefix="/user-library", tags=["User Library"])
api_router.include_router(admin_helpers.router, tags=["Admin Helpers"])
api_router.include_router(admin_helpers.oauth_callback_router, tags=["Admin Helpers"])
