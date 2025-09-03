from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
import pandas as pd
import re
import json
import os
from typing import Dict, Any, List
import tempfile
import io

from ..core.config import settings
from ..core.limits import preflight_check
from ..core.s3_client import get_s3_client

router = APIRouter()

class ValidateRequest(BaseModel):
    object_key: str
    tier: str = "free"

def extract_job_id(object_key: str) -> str:
    """Extract job ID from object key"""
    # Extract from raw/{job_id}-filename.ext
    match = re.search(r'raw/([a-f0-9\-]+)-', object_key)
    if not match:
        raise ValueError("Invalid object key format")
    return match.group(1)

def validate_email(email: str) -> bool:
    """Basic email validation"""
    if pd.isna(email) or not isinstance(email, str):
        return False
    pattern = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
    return bool(re.match(pattern, email.strip().lower()))

def validate_phone(phone: str) -> bool:
    """Basic phone validation - digits only, length 9-15"""
    if pd.isna(phone) or not isinstance(phone, str):
        return False
    digits_only = re.sub(r'[^\d]', '', str(phone))
    return 9 <= len(digits_only) <= 15

def detect_column_types(df: pd.DataFrame) -> Dict[str, str]:
    """Detect column types and roles"""
    column_types = {}
    
    for col in df.columns:
        col_lower = col.lower().strip()
        sample_values = df[col].dropna().head(10).astype(str)
        
        if any(keyword in col_lower for keyword in ['email', 'e-mail', 'mail']):
            column_types[col] = 'email'
        elif any(keyword in col_lower for keyword in ['phone', 'tel', 'mobile', 'cell']):
            column_types[col] = 'phone'  
        elif any(keyword in col_lower for keyword in ['company', 'organization', 'business']):
            column_types[col] = 'company'
        elif any(keyword in col_lower for keyword in ['name', 'first', 'last', 'full']):
            column_types[col] = 'name'
        elif any(keyword in col_lower for keyword in ['date', 'time', 'created', 'updated']):
            column_types[col] = 'date'
        elif sample_values.str.match(r'^\d+\.?\d*$').all():
            column_types[col] = 'numeric'
        else:
            column_types[col] = 'text'
    
    return column_types

def run_validation(df: pd.DataFrame) -> Dict[str, Any]:
    """Run comprehensive data validation"""
    total_rows = len(df)
    issues = {
        "missing_values": {},
        "invalid_emails": [],
        "invalid_phones": [], 
        "type_mismatches": [],
        "duplicates_by": {}
    }
    
    column_types = detect_column_types(df)
    
    # Check for missing values
    for col in df.columns:
        missing_count = df[col].isna().sum()
        if missing_count > 0:
            issues["missing_values"][col] = missing_count
    
    # Validate emails
    for col, col_type in column_types.items():
        if col_type == 'email':
            invalid_emails = 0
            for idx, email in df[col].items():
                if pd.notna(email) and not validate_email(email):
                    invalid_emails += 1
            if invalid_emails > 0:
                issues["invalid_emails"].append({
                    "column": col,
                    "count": invalid_emails
                })
    
    # Validate phones  
    for col, col_type in column_types.items():
        if col_type == 'phone':
            invalid_phones = 0
            for idx, phone in df[col].items():
                if pd.notna(phone) and not validate_phone(phone):
                    invalid_phones += 1
            if invalid_phones > 0:
                issues["invalid_phones"].append({
                    "column": col,
                    "count": invalid_phones
                })
    
    # Check for duplicates
    for col, col_type in column_types.items():
        if col_type in ['email', 'phone', 'company'] and col in df.columns:
            duplicates = df[col].dropna().duplicated().sum()
            if duplicates > 0:
                issues["duplicates_by"][col] = duplicates
    
    # Calculate KPIs
    total_issues = sum([
        len(issues["invalid_emails"]),
        len(issues["invalid_phones"]), 
        sum(issues["duplicates_by"].values())
    ])
    
    kpis = {
        "total_rows": total_rows,
        "duplicate_rate": sum(issues["duplicates_by"].values()) / total_rows if total_rows > 0 else 0,
        "error_rate": total_issues / total_rows if total_rows > 0 else 0,
        "completeness": 1 - (sum(issues["missing_values"].values()) / (total_rows * len(df.columns))) if total_rows > 0 else 1
    }
    
    return {
        "rowsIn": total_rows,
        "columnTypes": column_types,
        "issues": issues,
        "kpis": kpis
    }

def aggregate_chunk_results(chunk_results: List[Dict[str, Any]], total_rows: int) -> Dict[str, Any]:
    """Aggregate validation results from multiple chunks"""
    if not chunk_results:
        return {"rowsIn": 0, "issues": {}, "kpis": {}}
    
    # Aggregate issues across chunks
    aggregated_issues = {
        "missing_values": {},
        "invalid_emails": [],
        "invalid_phones": [],
        "type_mismatches": [],
        "duplicates_by": {}
    }
    
    # Sum up column types (use first chunk as reference)
    column_types = chunk_results[0].get("columnTypes", {})
    
    # Aggregate missing values
    for chunk in chunk_results:
        for col, count in chunk.get("issues", {}).get("missing_values", {}).items():
            aggregated_issues["missing_values"][col] = aggregated_issues["missing_values"].get(col, 0) + count
    
    # Aggregate email/phone validation issues
    for chunk in chunk_results:
        aggregated_issues["invalid_emails"].extend(chunk.get("issues", {}).get("invalid_emails", []))
        aggregated_issues["invalid_phones"].extend(chunk.get("issues", {}).get("invalid_phones", []))
    
    # Aggregate duplicates (approximate)
    for chunk in chunk_results:
        for col, count in chunk.get("issues", {}).get("duplicates_by", {}).items():
            aggregated_issues["duplicates_by"][col] = aggregated_issues["duplicates_by"].get(col, 0) + count
    
    # Calculate aggregated KPIs
    total_issues = sum([
        len(aggregated_issues["invalid_emails"]),
        len(aggregated_issues["invalid_phones"]), 
        sum(aggregated_issues["duplicates_by"].values())
    ])
    
    kpis = {
        "total_rows": total_rows,
        "duplicate_rate": sum(aggregated_issues["duplicates_by"].values()) / total_rows if total_rows > 0 else 0,
        "error_rate": total_issues / total_rows if total_rows > 0 else 0,
        "completeness": 1 - (sum(aggregated_issues["missing_values"].values()) / (total_rows * len(column_types))) if total_rows > 0 and column_types else 1
    }
    
    return {
        "rowsIn": total_rows,
        "columnTypes": column_types,
        "issues": aggregated_issues,
        "kpis": kpis
    }

@router.post("/validate")
async def validate_data(request: Request, body: ValidateRequest):
    """Validate uploaded data file"""
    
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
    s3_client = get_s3_client()
    
    try:
        # True streaming approach - don't read entire file into memory
        response = s3_client.get_object(Bucket=settings.SPACES_BUCKET, Key=body.object_key)
        
        # Stream processing based on file type
        if body.object_key.lower().endswith('.csv'):
            # Stream CSV processing with chunking
            stream = io.TextIOWrapper(response['Body'], encoding='utf-8', newline='')
            
            # Process in chunks to avoid memory issues
            chunk_results = []
            total_rows = 0
            
            try:
                for chunk in pd.read_csv(stream, chunksize=10000, on_bad_lines='skip'):
                    total_rows += len(chunk)
                    # Run validation on chunk
                    chunk_result = run_validation(chunk)
                    chunk_results.append(chunk_result)
                    
                    # Stop if we've processed enough for validation
                    if total_rows > 50000:  # Reasonable sample size
                        break
            except UnicodeDecodeError:
                # Retry with different encoding
                response = s3_client.get_object(Bucket=settings.SPACES_BUCKET, Key=body.object_key)
                stream = io.TextIOWrapper(response['Body'], encoding='latin-1', newline='')
                
                chunk_results = []
                total_rows = 0
                for chunk in pd.read_csv(stream, chunksize=10000, on_bad_lines='skip'):
                    total_rows += len(chunk)
                    chunk_result = run_validation(chunk)
                    chunk_results.append(chunk_result)
                    
                    if total_rows > 50000:
                        break
            
            # Aggregate chunk results
            validation_result = aggregate_chunk_results(chunk_results, total_rows)
            
        elif body.object_key.lower().endswith('.xlsx'):
            # For XLSX, use streaming with read_only mode
            with tempfile.SpooledTemporaryFile(max_size=20*1024*1024) as temp_file:
                s3_client.download_fileobj(
                    Bucket=settings.SPACES_BUCKET, 
                    Key=body.object_key, 
                    Fileobj=temp_file
                )
                temp_file.seek(0)
                df = pd.read_excel(temp_file, engine='openpyxl')
                validation_result = run_validation(df)
                
        elif body.object_key.lower().endswith('.xls'):
            # Handle legacy XLS files with xlrd engine
            try:
                with tempfile.SpooledTemporaryFile(max_size=20*1024*1024) as temp_file:
                    s3_client.download_fileobj(
                        Bucket=settings.SPACES_BUCKET, 
                        Key=body.object_key, 
                        Fileobj=temp_file
                    )
                    temp_file.seek(0)
                    df = pd.read_excel(temp_file, engine='xlrd')
                    validation_result = run_validation(df)
            except ImportError:
                raise HTTPException(
                    status_code=400,
                    detail={
                        "code": "XLS_NOT_SUPPORTED",
                        "message": "Legacy .xls files require xlrd package. Please convert to .xlsx format or upload as .csv"
                    }
                )
        else:
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "UNSUPPORTED_FORMAT",
                    "message": "Only CSV and XLSX files are supported"
                }
            )
        
        # Save validation results  
        work_dir = os.path.join(settings.WORK_DIR, job_id)
        os.makedirs(work_dir, exist_ok=True)
        
        validation_file = os.path.join(work_dir, "validated.json")
        with open(validation_file, 'w') as f:
            json.dump(validation_result, f, indent=2)
        
        return {
            "status": "ok",
            "jobId": job_id,
            "validatedKey": f"work/{job_id}/validated.json",
            **validation_result
        }
        
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail={
                "code": "VALIDATION_FAILED", 
                "message": f"Failed to validate file: {str(e)}"
            }
        )
