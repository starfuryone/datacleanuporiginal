from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from slowapi import Limiter
from slowapi.util import get_remote_address
import uuid
import re
from datetime import datetime, timedelta

from ..core.config import settings
from ..core.limits import get_tier_limits
from ..core.s3_client import get_s3_client

router = APIRouter()
limiter = Limiter(key_func=get_remote_address)

class UploadURLRequest(BaseModel):
    filename: str
    tier: str = "free"
    content_type: str = "text/csv"

def validate_filename(filename: str) -> str:
    """Validate and sanitize filename with enhanced security"""
    # Remove path traversal attempts
    filename = filename.replace("../", "").replace("..\\", "").replace("./", "")
    
    # Remove any path separators
    filename = filename.replace("/", "_").replace("\\", "_")
    
    # Allow only safe characters (alphanumeric, dots, dashes, underscores)
    safe_filename = re.sub(r'[^a-zA-Z0-9._-]', '_', filename)
    
    # Ensure filename is not empty after sanitization
    if not safe_filename or safe_filename.startswith('.'):
        raise HTTPException(
            status_code=400,
            detail={
                "code": "INVALID_FILENAME",
                "message": "Filename contains invalid characters"
            }
        )
    
    # Check for dangerous extensions
    dangerous_extensions = ['.exe', '.bat', '.cmd', '.com', '.scr', '.pif', '.vbs', '.js', '.jar']
    if any(safe_filename.lower().endswith(ext) for ext in dangerous_extensions):
        raise HTTPException(
            status_code=400,
            detail={
                "code": "DANGEROUS_FILE_TYPE",
                "message": "File type not allowed for security reasons"
            }
        )
    
    # Ensure proper extension for data files
    if not safe_filename.lower().endswith(('.csv', '.xlsx', '.xls')):
        raise HTTPException(
            status_code=400,
            detail={
                "code": "INVALID_FILE_TYPE",
                "message": "Only CSV and XLSX files are supported"
            }
        )
    
    return safe_filename

@router.post("/upload-url")
@limiter.limit("30/minute")
async def create_upload_url(request: Request, body: UploadURLRequest):
    """Generate presigned POST URL for direct S3 upload"""
    
    # Validate filename
    safe_filename = validate_filename(body.filename)
    
    # Generate job ID and object key
    job_id = str(uuid.uuid4())
    object_key = f"raw/{job_id}-{safe_filename}"
    
    # Validate object key format
    if not re.match(r'^raw/[a-z0-9._\-/]+$', object_key):
        raise HTTPException(
            status_code=400,
            detail={
                "code": "INVALID_OBJECT_KEY",
                "message": "Invalid object key format"
            }
        )
    
    # Get tier limits
    limits = get_tier_limits(body.tier)
    
    # Set content type based on file extension
    if safe_filename.lower().endswith('.csv'):
        content_type = "text/csv"
    elif safe_filename.lower().endswith(('.xlsx', '.xls')):
        content_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        content_type = body.content_type
    
    s3_client = get_s3_client()
    
    try:
        # Generate presigned POST with enhanced security constraints
        presigned_post = s3_client.generate_presigned_post(
            Bucket=settings.SPACES_BUCKET,
            Key=object_key,
            Fields={
                "Content-Type": content_type,
                "x-amz-server-side-encryption": "AES256",
                "x-amz-tagging": f"tier={body.tier}&uploaded={datetime.utcnow().isoformat()}",
                "success_action_status": "201"  # Return 201 instead of 204 for better debugging
            },
            Conditions=[
                {"Content-Type": content_type},
                ["content-length-range", 1, limits["max_bytes"]],
                {"x-amz-server-side-encryption": "AES256"},
                ["starts-with", "$x-amz-tagging", f"tier={body.tier}"],
                {"key": object_key},  # Defense in depth - exact key match
                {"success_action_status": "201"}
            ],
            ExpiresIn=3600  # 1 hour
        )
        
        return {
            "postUrl": presigned_post['url'],
            "fields": presigned_post['fields'],
            "objectKey": object_key,
            "jobId": job_id,
            "maxBytes": limits["max_bytes"],
            "expiresAt": (datetime.utcnow() + timedelta(hours=1)).isoformat()
        }
        
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail={
                "code": "PRESIGN_FAILED",
                "message": f"Failed to generate upload URL: {str(e)}"
            }
        )
