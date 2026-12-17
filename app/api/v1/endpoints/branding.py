from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.services.branding_service import (
    ALLOWED_EXTENSIONS,
    BRANDING_STORAGE_DIR,
    get_branding,
)

router = APIRouter()


@router.get("")
async def get_public_branding(db: AsyncSession = Depends(get_db)):
    """Trả về cấu hình logo & thương hiệu hiện tại cho Frontend Client App."""
    return await get_branding(db)


@router.get("/assets/{filename}")
async def serve_branding_asset(filename: str):
    """Phục vụ file ảnh/SVG logo đã upload bởi Admin."""
    clean_name = Path(filename).name
    if clean_name != filename or ".." in clean_name:
        raise HTTPException(status_code=400, detail="Tên tệp không hợp lệ.")
    ext = Path(clean_name).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=404, detail="Không tìm thấy tệp.")

    file_path = BRANDING_STORAGE_DIR / clean_name
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="Tệp logo không tồn tại.")

    return FileResponse(
        path=str(file_path),
        media_type=ALLOWED_EXTENSIONS[ext],
        headers={"Cache-Control": "public, max-age=86400"},
    )
