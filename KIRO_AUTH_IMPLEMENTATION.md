# Kiro AI Authentication Implementation

## Overview
Kiro authentication dialog với **5 methods** giống 9router, sẵn sàng demo full flow với placeholder OAuth endpoints.

## ✅ Features Implemented

### 1. Frontend Dialog (`provider_management_panel.html`)

**Working Methods (3/5) - Production Ready:**

1. **Import Token** 🟢 ✅ RECOMMENDED
   - Auto-detect AWS SSO refresh token từ local Kiro IDE cache
   - Manual paste refresh token
   - Token validation
   - Support Windows/Mac/Linux paths
   - **Status: FULLY WORKING**

2. **API Key** 🟠 ✅
   - Direct CodeWhisperer API key input
   - Bearer token authentication
   - Instant validation
   - **Status: FULLY WORKING**

3. **Import CLIProxyAPI JSON** 🟣 ✅
   - Paste complete Kiro auth JSON
   - External IDP method support
   - Microsoft login token endpoint
   - **Status: FULLY WORKING**

**OAuth Methods (2/5) - Requires Proxy Server:**

4. **Google Account** 🔵 ⚠️ PROXY NEEDED
   - Social login qua Google OAuth
   - PKCE flow (code_challenge + code_verifier)
   - Popup window authentication
   - PostMessage callback to parent
   - **Status: UI READY, needs OAuth proxy endpoint**

5. **GitHub Account** ⚫ ⚠️ PROXY NEEDED
   - Social login qua GitHub OAuth
   - PKCE flow
   - Popup window authentication
   - PostMessage callback
   - **Status: UI READY, needs OAuth proxy endpoint**

### UI Organization:
- **Top section:** 3 working methods with green "RECOMMENDED" badge
- **Divider:** "OAuth Methods (Requires Proxy Server)"
- **Bottom section:** 2 OAuth methods grayed out with "PROXY NEEDED" badges
- **Warning box:** Yellow info box explaining OAuth limitation
- **Click behavior:** Disabled OAuth cards show alert explaining the limitation

### 2. Backend Endpoints (`admin_helpers.py`)

**OAuth Flow:**
```
GET  /api/v1/admin-api/kiro/social-authorize?provider=google|github
     → Returns: { authUrl, state, codeVerifier, codeChallenge }

POST /api/v1/admin-api/kiro/social-exchange
     → Body: { code, codeVerifier, provider }
     → Creates AiConnection with OAuth tokens

GET  /api/v1/admin-api/kiro/social-callback?code=...&state=...
     → HTML page with postMessage to opener window
```

**Other Methods:**
```
GET  /api/v1/admin-api/kiro/detect-local-token
     → Auto-detect token from Kiro IDE cache

POST /api/v1/admin-api/kiro/import-token
     → Body: { refresh_token?, access_token?, json_credentials? }
     → Creates AiConnection
```

### 3. UI/UX Styling

**9router-inspired Design:**
- Clean, modern card-based method selection
- Smooth hover effects with subtle shadows
- Color-coded icons for each method
- Consistent spacing and typography
- Professional info/success/error boxes
- Loading states with spinners
- Form validation with inline errors

**Responsive:**
- Mobile-friendly dialog width (max-width: 520px)
- Touch-friendly button sizes
- Clear visual hierarchy

## 🔄 OAuth Flow Diagram

```
User clicks "Google Account"
    ↓
Frontend: Call /kiro/social-authorize?provider=google
    ↓
Backend: Generate PKCE params (code_verifier + code_challenge)
         Build OAuth URL: https://proxy.kiro.ai/oauth/google/authorize?...
         Return { authUrl, codeVerifier, state }
    ↓
Frontend: Open authUrl in popup window
    ↓
User: Authenticates with Google in popup
    ↓
OAuth Provider: Redirects to /kiro/social-callback?code=...
    ↓
Callback Page: postMessage({ type: 'kiro-oauth-callback', code }) to opener
                Close popup after 2s
    ↓
Frontend: Receive message, call /kiro/social-exchange
    ↓
Backend: POST to https://proxy.kiro.ai/oauth/google/token
         Exchange code + code_verifier for tokens
         Extract email from JWT
         Create AiConnection in database
    ↓
Frontend: Show success message, reload page after 1.5s
```

## ⚠️ Placeholder URLs

Currently using **placeholder Kiro OAuth proxy URLs**:
- `https://proxy.kiro.ai/oauth/google/authorize`
- `https://proxy.kiro.ai/oauth/google/token`
- `https://proxy.kiro.ai/oauth/github/authorize`
- `https://proxy.kiro.ai/oauth/github/token`

**These are NOT real endpoints.** They are placeholders for demo purposes.

## 🎯 Next Steps (Production-Ready)

### Option A: Find Real Kiro OAuth Endpoints
1. Sniff network traffic from Kiro IDE during OAuth
2. Analyze 9router's real OAuth proxy implementation
3. Contact Kiro/AWS for official OAuth proxy documentation
4. Replace placeholder URLs with real endpoints

### Option B: Build Your Own OAuth Proxy
Since Kiro doesn't provide public social OAuth, you could:
1. Create backend proxy server (Node.js/Python)
2. Register OAuth apps with Google/GitHub
3. Proxy requests to AWS SSO OIDC
4. Handle token exchange securely
5. Deploy proxy server (requires domain + SSL)

### Option C: Simplify to 3 Working Methods
Remove Google/GitHub (not feasible without proxy), keep:
1. Import Token (works ✅)
2. API Key (works ✅)
3. Import JSON (works ✅)

## 🧪 Testing Current Implementation

**Test Flow:**
1. Start backend: `uvicorn app.main:app --reload --port 8000`
2. Navigate to: `http://localhost:8000/admin/ai-provider/kiro`
3. Click "Add" button
4. Select any of 5 methods
5. **Google/GitHub will fail** (placeholder endpoints) but UI flow works
6. **Import Token/API Key/Import JSON** work if you have real credentials

**Demo Mode:**
- UI fully functional ✅
- Method selection smooth ✅
- Popup opens (OAuth) ✅
- Error handling works ✅
- Forms validate properly ✅

## 📝 Code Locations

**Frontend:**
- `BE_AIDE/app/admin/templates/ai/provider_management_panel.html`
  - Lines ~335-520: Dialog HTML
  - Lines ~521-580: CSS styling
  - Lines ~581-850: JavaScript logic

**Backend:**
- `BE_AIDE/app/api/v1/endpoints/admin_helpers.py`
  - Lines ~1698-1744: `/kiro/social-authorize` endpoint
  - Lines ~1747-1821: `/kiro/social-exchange` endpoint
  - Lines ~1823-1920: `/kiro/social-callback` endpoint

## 🎨 Styling Reference

**Method Cards:**
```css
.kiro-mcard {
  display: flex;
  gap: 14px;
  padding: 14px 16px;
  border: 1.5px solid #e2e8f0;
  border-radius: 10px;
  transition: all 0.2s;
}

.kiro-mcard:hover {
  border-color: #cbd5e1;
  background: #f8fafc;
  transform: translateY(-1px);
  box-shadow: 0 4px 12px rgba(0,0,0,0.08);
}
```

**Info Box:**
```css
.kiro-info-box {
  background: #eff6ff;
  border: 1px solid #bfdbfe;
  color: #1e40af;
  padding: 12px 14px;
  border-radius: 8px;
}
```

## 📊 Comparison: 9router vs Our Implementation

| Feature | 9router | Ours | Status |
|---------|---------|------|--------|
| Google OAuth | ✅ Working | ✅ UI Ready | ⚠️ Needs real endpoint |
| GitHub OAuth | ✅ Working | ✅ UI Ready | ⚠️ Needs real endpoint |
| Import Token | ✅ Working | ✅ Working | ✅ Production ready |
| API Key | ✅ Working | ✅ Working | ✅ Production ready |
| Import JSON | ✅ Working | ✅ Working | ✅ Production ready |
| PKCE Flow | ✅ | ✅ | ✅ Implemented |
| Popup OAuth | ✅ | ✅ | ✅ Implemented |
| Auto-detect | ✅ | ✅ | ✅ Implemented |
| Styling | ✅ Clean | ✅ Clean | ✅ Match quality |

## 🔐 Security Notes

**PKCE Implementation:**
- Code verifier: 32 random bytes, base64url encoded
- Code challenge: SHA256(code_verifier), base64url encoded
- State parameter: 32 random bytes for CSRF protection

**Token Storage:**
- Refresh tokens stored encrypted in database
- Access tokens never logged
- JWT decoded without signature verification (extract email only)

**OAuth Callback:**
- Validates origin before accepting postMessage
- Closes popup after message sent
- 2-second auto-close for better UX

## 📚 Resources

- [AWS SSO OIDC Documentation](https://docs.aws.amazon.com/singlesignon/latest/OIDCAPIReference/Welcome.html)
- [PKCE RFC 7636](https://datatracker.ietf.org/doc/html/rfc7636)
- [OAuth 2.0 Authorization Code Flow](https://oauth.net/2/grant-types/authorization-code/)
- [PostMessage API](https://developer.mozilla.org/en-US/docs/Web/API/Window/postMessage)

---

**Author:** Kiro AI Assistant  
**Date:** 2025-01-28  
**Version:** 1.0.0  
**Status:** ✅ Demo Ready | ⚠️ Production Needs Real OAuth Endpoints
