"""
Local OAuth Callback Server for Kiro AWS SSO flows.
Giống như OpenRouter: mở local HTTP server để nhận OAuth callback từ AWS.
"""
import asyncio
from typing import Optional, Dict
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
import threading

# In-memory storage cho OAuth results (state -> result)
_oauth_results: Dict[str, Dict] = {}
_server_thread: Optional[threading.Thread] = None
_httpd: Optional[HTTPServer] = None


class OAuthCallbackHandler(BaseHTTPRequestHandler):
    """HTTP handler cho OAuth callback từ AWS."""
    
    def log_message(self, format, *args):
        """Suppress default logging."""
        pass
    
    def do_GET(self):
        """Handle GET request từ AWS OAuth redirect."""
        global _oauth_results
        
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        
        state = params.get('state', [None])[0]
        code = params.get('code', [None])[0]
        error = params.get('error', [None])[0]
        
        if state:
            if error:
                _oauth_results[state] = {
                    'error': error,
                    'error_description': params.get('error_description', ['Unknown error'])[0]
                }
            elif code:
                _oauth_results[state] = {
                    'code': code,
                    'state': state
                }
        
        # Trả về HTML success page
        self.send_response(200)
        self.send_header('Content-type', 'text/html')
        self.end_headers()
        
        html = """
        <!DOCTYPE html>
        <html>
        <head>
            <meta charset="UTF-8">
            <title>Kiro OAuth Success</title>
            <style>
                body {
                    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
                    display: flex;
                    align-items: center;
                    justify-content: center;
                    height: 100vh;
                    margin: 0;
                    background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
                }
                .container {
                    background: white;
                    padding: 40px;
                    border-radius: 12px;
                    box-shadow: 0 10px 40px rgba(0,0,0,0.2);
                    text-align: center;
                    max-width: 400px;
                }
                .icon {
                    font-size: 64px;
                    margin-bottom: 20px;
                }
                h1 {
                    color: #16a34a;
                    margin: 0 0 10px 0;
                    font-size: 24px;
                }
                p {
                    color: #64748b;
                    margin: 0;
                    line-height: 1.6;
                }
                .error {
                    color: #dc2626;
                }
            </style>
        </head>
        <body>
            <div class="container">
        """
        
        if error:
            html += f"""
                <div class="icon">❌</div>
                <h1 class="error">Authentication Failed</h1>
                <p>{params.get('error_description', ['Unknown error'])[0]}</p>
            """
        else:
            html += """
                <div class="icon">✅</div>
                <h1>Authentication Successful!</h1>
                <p>Your Kiro credentials have been captured. You can close this window and return to the admin panel.</p>
            """
        
        html += """
            </div>
        </body>
        </html>
        """
        
        self.wfile.write(html.encode())


def _run_server(port: int):
    """Chạy HTTP server trong background thread."""
    global _httpd
    try:
        _httpd = HTTPServer(('127.0.0.1', port), OAuthCallbackHandler)
        _httpd.serve_forever()
    except Exception as e:
        print(f"OAuth server error: {e}")


async def start_local_oauth_server(port: int, state: str) -> bool:
    """
    Start local HTTP server để nhận OAuth callback.
    Returns True nếu server start thành công.
    """
    global _server_thread, _httpd, _oauth_results
    
    # Initialize result storage
    _oauth_results[state] = None
    
    # Stop existing server nếu có
    if _httpd:
        try:
            _httpd.shutdown()
        except:
            pass
    
    # Start new server trong background thread
    try:
        _server_thread = threading.Thread(target=_run_server, args=(port,), daemon=True)
        _server_thread.start()
        await asyncio.sleep(0.5)  # Đợi server start
        return True
    except Exception as e:
        print(f"Failed to start OAuth server: {e}")
        return False


async def get_oauth_result(state: str) -> Optional[Dict]:
    """
    Get OAuth result cho state token.
    Returns None nếu chưa có result (pending).
    Returns dict với 'code' hoặc 'error' khi có result.
    """
    global _oauth_results
    return _oauth_results.get(state)


def cleanup_oauth_result(state: str):
    """Cleanup OAuth result sau khi đã xử lý xong."""
    global _oauth_results
    if state in _oauth_results:
        del _oauth_results[state]
