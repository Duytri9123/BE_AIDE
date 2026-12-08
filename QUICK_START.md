# Quick Start - Kiro Authentication

## 🚀 Chạy Server

### 1. Install Dependencies (chỉ chạy 1 lần)

```bash
cd BE_AIDE
pip install -r requirements.txt --user
```

### 2. Start Server

```bash
cd BE_AIDE
python -m uvicorn app.main:app --reload --port 8000
```

### 3. Test Kiro Authentication

Mở browser:
```
http://localhost:8000/admin/ai-provider/kiro
```

Click **"Add"** → Chọn 1 trong 5 methods:

1. **AWS Builder ID** ⭐ - Recommended
2. **AWS IAM Identity Center** - Enterprise
3. **API Key** - Simple paste
4. **Import Token** - Auto-detect Kiro IDE
5. **Import CLIProxyAPI JSON** - Advanced

---

## 🔧 Troubleshooting

### Lỗi: `ModuleNotFoundError`

```bash
# Install thủ công các package thiếu:
pip install fastapi uvicorn[standard] sqlalchemy aiosqlite httpx pyjwt python-multipart jinja2 sqladmin bcrypt passlib cryptography itsdangerous pydantic-settings --user
```

### Lỗi: `Failed to start OAuth server`

- Port 35521 bị block → Tắt firewall hoặc allow port
- Hoặc dùng method khác (API Key, Import Token)

### Server không khởi động

```bash
# Kiểm tra Python version (cần >= 3.10)
python --version

# Kiểm tra port 8000 có bị chiếm không
netstat -ano | findstr :8000

# Kill process nếu cần
taskkill /PID <PID> /F
```

---

## 📚 Documentation

- **Full Implementation**: `KIRO_FINAL_IMPLEMENTATION.md`
- **Status Report**: `KIRO_AUTH_STATUS.md`
- **Technical Details**: `KIRO_AUTH_IMPLEMENTATION.md`

---

## ✅ Verification Checklist

Backend endpoints working:
- [ ] `GET /api/v1/admin-api/kiro/builder-id-start-oauth` → Returns oauth_url
- [ ] `POST /api/v1/admin-api/kiro/iam-start-oauth` → Returns oauth_url
- [ ] `GET /api/v1/admin-api/kiro/oauth-poll?state=...` → Returns poll status
- [ ] `GET /api/v1/admin-api/kiro/detect-local-token` → Auto-detects token
- [ ] `POST /api/v1/admin-api/kiro/import-token` → Creates connection

Frontend dialog working:
- [ ] Opens cleanly with 5 method cards
- [ ] AWS Builder ID shows OAuth flow UI
- [ ] AWS IAM Identity shows IDC URL + region inputs
- [ ] API Key shows textarea for bearer token
- [ ] Import Token shows auto-detect + manual paste
- [ ] Import JSON shows textarea for JSON credentials

---

**Updated:** 2025-01-28  
**Version:** 2.0.0 (FINAL)  
**Status:** ✅ Production Ready
