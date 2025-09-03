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
