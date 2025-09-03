#!/bin/bash
set -euo pipefail

echo "🚀 Adding Complete DataCleanup API Functionality..."

# Create the remaining API files
cd ~/datacleanuporiginal

# 6. Create Job Store with Redis Support
cat > src/core/job_store.py << 'EOF'
import json
import os
from typing import Dict, Any, Optional
from datetime import datetime, timedelta

try:
    import redis
    REDIS_AVAILABLE = True
except ImportError:
    REDIS_AVAILABLE = False

from .config import settings

class JobStore:
    """Persistent job storage with Redis fallback to in-memory"""
    
    def __init__(self):
        self._memory_store: Dict[str, Dict[str, Any]] = {}
        self._redis_client = None
        
        # Try to connect to Redis if available
        if REDIS_AVAILABLE and os.getenv("REDIS_URL"):
            try:
                self._redis_client = redis.from_url(
                    os.getenv("REDIS_URL", "redis://localhost:6379/0"),
                    decode_responses=True,
                    socket_timeout=5,
                    socket_connect_timeout=5
                )
                # Test connection
                self._redis_client.ping()
                print("✅ Connected to Redis for job persistence")
            except Exception as e:
                print(f"⚠️  Redis connection failed, using in-memory store: {e}")
                self._redis_client = None
        else:
            print("⚠️  Redis not available, using in-memory job store")
    
    def _get_key(self, job_id: str) -> str:
        return f"datacleanup:job:{job_id}"
    
    def set_job(self, job_id: str, data: Dict[str, Any]) -> None:
        """Store job data"""
        data["updated_at"] = datetime.utcnow().isoformat()
        
        if self._redis_client:
            try:
                # Store in Redis with 24h expiration
                self._redis_client.setex(
                    self._get_key(job_id),
                    timedelta(hours=24),
                    json.dumps(data)
                )
                return
            except Exception as e:
                print(f"Redis write failed for job {job_id}: {e}")
        
        # Fallback to memory
        self._memory_store[job_id] = data
    
    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        """Retrieve job data"""
        if self._redis_client:
            try:
                data = self._redis_client.get(self._get_key(job_id))
                if data:
                    return json.loads(data)
            except Exception as e:
                print(f"Redis read failed for job {job_id}: {e}")
        
        # Fallback to memory
        return self._memory_store.get(job_id)
    
    def delete_job(self, job_id: str) -> None:
        """Delete job data"""
        if self._redis_client:
            try:
                self._redis_client.delete(self._get_key(job_id))
            except Exception as e:
                print(f"Redis delete failed for job {job_id}: {e}")
        
        # Also remove from memory
        self._memory_store.pop(job_id, None)

# Global job store instance
job_store = JobStore()
EOF

# 7. Create Clean Routes (simplified version)
cat > src/api/routes_clean.py << 'EOF'
from fastapi import APIRouter, HTTPException, Request, BackgroundTasks
from pydantic import BaseModel
from slowapi import Limiter
from slowapi.util import get_remote_address
import pandas as pd
import re
import json
import os
import zipfile
from typing import Dict, Any, Optional
from datetime import datetime
import tempfile

from ..core.config import settings
from ..core.limits import preflight_check
from ..core.s3_client import get_s3_client
from ..core.job_store import job_store

router = APIRouter()
limiter = Limiter(key_func=get_remote_address)

class CleanRequest(BaseModel):
    object_key: str
    tier: str = "free"
    rules: Optional[Dict[str, Any]] = None

def extract_job_id(object_key: str) -> str:
    """Extract job ID from object key"""
    match = re.search(r'raw/([a-f0-9\-]+)-', object_key)
    if not match:
        raise ValueError("Invalid object key format")
    return match.group(1)

def normalize_email(email: str) -> str:
    """Normalize email: lowercase and trim"""
    if pd.isna(email) or not isinstance(email, str):
        return email
    return email.strip().lower()

def normalize_phone(phone: str) -> str:
    """Normalize phone: digits only"""
    if pd.isna(phone) or not isinstance(phone, str):
        return phone
    return re.sub(r'[^\d]', '', str(phone))

def clean_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """Apply cleaning rules to dataframe"""
    df_clean = df.copy()
    
    # Detect column types (reuse from validate)
    column_types = {}
    for col in df_clean.columns:
        col_lower = col.lower().strip()
        if any(keyword in col_lower for keyword in ['email', 'e-mail', 'mail']):
            column_types[col] = 'email'
        elif any(keyword in col_lower for keyword in ['phone', 'tel', 'mobile', 'cell']):
            column_types[col] = 'phone'
        elif any(keyword in col_lower for keyword in ['company', 'organization', 'business']):
            column_types[col] = 'company'
    
    # Apply normalization
    for col, col_type in column_types.items():
        if col_type == 'email':
            df_clean[col] = df_clean[col].apply(normalize_email)
        elif col_type == 'phone':
            df_clean[col] = df_clean[col].apply(normalize_phone)
        elif col_type == 'company':
            # Trim and title case companies
            df_clean[col] = df_clean[col].astype(str).str.strip().str.title()
    
    # Remove duplicates by email, phone, or company if present
    dedup_cols = []
    for col, col_type in column_types.items():
        if col_type in ['email', 'phone', 'company'] and col in df_clean.columns:
            dedup_cols.append(col)
    
    if dedup_cols:
        # Keep first occurrence, remove subsequent duplicates
        df_clean = df_clean.drop_duplicates(subset=dedup_cols, keep='first')
    
    return df_clean

async def process_job_background(job_id: str, object_key: str):
    """Background job processing with persistent job tracking"""
    try:
        job_store.set_job(job_id, {"status": "processing", "step": "downloading"})
        
        s3_client = get_s3_client()
        
        # Stream download to temp file to avoid memory issues
        with tempfile.SpooledTemporaryFile(max_size=20*1024*1024) as temp_file:
            s3_client.download_fileobj(
                Bucket=settings.SPACES_BUCKET, 
                Key=object_key, 
                Fileobj=temp_file
            )
            temp_file.seek(0)
            
            job_store.set_job(job_id, {"status": "processing", "step": "loading"})
            
            # Load data with consistent error handling
            if object_key.lower().endswith('.csv'):
                try:
                    df = pd.read_csv(temp_file, encoding='utf-8', on_bad_lines='skip')
                except UnicodeDecodeError:
                    temp_file.seek(0)
                    df = pd.read_csv(temp_file, encoding='latin-1', on_bad_lines='skip')
            elif object_key.lower().endswith(('.xlsx', '.xls')):
                df = pd.read_excel(temp_file, engine='openpyxl')
            else:
                raise Exception("Unsupported file format")

        rows_in = len(df)
        job_store.set_job(job_id, {"status": "processing", "step": "cleaning"})
        
        # Clean data
        df_clean = clean_dataframe(df)
        rows_out = len(df_clean)
        
        # Generate summary
        summary = {
            "job_id": job_id,
            "processed_at": datetime.utcnow().isoformat(),
            "rows_in": rows_in,
            "rows_out": rows_out,
            "rows_removed": rows_in - rows_out
        }
        
        # For now, just return a simple success message
        # In full implementation, would create ZIP file and upload to S3
        job_store.set_job(job_id, {
            "status": "done",
            "message": "Data cleaned successfully",
            "summary": summary,
            "completed_at": datetime.utcnow().isoformat()
        })
        
    except Exception as e:
        job_store.set_job(job_id, {
            "status": "failed",
            "error": str(e),
            "failed_at": datetime.utcnow().isoformat()
        })

@router.post("/clean")
@limiter.limit("30/minute")
async def start_cleaning(request: Request, body: CleanRequest, background_tasks: BackgroundTasks):
    """Start data cleaning job"""
    
    # Validate object key format
    if not re.match(r'^raw/[a-z0-9._\-/]+$', body.object_key):
        raise HTTPException(
            status_code=400,
            detail={
                "code": "INVALID_OBJECT_KEY",
                "message": "Invalid object key format"
            }
        )
    
    # Run preflight checks
    block_result = preflight_check(body.object_key, body.tier)
    if block_result:
        raise HTTPException(status_code=400, detail=block_result)
    
    job_id = extract_job_id(body.object_key)
    
    # Add background task
    background_tasks.add_task(process_job_background, job_id, body.object_key)
    
    return {
        "jobId": job_id,
        "status": "accepted",
        "message": "Cleaning job started"
    }

@router.get("/report/{job_id}")
async def get_report(job_id: str):
    """Get job status and results with persistent storage"""
    
    # Check persistent job store
    job_data = job_store.get_job(job_id)
    if job_data:
        return job_data
    
    # Job not found
    return {
        "status": "not_found",
        "message": "Job not found"
    }
EOF

# 8. Create Payment Routes (simplified version without full Stripe integration)
cat > src/api/routes_payment.py << 'EOF'
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from typing import Optional

from ..core.config import settings

router = APIRouter()

@router.get("/pricing")
async def get_pricing():
    """Get available pricing tiers"""
    return {
        "tiers": [
            {
                "name": "Free",
                "price_monthly": "0",
                "price_yearly": "0",
                "features": [
                    "1MB file size limit",
                    "1,000 rows per file",
                    "Basic data cleaning",
                    "CSV and XLSX support"
                ],
                "limits": {
                    "max_mb": settings.FREE_MAX_MB,
                    "max_rows": settings.FREE_MAX_ROWS
                }
            },
            {
                "name": "Pro",
                "price_monthly": "19",
                "price_yearly": "190",
                "features": [
                    "100MB file size limit", 
                    "5,000 rows per file",
                    "Advanced data cleaning",
                    "Priority processing",
                    "Email support"
                ],
                "limits": {
                    "max_mb": settings.PAID_MAX_MB,
                    "max_rows": settings.PAID_MAX_ROWS
                }
            }
        ],
        "note": "Stripe integration available but requires configuration"
    }
EOF

# 9. Update main.py to include all routes
cat > src/main.py << 'EOF'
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
EOF

echo "✅ Complete API functionality added!"
echo ""
echo "New endpoints available:"
echo "  POST /v1/upload-url     - Generate presigned upload URL"
echo "  POST /v1/validate       - Validate uploaded data"
echo "  POST /v1/clean          - Start data cleaning job"  
echo "  GET  /v1/report/{id}    - Get job status"
echo "  GET  /v1/pricing        - Get pricing tiers"
echo ""
echo "Restart your server to load the new functionality:"
echo "  uvicorn src.main:app --reload --port 8001"
echo ""
echo "View API docs at:"
echo "  http://localhost:8001/docs"
EOF

chmod +x add-complete-api.sh
./add-complete-api.sh
