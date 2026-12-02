"""Customer-facing manufacturer portfolios and published selling-price records."""
import math
import json
import hashlib
from pathlib import Path
from app.services.ai.manufacturer_registry import manufacturer_categories, canonical_brand, CHECKED_DATE
from app.services.catalog_text import strip_accents
from app.services.customer_manufacturers import CUSTOMER_MANUFACTURERS

CATEGORY_LABELS = {
    'MCB':'MCB', 'MCCB':'MCCB', 'ACB':'ACB', 'RCBO':'RCBO', 'RCCB':'RCCB',
    'CONTACTOR':'Khởi động từ', 'THERMAL_RELAY':'Rơ le nhiệt', 'TIMER':'Timer',
    'ALTERNATING_RELAY':'Rơ le luân phiên', 'RELAY':'Rơ le', 'CT':'Biến dòng',
    'METER':'Đồng hồ đo', 'AMMETER':'Ampe kế', 'VOLTMETER':'Vôn kế',
    'MULTIMETER':'Đồng hồ đa năng', 'LIGHT':'Đèn báo', 'PILOT_LIGHT':'Đèn báo',
    'SELECTOR':'Công tắc chuyển mạch', 'FUSE':'Cầu chì', 'SPD':'Chống sét',
    'VFD':'Biến tần', 'ATS':'Chuyển nguồn', 'SHUNT_TRIP':'Cuộn cắt',
    'AUX_CONTACT':'Tiếp điểm phụ', 'UNDERVOLTAGE_RELEASE':'Cuộn thấp áp',
    'POWER_SUPPLY':'Bộ nguồn', 'TERMINAL':'Cầu đấu', 'PUSHBUTTON':'Nút nhấn',
    'ATS_CONTROLLER':'Bộ điều khiển ATS', 'CAPACITOR':'Tụ bù', 'CB':'Aptomat',
    'ELCB':'Aptomat chống rò', 'ENERGY_METER':'Công tơ điện', 'HMI':'Màn hình HMI',
    'IO':'Mô đun I/O', 'LEVEL_RELAY':'Rơ le mức', 'MOTOR_PROTECTION':'Bảo vệ động cơ',
    'OVERLOAD_RELAY':'Rơ le quá tải', 'PLC':'Bộ điều khiển PLC',
    'POWER_FACTOR_CONTROLLER':'Bộ điều khiển tụ bù', 'RCD':'Thiết bị chống rò',
    'SOFT_STARTER':'Khởi động mềm',
    'ACCESSORY':'Phụ kiện', 'CABLE':'Dây và cáp điện',
    'WIRING_ACCESSORY':'Công tắc và ổ cắm dân dụng',
    'SOCKET':'Ổ cắm và phích cắm', 'DISTRIBUTION_BOX':'Tủ phân phối',
    'FUSE_HOLDER':'Đế cầu chì', 'REACTOR':'Cuộn kháng',
    'PHASE_RELAY':'Rơ le bảo vệ pha', 'MOTOR_STARTER':'Bộ khởi động động cơ',
    'SELECTOR_SWITCH':'Công tắc chuyển mạch',
    'INTERLOCK':'Liên động cơ điện',
    'FAN':'Quạt thông gió',
    'EARTH_LEAKAGE_RELAY':'Rơ le bảo vệ dòng rò',
    'EARTH_FAULT_RELAY':'Rơ le bảo vệ chạm đất',
    'SELECTOR_SWITCH':'Công tắc chuyển mạch',
    'LIMIT_SWITCH':'Công tắc hành trình',
    'ENCLOSURE':'Vỏ tủ điện',
    'CABINET_LOCK':'Khóa tủ điện',
    'BUSBAR_SUPPORT':'Giá đỡ thanh cái',
    'VOLTAGE_STABILIZER':'Ổn áp',
    'CONTROLLER':'Bộ điều khiển',
}

CATEGORY_SYNONYMS = {
    'RCBO': ['rcbo', 'aptomat chong ro', 'at chong ro', 'cau dao chong ro', 'cb chong ro', 'chong ro', 'chong dong ro', 'chong giat', 'cb chong giat', 'at chong giat', 'bao ve qua tai va chong ro', 'elcb', 'rccb'],
    'RCCB': ['rccb', 'aptomat chong ro', 'at chong ro', 'cau dao chong ro', 'cb chong ro', 'chong ro', 'chong dong ro', 'chong giat', 'cb chong giat', 'at chong giat', 'rcbo', 'elcb'],
    'ELCB': ['elcb', 'aptomat chong ro', 'at chong ro', 'cau dao chong ro', 'cb chong ro', 'chong ro', 'chong dong ro', 'chong giat', 'cb chong giat', 'at chong giat', 'rcbo', 'rccb'],
    'MCB': ['mcb', 'aptomat tep', 'at tep', 'cau dao tu dong tep', 'cau dao tep', 'cb tep', 'aptomat'],
    'MCCB': ['mccb', 'aptomat khoi', 'at khoi', 'cau dao tu dong khoi', 'cau dao khoi', 'cb khoi', 'aptomat'],
    'ACB': ['acb', 'may cat khong khi', 'cau dao khong khi', 'may cat ha the'],
    'CONTACTOR': ['contactor', 'khoi dong tu', 'cong tac to', 'khoi'],
    'THERMAL_RELAY': ['thermal relay', 'ro le nhiet', 'relay nhiet', 'bao ve qua tai', 'overload relay', 'ro le qua tai'],
    'RELAY': ['relay', 'ro le', 'ro le trung gian', 'relay trung gian', 'intermediate relay'],
    'SPD': ['spd', 'chong set', 'chong set lan truyen', 'thiet bi chong set', 'surge protector', 'surge protection'],
    'VFD': ['vfd', 'bien tan', 'inverter'],
    'ATS': ['ats', 'chuyen nguon', 'bo chuyen nguon tu dong', 'automatic transfer switch'],
    'METER': ['meter', 'dong ho', 'dong ho do', 'dong ho da nang', 'cong to', 'multimeter', 'mfm', 'ampe ke', 'von ke'],
    'CT': ['ct', 'bien dong', 'bien dong do luong', 'current transformer', 'ti do luong'],
    'FUSE': ['fuse', 'cau chi', 'ruot chi'],
    'LIGHT': ['light', 'den bao', 'den bao pha', 'pilot light', 'indicator'],
    'PUSHBUTTON': ['pushbutton', 'nut nhan', 'nut an', 'push button'],
    'SELECTOR_SWITCH': ['selector switch', 'chuyen mach', 'cong tac chuyen mach', 'khoa chuyen mach'],
    'MOTOR_PROTECTION': ['motor protection', 'bao ve dong co', 'manual motor starter', 'mms'],
}

def label(code):
    return CATEGORY_LABELS.get(code, code.replace('_', ' '))

def load_web_offers():
    path=Path(__file__).resolve().parents[1]/'data/web_catalog_offers.json'
    return json.loads(path.read_text(encoding='utf8')).get('items',[]) if path.exists() else []

def load_supplier_items():
    path=Path(__file__).resolve().parents[1]/'data/supplier_pricebooks.json'
    from .reviewed_product_taxonomy import reviewed_price_row
    return [reviewed_price_row(r) for r in json.loads(path.read_text(encoding='utf8')).get('items',[])] if path.exists() else []

def load_catalog_items():
    path=Path(__file__).resolve().parents[1]/'data/external_product_information.json'
    return json.loads(path.read_text(encoding='utf8')).get('items',[]) if path.exists() else []

def load_catalog_documents():
    path=Path(__file__).resolve().parents[1]/'data/catalog_documents.json'
    return json.loads(path.read_text(encoding='utf8')).get('items',[]) if path.exists() else []

def customer_catalog_page(payload):
    """Allowlist commercial fields; never send sourcing intelligence to customers."""
    public = {key:payload[key] for key in ('categories','total','priced_total','checked_date','primary_key','skip','limit')}
    public['brands'] = [{'name':maker['name'], 'price_count':maker['price_count'],'product_count':maker.get('product_count',maker['price_count']),
                         'categories':[{'code':c['code'],'label':c['label']} for c in maker['categories']],
                         'priced_categories':maker.get('priced_categories', []),'catalog_categories':maker.get('catalog_categories',[])}
                        for maker in payload['brands']]
    fields = ('sku','item_name','name','brand','category','group','price','columns','cells',
              'specifications','model_key','effective_date','valid_until','edition','vat_status','updated_at',
              'checked_at','product_line','line_label','equipment_catalog_id','image_url')
    public['items'] = []
    for row in payload['items']:
        from .customer_equipment_information import customer_information_rows
        kind=row.get('information_kind') or ('pricebook' if row.get('source_kind')=='supplier_pricebook' else 'price_reference')
        clean=customer_information_rows([{**row,'information_kind':kind}],{'brand':row['brand']})[0]
        item = {key:row[key] for key in fields if key in row}
        for key in ('columns','cells','specifications','item_name','name','price','vat_status','vat_rate_percent'):
            if key in clean:item[key]=clean[key]
        item['id'] = hashlib.sha256(row['id'].encode()).hexdigest()[:24]
        item['information_kind']=row.get('information_kind') or ('pricebook' if row.get('source_kind')=='supplier_pricebook' else 'price_reference')
        # Preserve table grouping without disclosing supplier, URL or document page.
        identity = [row.get(k) for k in ('brand','group','source_url','edition','effective_date','valid_until','columns')]
        item['book_key'] = hashlib.sha256(json.dumps(identity,ensure_ascii=False).encode()).hexdigest()[:24]

        # Add CAD preview information if equipment_catalog_id exists
        if row.get('equipment_catalog_id'):
            item['cad_preview_url'] = f"/equipment-library/{row['equipment_catalog_id']}/preview"
            item['has_cad'] = True

        public['items'].append(item)
    return public

def build_catalog_page(priced_items, custom_prices, *, web_offers=(), supplier_items=(), catalog_items=(), documents=(), library_links=None, q='', brand='', category='', product_line='', equipment_catalog_id='', price_row_id='', skip=0, limit=30):
    rows = {}
    for item in priced_items:
        code = str(item.get('sku') or item.get('ma') or '').strip()
        maker = canonical_brand(item.get('brand_display') or item.get('brand'))
        source = item.get('source') or {}
        if not isinstance(source, dict): source = {'document':str(source)}
        entry = {'id':str(item.get('catalog_id') or maker+':'+code), 'sku':code,
                 'name':item.get('name') or item.get('n') or code, 'brand':maker,
                 'category':str(item.get('category') or item.get('t') or '').upper(),
                 'price':item.get('price') or item.get('g'), 'source_label':'Catalog nhà cung cấp',
                 'source_url':source.get('url'), 'updated_at':source.get('updated_at') or source.get('date'),
                 'price_note':'Giá theo catalog; xác nhận VAT và chiết khấu với nhà cung cấp.'}
        rows[(maker,code)] = entry
    for item in custom_prices:
        maker = canonical_brand(item.get('brand'))
        key = str(item.get('key') or '')
        code = str(item.get('sku') or (key if ':' not in key else ''))
        rows[(maker,code or key)] = {
            'id':'published:'+key, 'sku':code, 'name':item.get('name') or code,
            'brand':maker, 'category':str(item.get('category') or '').upper(),
            'price':item.get('price'), 'source_label':'Giá do quản trị cập nhật',
            'source_url':None, 'updated_at':item.get('updated_at'),
            'price_note':'Giá tham khảo; xác nhận VAT, chiết khấu và thời hạn áp dụng.'}
    for offer in web_offers:
        if offer.get('currency')!='VND' or not str(offer.get('source_url','')).startswith('https://') or not offer.get('sku') or not offer.get('checked_at'): continue
        rows[('web',offer['id'])] = {k:offer.get(k) for k in ('id','sku','name','brand','category','price','source_label','source_url','collection_url','checked_at','source_kind','price_note')}
        for key in ('specifications','columns','cells','group','vat_status'):
            if offer.get(key):rows[('web',offer['id'])][key]=offer[key]
        rows[('web',offer['id'])]['brand']=canonical_brand(offer.get('brand'))
        rows[('web',offer['id'])]['updated_at']=offer['checked_at']
    for item in supplier_items:
        if item.get('currency')!='VND' or not item.get('item_name') or not item.get('checked_at'):continue
        rows[('supplier',item['id'])]={k:item.get(k) for k in ('id','sku','item_name','name','brand','category','price','source_label','source_url','source_sha256','checked_at','source_kind','price_note','effective_date','valid_until','edition','vat_status','price_basis','vat_rate_percent','vat_rate_evidence','source_page','specifications','columns','cells','group','product_line','line_label','image_url','equipment_catalog_id','has_cad')}
        rows[('supplier',item['id'])]['updated_at']=item['checked_at']
    for item in catalog_items:
        if not item.get('sku') or not item.get('brand'):continue
        rows[('catalog',item['id'])]={**item,'information_kind':'manufacturer_catalog',
            'source_kind':'manufacturer_catalog','price':item.get('price'),
            'updated_at':item.get('checked_at')}
    from .pricebook_authority import filter_published_rows
    items = [row for row in filter_published_rows(rows.values()) if canonical_brand(row['brand']) in CUSTOMER_MANUFACTURERS
             and (row.get('sku') or row.get('item_name') or row.get('name'))]
    for row in items:
        from .net_catalog_prices import net_price_row
        row.update(net_price_row(row))
        price=row.get('price')
        if not isinstance(price,(int,float)) or isinstance(price,bool) or not math.isfinite(price) or price<=0:row['price']=None
        row['brand']=canonical_brand(row['brand'])
        row['item_name']=row.get('item_name') or row['sku'] or row['name']
        row['model_key']=row['brand']+'::'+row['item_name']
        row['equipment_catalog_id']=(library_links or {}).get(row['id']) or row.get('equipment_catalog_id')
        if row.get('equipment_catalog_id'):
            row['has_cad'] = True
        row.setdefault('group',label(row['category']))
        if not row.get('columns'):row['columns']=['Tên hàng','Thông tin','Giá bán']
        if not row.get('cells'):row['cells']=[row['item_name'],row.get('name') or row['item_name'],str(row['price']) if row['price'] is not None else '']
    makers = {name:{'name':name,'categories':[],'price_count':0} for name in CUSTOMER_MANUFACTURERS}
    for name, info in manufacturer_categories().items():
        name = canonical_brand(name)
        if name not in makers:continue
        makers[name] = {'name':name, 'categories':[
            {'code':code, 'label':label(code), 'source':evidence['source'], 'checked_date':evidence['checked_date']}
            for code,evidence in sorted(info['categories'].items())], 'price_count':0}
    for row in items:
        makers.setdefault(row['brand'], {'name':row['brand'], 'categories':[], 'price_count':0})
        makers[row['brand']]['product_count']=makers[row['brand']].get('product_count',0)+1
        if row['price'] is not None:makers[row['brand']]['price_count'] += 1
        if row['category'] not in {c['code'] for c in makers[row['brand']]['categories']}:
            makers[row['brand']]['categories'].append({'code':row['category'],'label':label(row['category']),
                'source':None,'checked_date':CHECKED_DATE})
    for document in documents:
        name=canonical_brand(document['brand'])
        if name not in makers:continue
        makers.setdefault(name,{'name':name,'categories':[],'price_count':0})
    for maker in makers.values():
        counts = {};priced_counts={}
        for row in items:
            if row['brand'] == maker['name']:
                counts[row['category']] = counts.get(row['category'], 0) + 1
                if row['price'] is not None:priced_counts[row['category']]=priced_counts.get(row['category'],0)+1
        maker['catalog_categories']=[{'code':code,'label':label(code),'product_count':count} for code,count in sorted(counts.items())]
        maker['priced_categories'] = [{'code':code,'label':label(code),'price_count':count} for code,count in sorted(priced_counts.items())]
    categories = sorted({i['category'] for i in items})
    normalize = lambda text: strip_accents(str(text)).casefold()
    query = normalize(q.strip())

    def category_filter_matches(req_cat, row_cat):
        if not req_cat:
            return True
        if row_cat == req_cat:
            return True
        # Cross-match earth leakage breakers if brand uses ELCB/RCCB for RCBO
        if req_cat == 'RCBO' and row_cat in {'ELCB', 'RCCB'}:
            return True
        if req_cat == 'ELCB' and row_cat in {'RCBO', 'RCCB'}:
            return True
        if req_cat in {'CB', 'APTOMAT'} and row_cat in {'MCB', 'MCCB', 'ACB', 'RCBO', 'RCCB', 'ELCB'}:
            return True
        return False

    def row_search_text(row):
        cat = row.get('category') or ''
        syns = ' '.join(CATEGORY_SYNONYMS.get(cat, []))
        lbl = label(cat)
        raw = ' '.join(str(row.get(k) or '') for k in ('sku','item_name','name','brand','category','group','specifications'))
        return normalize(f"{raw} {lbl} {syns}")

    filtered = [i for i in items if (not brand or i['brand']==canonical_brand(brand))
                and category_filter_matches(category, i.get('category'))
                and (not product_line or i.get('product_line')==product_line)
                and (not equipment_catalog_id or i.get('equipment_catalog_id')==equipment_catalog_id)
                and (not price_row_id or hashlib.sha256(i['id'].encode()).hexdigest()[:24]==price_row_id)
                and (not query or query in row_search_text(i))]
    filtered.sort(key=lambda row:(row['brand'],row.get('source_kind')!='supplier_pricebook',row.get('source_page') or 0))
    return {'brands':sorted(makers.values(),key=lambda m:m['name']),
            'categories':[{'code':c,'label':label(c)} for c in categories],
            'items':filtered[skip:skip+limit], 'total':len(filtered), 'priced_total':sum(row['price'] is not None for row in items),
            'documents':[d for d in documents if canonical_brand(d['brand']) in CUSTOMER_MANUFACTURERS
                         and (not brand or canonical_brand(d['brand'])==canonical_brand(brand))],
            'checked_date':CHECKED_DATE, 'primary_key':'item_name', 'skip':skip, 'limit':limit}
