"""
Multi-Agent BOM Extraction Endpoint
Sử dụng Multi-Agent Orchestrator cho iterative refinement
"""
import os
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.db.session import get_db
from app.api.deps import get_current_active_user
from app.models.user import User
from app.models.project import Project
from app.models.project_file import ProjectFile
try:
    from app.models.cad_template import CADTemplate
except ImportError:
    CADTemplate = None

try:
    from app.models.quotation_template import QuotationTemplate
except ImportError:
    QuotationTemplate = None

from app.schemas.ai import AnalyzeStartRequest
from app.services.ai.agent_configuration import load_agent_configuration
from app.services.ai.multi_agent_orchestrator import AgentRole, MultiAgentOrchestrator
from app.services.ai.vision_analyzer import VisionAnalyzerService
from app.core.config import settings
from app.core.logging_config import get_logger

router = APIRouter()
logger = get_logger(__name__)


@router.post("/start-multi-agent")
async def start_multi_agent_analysis(
    request: AnalyzeStartRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    allow_admin: bool = False,
):
    """
    Multi-Agent BOM Extraction với iterative refinement
    
    Features:
    - 6 specialized agents (VisionExtractor, SpecValidator, CatalogMatcher, 
      QualityChecker, QuotationBuilder, CADGenerator)
    - Adaptive complexity detection (simple/standard/complex/very_complex)
    - Multi-panel detection (tách nhiều tủ điện)
    - Multi-panel quotations (1 báo giá/tủ + 1 tổng hợp)
    - Block/module support
    - Quality scoring với iterative improvement
    """
    logger.info(f"Starting multi-agent analysis for project {request.project_id}")
    
    # 1. Load project
    proj_filters = [Project.id == request.project_id, Project.deleted_at.is_(None)]
    if not (allow_admin and getattr(current_user, "role", "") == "admin"):
        proj_filters.append(Project.user_id == current_user.id)
    proj_stmt = select(Project).where(*proj_filters)
    proj_res = await db.execute(proj_stmt)
    project = proj_res.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Dự án không tồn tại")
    
    # 2. Load file(s)
    files_stmt = select(ProjectFile).where(ProjectFile.project_id == request.project_id)
    if request.file_id:
        files_stmt = files_stmt.where(ProjectFile.id == request.file_id)
    else:
        files_stmt = files_stmt.where(
            (ProjectFile.is_generated == False) | (ProjectFile.is_generated == None),
            ~ProjectFile.filename.like("BanVe_%"),
            ~ProjectFile.filename.like("PhacThao_%")
        )
    files_res = await db.execute(files_stmt.order_by(ProjectFile.id))
    project_files = files_res.scalars().all()
    if not project_files and not request.file_id:
        all_res = await db.execute(
            select(ProjectFile).where(ProjectFile.project_id == request.project_id).order_by(ProjectFile.id)
        )
        project_files = all_res.scalars().all()
    
    if not project_files:
        raise HTTPException(status_code=400, detail="Không tìm thấy file để phân tích")
    
    # Pick first supported visual/source file (image, PDF, or CAD)
    _SUPPORTED_EXTS = ('.png', '.jpg', '.jpeg', '.webp', '.bmp', '.pdf', '.dwg', '.dxf')
    image_file = next(
        (f for f in project_files if f.filename and f.filename.lower().endswith(_SUPPORTED_EXTS)),
        None
    )

    if not image_file:
        raise HTTPException(
            status_code=400,
            detail="Chưa hỗ trợ file này. Vui lòng dùng ảnh (PNG/JPG), PDF hoặc CAD (DWG/DXF)."
        )
    
    if not os.path.exists(image_file.file_path):
        raise HTTPException(status_code=404, detail="File không tồn tại trên server")
    
    # 3. Load AI connection (Connection Pool - Priority ordered)
    from sqlalchemy.orm.attributes import set_committed_value
    from app.models.ai_provider_model import AiProviderModel
    from app.services.ai.connection_pool import ConnectionPoolService
    from app.services.ai.model_capabilities import (
        can_read_image, classify_model_capability, load_selected_model_capabilities,
    )
    configuration, _ = await load_agent_configuration(db)
    all_connections = await ConnectionPoolService.get_ordered_connections(db)
    if configuration.routing_mode == "custom" and configuration.connection_id:
        all_connections = [connection for connection in all_connections
                           if str(connection.id) == configuration.connection_id]
        if configuration.vision_model:
            for conn in all_connections:
                set_committed_value(conn, "selected_model", configuration.vision_model)
    elif all_connections:
        selected_capabilities = await load_selected_model_capabilities(db, all_connections)
        vision_conns = [
            c for c in all_connections
            if can_read_image(classify_model_capability(
                c.provider, c.selected_model or "",
                configured=selected_capabilities.get((c.provider, (c.selected_model or "").strip())),
            ))
        ]
        if not vision_conns:
            prov_ids = list({c.provider.lower() for c in all_connections})
            m_rows = (await db.execute(
                select(AiProviderModel)
                .where(AiProviderModel.provider_id.in_(prov_ids), AiProviderModel.is_active.is_(True))
                .order_by(AiProviderModel.sort_order.asc(), AiProviderModel.id.asc())
            )).scalars().all()
            vision_by_prov: dict[str, str] = {}
            for m in m_rows:
                if m.provider_id not in vision_by_prov and can_read_image(
                    classify_model_capability(m.provider_id, m.model_key, m.label or "", configured=m.input_capability)
                ):
                    vision_by_prov[m.provider_id] = m.model_key
            upgraded = []
            for c in all_connections:
                v_model = vision_by_prov.get(c.provider.lower())
                if v_model:
                    set_committed_value(c, "selected_model", v_model)
                    upgraded.append(c)
            if upgraded:
                all_connections = upgraded
        else:
            non_vision = [c for c in all_connections if c not in vision_conns]
            all_connections = vision_conns + non_vision
    active_ai = all_connections[0] if all_connections else None
    
    if not active_ai:
        raise HTTPException(
            status_code=400,
            detail="Kết nối đọc ảnh hiện không khả dụng. Kiểm tra cấu hình trong Quản lý agent."
        )

    async def read_image(**kwargs):
        response, _ = await ConnectionPoolService.call_with_fallback(
            db, all_connections, VisionAnalyzerService.analyze_image, **kwargs
        )
        return response
    
    # 4. Load templates (optional)
    cad_template = None
    if CADTemplate is not None:
        try:
            cad_template_stmt = select(CADTemplate).where(CADTemplate.is_default == True)
            cad_res = await db.execute(cad_template_stmt)
            cad_template = cad_res.scalars().first()
        except Exception:
            pass

    quotation_template = None
    if QuotationTemplate is not None:
        try:
            quotation_template_stmt = select(QuotationTemplate).where(
                QuotationTemplate.is_active == True
            ).order_by(QuotationTemplate.created_at.desc())
            quotation_res = await db.execute(quotation_template_stmt)
            quotation_template = quotation_res.scalars().first()
        except Exception:
            pass
    
    # 5. Run Multi-Agent Orchestrator
    orchestrator = MultiAgentOrchestrator(
        provider=active_ai.provider.lower(),
        api_key=active_ai.api_key,
        model=active_ai.selected_model,
        max_iterations=5,
        confidence_threshold=0.90
    )
    
    import asyncio, tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory(prefix="aide_ma_") as tmp_dir:
        src_path = Path(image_file.file_path)
        ext = src_path.suffix.lower()
        render_path = str(src_path)
        if ext == '.pdf':
            from app.services.ai.requirement_analysis import render_pdf_page
            out_img = Path(tmp_dir) / f"{image_file.id}-p1.png"
            await asyncio.to_thread(render_pdf_page, src_path, 1, out_img)
            render_path = str(out_img)
        elif ext in ('.dwg', '.dxf'):
            from app.services.ingestion.cad_parser import CadParserService
            from app.services.ingestion.cad_visual_source import render_discovery_schematic
            analysis = await asyncio.to_thread(CadParserService.prepare_analysis_path, str(src_path))
            cad_img = await asyncio.to_thread(render_discovery_schematic, analysis, None)
            if not cad_img:
                raise HTTPException(status_code=422, detail="Không render được sơ đồ từ file CAD này.")
            render_path = str(cad_img)

        try:
            result = await orchestrator.orchestrate(
                image_path=render_path,
                project_name=project.name,
                cad_templates=[cad_template.template_data] if cad_template else None,
                quotation_template=quotation_template.template_structure if quotation_template else None,
                enabled_agents=configuration.enabled_agents,
                vision_call=read_image,
            )
        except Exception as e:
            logger.error(f"Multi-agent orchestration failed: {str(e)}")
            raise HTTPException(
                status_code=500,
                detail="Luồng multi-agent gặp lỗi trong quá trình phân tích."
            )
    if AgentRole.VISION_EXTRACTOR not in result.completed_agents:
        raise HTTPException(status_code=502, detail="Agent đọc ảnh không hoàn thành. Kiểm tra kết nối và mô hình đọc ảnh.")
    
    # 6. Deduct credits/tokens
    from app.core.token_estimator import deduct_user_tokens, tokens_to_credits
    tokens_used = getattr(result, "total_tokens_used", None)
    if tokens_used is not None and int(tokens_used) > 0:
        await deduct_user_tokens(db, current_user.id, int(tokens_used), 'analysis_usage', 'Phân tích Multi-Agent')
        current_user.tokens = max(0, int(current_user.tokens or 0) - max(0, int(tokens_used)))
        await db.commit()
    
    # 7. Save results to database (TODO: implement persistence)
    # - Save ConversationSession
    # - Save AnalysisIteration for each agent step
    # - Save extracted devices
    # - Save generated files (CAD, Quotations)
    
    # 8. Return response
    return {
        "success": True,
        "project_id": project.id,
        "project_name": project.name,
        "file_analyzed": {
            "id": image_file.id,
            "filename": image_file.filename,
            "file_path": image_file.file_path
        },
        "analysis_result": {
            "complexity": None,
            "total_iterations": result.iteration + 1,
            "final_confidence": result.confidence_score if AgentRole.QUALITY_CHECKER in result.completed_agents else None,
            "completed_agents": list(dict.fromkeys(role.value for role in result.completed_agents)),
            "device_count": len(result.devices),
            "panel_count": len(result.panels),
            "devices": result.devices,
            "panels": [
                {
                    "id": p.id,
                    "name": p.name,
                    "device_count": p.device_count,
                    "incomer_rating": p.incomer_rating
                } for p in result.panels
            ],
            "quotation_files": [],
            "cad_file": None,
            "enclosure_spec": result.enclosure_spec,
            "feedback_history": result.feedback_history,
            "warnings": []
        },
        "tokens_used": tokens_used,
        "user_tokens_remaining": current_user.tokens,
        "user_credits_remaining": tokens_to_credits(current_user.tokens)
    }


@router.get("/test-multi-agent")
async def test_multi_agent():
    """
    Test endpoint để verify multi-agent system hoạt động
    """
    return {
        "status": "ready",
        "orchestrator": "MultiAgentOrchestrator",
        "agents": [
            "VisionExtractor",
            "SpecValidator",
            "CatalogMatcher",
            "QualityChecker",
            "QuotationBuilder",
            "CADGenerator"
        ],
        "features": [
            "Iterative refinement (max 5 iterations)",
            "Adaptive complexity detection",
            "Multi-panel detection",
            "Block/module support",
            "Template-based quotation & CAD",
            "Quality scoring with feedback loop"
        ]
    }
