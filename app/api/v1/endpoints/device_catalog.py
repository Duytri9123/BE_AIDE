from fastapi import APIRouter, Depends, Query, HTTPException
from fastapi.responses import FileResponse
from pathlib import Path
from urllib.parse import urlsplit
from starlette.concurrency import run_in_threadpool
from app.api.deps import get_current_active_user, get_current_admin_user
from app.services.device_catalog_browser import build_catalog_page, load_web_offers, load_supplier_items, load_catalog_items, load_catalog_documents, customer_catalog_page
from app.services.ai.device_price_resolver import CustomPriceStore
from app.services.pricebook_library_links import load_links, load_price_options

router = APIRouter()


def _is_equipment_pdf_price(row):
    if (row.get('source_kind') != 'supplier_pricebook' or not row.get('source_sha256')
            or type(row.get('price')) not in (int, float) or row['price'] <= 0
            or row.get('category') in {'CABLE', 'HAND_TOOL', 'PNEUMATIC'}):
        return False
    path = urlsplit(row.get('source_url') or '').path
    if path.lower().endswith('.pdf'):
        return True
    if path.startswith('/device-catalog/documents/'):
        document_id = path.rsplit('/', 1)[-1]
        if document_id and not any(char in document_id for char in ('..', '\\', '%')):
            storage = Path(__file__).resolve().parents[4] / 'storage/catalog-pricebooks'
            return (storage / f'{document_id}.pdf').is_file()
    return False


@router.get('/rows/{price_row_id}/design-projections')
async def design_projections(price_row_id: str, current_user=Depends(get_current_active_user)):
    def read():
        from app.services.library_catalog_information import source_rows
        from app.services.catalogtb_browser import browser_data
        from app.services.cad.price_device_projection import price_device_projections
        try:
            return price_device_projections(price_row_id, source_rows(), browser_data()['items'])
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc
    return await run_in_threadpool(read)

@router.get('/rows/{price_row_id}/detail')
async def row_detail(price_row_id:str,current_user=Depends(get_current_active_user)):
    def read():
        from app.services.library_catalog_information import source_rows
        from app.services.catalogtb_browser import browser_data
        from app.services.price_row_cad_detail import price_row_detail
        result=price_row_detail(price_row_id,source_rows(),browser_data()['items'])
        if result is None:raise HTTPException(404,'Không tìm thấy dòng giá.')
        return result
    return await run_in_threadpool(read)

@router.get('')
async def catalog(q: str='', brand: str='', category: str='', product_line: str='', equipment_catalog_id: str='', price_row_id: str='', skip: int=Query(0,ge=0),
                  limit: int=Query(30,ge=1,le=100), current_user=Depends(get_current_active_user)):
    def read():
        display_links = {}
        if equipment_catalog_id:
            from app.services.library_price_matching import device_configuration_links
            display_links = {**device_configuration_links(equipment_catalog_id), **load_price_options()}
        supplier_items = load_supplier_items()
        if not equipment_catalog_id:
            # The pricebook page displays the amounts printed in the source.
            # Seller offers and manually entered quote prices have separate uses.
            from app.services.net_catalog_prices import source_list_price_row
            supplier_items = [
                source_list_price_row(row) for row in supplier_items
                if _is_equipment_pdf_price(row)
            ]
        documents = load_catalog_documents()
        if not equipment_catalog_id:
            selected_urls = {row['source_url'] for row in supplier_items}
            documents = [doc for doc in documents if doc.get('url') in selected_urls]
        result=customer_catalog_page(build_catalog_page([], CustomPriceStore.list_all() if equipment_catalog_id else [],
                                  web_offers=load_web_offers() if equipment_catalog_id else (),
                                  supplier_items=supplier_items,catalog_items=load_catalog_items() if equipment_catalog_id else (),
                                  documents=documents,library_links={**display_links, **load_links()} if equipment_catalog_id else {},q=q,brand=brand,category=category,product_line=product_line,equipment_catalog_id=equipment_catalog_id,price_row_id=price_row_id,skip=skip,limit=limit))
        if not equipment_catalog_id:
            result['brands'] = [maker for maker in result['brands'] if maker.get('price_count', 0) > 0]
        if equipment_catalog_id:
            from app.services.library_price_matching import device_price_diagnostic
            result['price_diagnostic']=device_price_diagnostic(equipment_catalog_id)
            if not result['total']:
                from app.services.catalogtb_browser import browser_data
                from app.services.ai.takeoff_pricebook import published_rows
                from app.services.library_reference_prices import reference_rows
                device=next((d for d in browser_data()['items'] if d['id']==equipment_catalog_id),None)
                references=reference_rows(device,published_rows()) if device else []
                if references:
                    # Browse documented alternatives without asserting the
                    # source CAD has their model, ratings or physical geometry.
                    result=customer_catalog_page(build_catalog_page([],[],supplier_items=[{**r,'currency':'VND'} for r in references],
                        q=q,brand=brand,category=category,product_line=product_line,price_row_id=price_row_id,skip=skip,limit=limit))
                    result['price_diagnostic']={'status':'catalog_reference_prices','message':'Giá các mã trong catalog tham khảo dưới đây. Chọn mã, hãng và thông số theo từng dòng; đây chưa phải mã hoặc giá đã xác nhận cho CAD nguồn.'}
        return result
    return await run_in_threadpool(read)

@router.get('/documents/{document_id}')
async def source_pricebook(document_id:str,current_user=Depends(get_current_admin_user)):
    if document_id == 'hyundai-user-2026':
        path=Path(__file__).resolve().parents[4]/'storage/catalog-pricebooks/hyundai-user-2026.xlsx'
        if not path.is_file():raise HTTPException(404,'Chưa có tài liệu nguồn trên máy chủ này.')
        return FileResponse(path,media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',filename='Bang-gia-Hyundai-2026.xlsx')
    if document_id not in {'ls-2026-10-01','chint-2026','chint-dika-2026-06','himel-2026-06','abb-2026'}:raise HTTPException(404,'Không tìm thấy tài liệu.')
    path=Path(__file__).resolve().parents[4]/'storage/catalog-pricebooks'/f'{document_id}.pdf'
    if not path.is_file():raise HTTPException(404,'Chưa có tài liệu nguồn trên máy chủ này.')
    return FileResponse(path,media_type='application/pdf',filename=f'Bang-gia-{document_id}.pdf')
