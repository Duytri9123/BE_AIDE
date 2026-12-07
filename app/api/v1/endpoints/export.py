import asyncio
import os
from pathlib import Path
from typing import List, Optional, Annotated
from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.db.session import get_db
from app.api.deps import get_current_active_user
from app.models.user import User
from app.models.project import Project
from app.models.conversation_session import ConversationSession
import mimetypes
from app.core.config import settings
from app.core.constants import DEFAULT_PROJECT_NAME
from app.models.analysis_iteration import AnalysisIteration
from app.services.export.quotation_exporter import QuotationExporterService
from app.schemas.export import ExportRequest, ExportResponse

router = APIRouter()


class DesignCostRequest(BaseModel):
    project_id: int
    iteration_id: Optional[int] = None
    panel_code: str
    enclosure: Optional[dict] = None
    busbar_segments: Optional[List[dict]] = None
    copper_price_per_kg: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)


@router.post('/design-cost')
async def calculate_design_package_cost(payload: DesignCostRequest,
    db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_active_user)):
    project=(await db.execute(select(Project).where(Project.id==payload.project_id,
        Project.user_id==current_user.id))).scalar_one_or_none()
    if project is None:raise HTTPException(404,'Không tìm thấy dự án')
    iteration=None
    if payload.iteration_id is not None:
        iteration=(await db.execute(select(AnalysisIteration).join(ConversationSession,
            AnalysisIteration.session_id==ConversationSession.id).where(
            ConversationSession.project_id==project.id,AnalysisIteration.id==payload.iteration_id))).scalars().first()
        if iteration is None:raise HTTPException(404,'Không tìm thấy phiên bóc tách của dự án')
    from app.services.bom.customer_workbook_cost import calculate_design_cost
    import asyncio
    try:
        result=await asyncio.to_thread(calculate_design_cost,payload.model_dump(exclude={'project_id','iteration_id','panel_code'},exclude_none=True))
    except ValueError as error:raise HTTPException(422,str(error)) from error
    except (RuntimeError,TimeoutError) as error:raise HTTPException(503,str(error)) from error
    if iteration is not None and result.get('status')=='calculated':
        conf=dict(iteration.confidence_scores or {})
        calculations=dict(conf.get('design_cost_calculations') or {})
        calculations[payload.panel_code]=result
        conf['design_cost_calculations']=calculations
        from app.services.ai.procurement_review import apply_design_costs
        conf['quotation_rows']=apply_design_costs(conf.get('quotation_rows') or [],result,payload.panel_code)
        iteration.confidence_scores=conf
        await db.commit()
    return result

class MatchQuotationRequest(BaseModel):
    project_id: int
    default_brand: Optional[str] = None
    devices: Optional[List[dict]] = None
    preserve_rows: bool = False
    panel_pricebook: bool = False


class AssemblyAccessoryOptionsRequest(BaseModel):
    project_id: int
    accessory: dict
    brand: str = ''


class AssemblyAccessoryQuotationRequest(BaseModel):
    project_id: int
    iteration_id: Optional[int] = None
    devices: List[dict]
    quotation_rows: List[dict] = Field(default_factory=list)


@router.post('/assembly-accessory-quotation')
async def assembly_accessory_quotation(payload: AssemblyAccessoryQuotationRequest,
                                      db: AsyncSession = Depends(get_db),
                                      current_user: User = Depends(get_current_active_user)):
    owned = await db.scalar(select(Project.id).where(
        Project.id == payload.project_id, Project.user_id == current_user.id))
    if owned is None:
        raise HTTPException(status_code=404, detail='Không tìm thấy dự án')
    from app.services.ai.assembly_accessory_quotation import sync_accessory_quotation
    rows = await asyncio.to_thread(sync_accessory_quotation, payload.devices, payload.quotation_rows)
    if payload.iteration_id is not None:
        iteration = (await db.execute(select(AnalysisIteration).join(ConversationSession,
            ConversationSession.id == AnalysisIteration.session_id).where(
            AnalysisIteration.id == payload.iteration_id, ConversationSession.project_id == payload.project_id,
            ConversationSession.user_id == current_user.id))).scalar_one_or_none()
        if iteration is None:
            raise HTTPException(404, 'Không tìm thấy kết quả đang chỉnh sửa trong dự án.')
        iteration.ai_parsed_devices = payload.devices
        iteration.devices_after_validation = payload.devices
        iteration.confidence_scores = {**(iteration.confidence_scores or {}), 'quotation_rows': rows}
        await db.commit()
    return {'quotation_rows': rows}


@router.post('/assembly-accessory-options')
async def assembly_accessory_options(payload: AssemblyAccessoryOptionsRequest,
                                     db: AsyncSession = Depends(get_db),
                                     current_user: User = Depends(get_current_active_user)):
    owned = await db.scalar(select(Project.id).where(
        Project.id == payload.project_id, Project.user_id == current_user.id))
    if owned is None:
        raise HTTPException(status_code=404, detail='Không tìm thấy dự án')
    from app.services.ai.takeoff_pricebook import published_rows
    from app.services.ai.assembly_accessory_catalog import accessory_catalog_options
    choices = await asyncio.to_thread(accessory_catalog_options, payload.accessory, payload.brand, published_rows())
    return {'items': choices}

@router.post("/match-quotation")
async def match_quotation(
    payload: MatchQuotationRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Đối chiếu thiết bị bóc tách với dữ liệu Catalog các hãng."""
    devices = payload.devices or []
    if not devices:
        owned = await db.scalar(select(Project.id).where(
            Project.id == payload.project_id, Project.user_id == current_user.id))
        if owned is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy dự án")
        sess_stmt = select(ConversationSession).where(
            ConversationSession.project_id == payload.project_id
        ).order_by(ConversationSession.created_at.desc())
        sess_res = await db.execute(sess_stmt)
        session = sess_res.scalars().first()
        if session:
            iter_stmt = select(AnalysisIteration).where(
                AnalysisIteration.session_id == session.id
            ).order_by(AnalysisIteration.iteration_number.desc())
            iter_res = await db.execute(iter_stmt)
            latest_iter = iter_res.scalars().first()
            if latest_iter and latest_iter.ai_parsed_devices:
                devices = latest_iter.ai_parsed_devices

    if payload.preserve_rows or payload.panel_pricebook:
        owned = await db.scalar(select(Project.id).where(
            Project.id == payload.project_id, Project.user_id == current_user.id))
        if owned is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy dự án")
        if payload.panel_pricebook:
            from app.services.ai.panel_pricebook_selection import panel_pricebook_selections
            items = await asyncio.to_thread(panel_pricebook_selections, devices, payload.default_brand)
            return {"items": items}
        from app.services.ai.compatible_brand_selection import research_brand_replacements
        items, changed = await research_brand_replacements(devices, payload.default_brand, db)
        return {"items": items, "changed_count": changed}

    items = await asyncio.to_thread(QuotationExporterService.match_devices_multi_brand,
        devices=devices,
        default_brand=payload.default_brand or settings.DEFAULT_BRAND
    )

    return {"items": items}

class ExcelExportPayload(BaseModel):
    project_id: int
    iteration_id: Optional[int] = None
    brand_name: Optional[str] = None
    devices: Optional[List[dict]] = None
    proposals: Optional[List[dict]] = None
    vat_percent: Optional[float] = None
    manufacturer_discounts: dict[str, Annotated[float, Field(ge=0, le=100, allow_inf_nan=False)]] = Field(default_factory=dict)

@router.post("/excel")
async def export_excel_quotation(
    payload: ExcelExportPayload,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Xuất file Excel bảng báo giá dự toán thiết bị tủ điện."""
    # 1. Tìm thông tin dự án
    proj_stmt = select(Project).where(Project.id == payload.project_id)
    proj_res = await db.execute(proj_stmt)
    project = proj_res.scalar_one_or_none()
    project_name = project.name if project else DEFAULT_PROJECT_NAME

    if not project or project.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Không tìm thấy dự án")
    query = (select(AnalysisIteration).join(ConversationSession,
        AnalysisIteration.session_id == ConversationSession.id)
        .where(ConversationSession.project_id == payload.project_id))
    if payload.iteration_id is not None:
        query = query.where(AnalysisIteration.id == payload.iteration_id)
    latest = (await db.execute(query.order_by(AnalysisIteration.created_at.desc(),
        AnalysisIteration.id.desc()).limit(1))).scalars().first()
    if payload.iteration_id is not None and latest is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy phiên bóc tách của dự án")
    confidence = (latest.confidence_scores or {}) if latest else {}
    # A source takeoff can be quoted before CAD. Later design runs supply
    # enclosure, busbar and assembly details through the same quotation rows.
    devices = payload.devices or confidence.get('quotation_rows') or []
    if not devices and latest and latest.ai_parsed_devices:
        from app.services.ai.procurement_review import build_quotation_rows
        devices = build_quotation_rows(latest.ai_parsed_devices, {}, confidence.get('panels'), refresh_prices=False)
    elif devices and not any(d.get('row_type') for d in devices):
        from app.services.ai.procurement_review import build_quotation_rows
        devices = build_quotation_rows(devices, {}, confidence.get('panels'), refresh_prices=False)

    if not devices:
        raise HTTPException(status_code=400, detail="Không có dữ liệu thiết bị để tạo báo giá")
    from app.services.ai.device_facts import enrich_quotation_facts
    devices = enrich_quotation_facts(devices,
        confidence.get('design_devices') or (latest.ai_parsed_devices if latest else []) or [])

    # 3. Tạo file Excel
    file_path = QuotationExporterService.export(
        devices=devices,
        project_name=project_name,
        brand_preference=payload.brand_name or settings.DEFAULT_BRAND,
        proposals=payload.proposals,
        vat_percent=payload.vat_percent,
        manufacturer_discounts=payload.manufacturer_discounts,
    )

    if not os.path.exists(file_path):
        raise HTTPException(status_code=500, detail="Lỗi khi tạo file Excel báo giá")

    filename = Path(file_path).name
    abs_path = str(Path(file_path).resolve())
    return FileResponse(
        path=abs_path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=filename
    )

class SaveQuotationFilePayload(BaseModel):
    project_id: int
    iteration_id: Optional[int] = None
    brand_name: Optional[str] = None
    devices: List[dict]
    proposals: Optional[List[dict]] = None
    vat_percent: Optional[float] = None
    manufacturer_discounts: dict[str, Annotated[float, Field(ge=0, le=100, allow_inf_nan=False)]] = Field(default_factory=dict)

@router.post("/save-to-project")
async def save_quotation_to_project(
    payload: SaveQuotationFilePayload,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Lưu bảng báo giá thành một file Excel chính thức trong danh sách file dự án."""
    from app.models.project_file import ProjectFile

    proj_stmt = select(Project).where(Project.id == payload.project_id)
    proj_res = await db.execute(proj_stmt)
    project = proj_res.scalar_one_or_none()
    project_name = project.name if project else DEFAULT_PROJECT_NAME

    if not project or project.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Không tìm thấy dự án")
    source_iteration = None
    if payload.iteration_id is not None:
        source_iteration = (await db.execute(select(AnalysisIteration).join(ConversationSession,
            AnalysisIteration.session_id == ConversationSession.id).where(
                ConversationSession.project_id == project.id,
                AnalysisIteration.id == payload.iteration_id))).scalars().first()
        if source_iteration is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy phiên bóc tách của dự án")

    # Export to Excel file on server (da bao gom tinh toan thanh cai dong qua BusbarCalculatorService)
    file_path = QuotationExporterService.export(
        devices=payload.devices,
        project_name=project_name,
        brand_preference=payload.brand_name or settings.DEFAULT_BRAND,
        proposals=payload.proposals,
        vat_percent=payload.vat_percent,
        manufacturer_discounts=payload.manufacturer_discounts,
    )

    filename = os.path.basename(file_path)
    file_size = os.path.getsize(file_path)

    # Save record to ProjectFile
    new_file = ProjectFile(
        project_id=payload.project_id,
        filename=filename,
        file_path=file_path,
        file_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        file_size=file_size,
        is_generated=True
    )
    db.add(new_file)
    if source_iteration is not None:
        await db.flush()
        conf = dict(source_iteration.confidence_scores or {})
        conf['quotation_rows'] = payload.devices
        conf['quotation_file_id'] = new_file.id
        source_iteration.confidence_scores = conf

    # Saving a quotation must not silently fabricate a CAD sheet. The user
    # chooses source-backed cabinet and device drawings in the CAD workspace.

    await db.commit()
    await db.refresh(new_file)

    return {
        "success": True,
        "message": "Đã tạo và lưu file báo giá vào dự án thành công",
        "file": {
            "id": new_file.id,
            "project_id": new_file.project_id,
            "filename": new_file.filename,
            "file_size": new_file.file_size,
            "file_type": new_file.file_type,
            "created_at": new_file.created_at.isoformat() if new_file.created_at else None
        }
    }

@router.post("/quotation", response_model=ExportResponse)
async def export_quotation(
    request: ExportRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    """Xuất file báo giá theo yêu cầu ExportRequest, lấy dữ liệu từ phiên phân tích mới nhất."""
    try:
        project_id_int = int(str(request.project_id))
    except (ValueError, TypeError):
        project_id_int = 0

    proj_stmt = select(Project).where(Project.id == project_id_int)
    proj_res = await db.execute(proj_stmt)
    project = proj_res.scalar_one_or_none()
    project_name = project.name if project else DEFAULT_PROJECT_NAME

    if not project or project.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Không tìm thấy dự án")
    latest = (await db.execute(
        select(AnalysisIteration).join(ConversationSession, AnalysisIteration.session_id == ConversationSession.id)
        .where(ConversationSession.project_id == project_id_int)
        .order_by(ConversationSession.created_at.desc(), AnalysisIteration.iteration_number.desc()).limit(1)
    )).scalars().first()
    confidence = (latest.confidence_scores or {}) if latest else {}
    if (confidence.get('design_result') or {}).get('cad_status') != 'ready':
        raise HTTPException(status_code=409, detail="Cần tạo thiết kế thành công trước khi tải báo giá")
    devices = confidence.get('quotation_rows') or []
    if not devices:
        raise HTTPException(status_code=409, detail="Thiết kế chưa có danh mục báo giá đã lưu")

    file_path = QuotationExporterService.export(
        devices=devices,
        project_name=project_name,
        brand_preference=request.brand_preference or settings.DEFAULT_BRAND
    )
    filename = Path(file_path).name
    file_size = os.path.getsize(file_path)

    return ExportResponse(
        download_url=f"{settings.API_V1_STR}/export/download/{filename}",
        filename=filename,
        file_size=file_size
    )

@router.get("/download/{filename}")
async def download_file(filename: str):
    file_path = Path(settings.EXPORT_DIR) / filename
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="File không tồn tại")
    mime_type, _ = mimetypes.guess_type(filename)
    return FileResponse(
        path=str(file_path),
        media_type=mime_type or "application/octet-stream",
        filename=filename
    )
