from fastapi import FastAPI, Request, Response, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
import uuid
import os
from datetime import datetime

# Initialize FastAPI
app = FastAPI(
    title="DataCleanup API",
    description="Clean messy spreadsheets in seconds",
    version="1.0.0"
)

# Rate limiter
limiter = Limiter(key_func=get_remote_address)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(SlowAPIMiddleware)

# Import settings after FastAPI initialization
try:
    from src.core.config import settings
    
    # CORS - strict allowlist with enhanced security
    allowed_origins = [
        "https://datacleanup.pro",
        "https://www.datacleanup.pro",
        f"https://{settings.SPACES_BUCKET}.{settings.SPACES_REGION}.digitaloceanspaces.com"
    ]
except ImportError:
    # Fallback if config not available yet
    allowed_origins = [
        "https://datacleanup.pro",
        "https://www.datacleanup.pro"
    ]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=[
        "Content-Type", 
        "Authorization", 
        "X-Request-ID",
        "Accept",
        "Accept-Language",
        "Accept-Encoding",
        "Cache-Control"
    ],
    expose_headers=["X-Request-ID"],
    max_age=86400,
)

# Request ID middleware with enhanced logging
@app.middleware("http")
async def add_request_id_and_logging(request: Request, call_next):
    # Use Nginx-provided request ID if available, otherwise generate new one
    request_id = request.headers.get("X-Request-ID", str(uuid.uuid4()))
    request.state.request_id = request_id
    
    # Enhanced logging with structured format
    client_ip = request.client.host if request.client else "unknown"
    user_agent = request.headers.get("user-agent", "unknown")
    
    print(f"🔍 [{request_id}] {request.method} {request.url.path} - Client: {client_ip}")
    
    start_time = datetime.utcnow()
    response = await call_next(request)
    process_time = (datetime.utcnow() - start_time).total_seconds()
    
    # Add headers
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Process-Time"] = str(process_time)
    
    # Log request completion with more detail
    status_emoji = "✅" if response.status_code < 400 else "❌" if response.status_code >= 500 else "⚠️"
    print(f"{status_emoji} [{request_id}] {response.status_code} - {process_time:.3f}s")
    
    return response

# Global exception handler for structured errors
@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    if isinstance(exc.detail, dict) and "code" in exc.detail:
        payload = exc.detail
    else:
        payload = {
            "code": f"HTTP_{exc.status_code}",
            "message": str(exc.detail)
        }
    
    payload["requestId"] = getattr(request.state, "request_id", "unknown")
    return JSONResponse(status_code=exc.status_code, content=payload)

# Health check
@app.get("/healthz")
async def health_check():
    return {
        "status": "healthy", 
        "timestamp": datetime.utcnow().isoformat(),
        "version": "1.0.0"
    }

# Include routers
try:
    from src.api.routes_upload import router as upload_router
    from src.api.routes_validate import router as validate_router  
    from src.api.routes_clean import router as clean_router
    from src.api.routes_payment import router as payment_router
    
    app.include_router(upload_router, prefix="/v1", tags=["upload"])
    app.include_router(validate_router, prefix="/v1", tags=["validate"])
    app.include_router(clean_router, prefix="/v1", tags=["clean"])
    app.include_router(payment_router, prefix="/v1", tags=["payment"])
    print("✅ All API routes loaded successfully")
    
except ImportError as e:
    print(f"⚠️  Some API routes not available: {e}")
    print("   Install missing dependencies with: pip install -r requirements.txt")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
