import pandas as pd
from openpyxl import load_workbook
from typing import Optional, Dict, Any
import tempfile
from .config import settings
from .s3_client import get_s3_client

def get_tier_limits(tier: str) -> Dict[str, int]:
    """Get size and row limits for tier"""
    if tier.lower() in ["free", "demo"]:
        return {
            "max_mb": settings.FREE_MAX_MB,
            "max_rows": settings.FREE_MAX_ROWS,
            "max_bytes": settings.FREE_MAX_MB * 1024 * 1024
        }
    else:  # paid/pro
        return {
            "max_mb": settings.PAID_MAX_MB,
            "max_rows": settings.PAID_MAX_ROWS,
            "max_bytes": settings.PAID_MAX_MB * 1024 * 1024
        }

def check_file_size(object_key: str, tier: str) -> Optional[Dict[str, Any]]:
    """Check file size via HEAD request"""
    s3 = get_s3_client()
    limits = get_tier_limits(tier)
    
    try:
        response = s3.head_object(Bucket=settings.SPACES_BUCKET, Key=object_key)
        file_size = response['ContentLength']
        
        if file_size > limits["max_bytes"]:
            return {
                "status": "blocked",
                "reason": "size_limit", 
                "message": f"File size {file_size/1024/1024:.1f}MB exceeds {limits['max_mb']}MB limit",
                "upgradeUrl": settings.UPGRADE_URL,
                "limits": limits,
                "observed": {"size_mb": file_size/1024/1024}
            }
        
        return None
    except Exception as e:
        raise Exception(f"Failed to check file size: {str(e)}")

def count_csv_rows(file_obj, max_rows: int) -> int:
    """Count CSV rows with true streaming, stop at max_rows"""
    file_obj.seek(0)
    
    try:
        # True streaming approach - don't load into pandas unless necessary
        if hasattr(file_obj, 'read'):
            # For file-like objects, count lines directly
            row_count = 0
            file_obj.readline()  # Skip header
            
            while row_count <= max_rows:
                line = file_obj.readline()
                if not line:
                    break
                # Simple heuristic: non-empty lines that aren't just whitespace
                if line.strip():
                    row_count += 1
            
            return row_count
        else:
            # Fallback to pandas chunking for complex cases
            row_count = 0
            chunk_iter = pd.read_csv(
                file_obj, 
                chunksize=1000,
                encoding='utf-8',
                on_bad_lines='skip'
            )
            
            for chunk in chunk_iter:
                row_count += len(chunk)
                if row_count > max_rows:
                    return row_count
            
            return row_count
    except UnicodeDecodeError:
        # Try with different encoding
        file_obj.seek(0)
        chunk_iter = pd.read_csv(
            file_obj,
            chunksize=1000, 
            encoding='latin-1',
            on_bad_lines='skip'
        )
        
        row_count = 0
        for chunk in chunk_iter:
            row_count += len(chunk)
            if row_count > max_rows:
                return row_count
                
        return row_count

def count_xlsx_rows(file_obj, max_rows: int) -> int:
    """Count XLSX rows with read-only mode, stop at max_rows"""
    file_obj.seek(0)
    
    try:
        workbook = load_workbook(file_obj, read_only=True, data_only=True)
        worksheet = workbook.active
        
        row_count = 0
        for row in worksheet.iter_rows():
            # Skip completely empty rows
            if any(cell.value is not None for cell in row):
                row_count += 1
            
            if row_count > max_rows:
                break
        
        workbook.close()
        return max(0, row_count - 1)  # Subtract header row
    except Exception as e:
        raise Exception(f"Failed to read XLSX: {str(e)}")

def check_row_count(object_key: str, tier: str) -> Optional[Dict[str, Any]]:
    """Check row count with streaming download to temp file"""
    s3 = get_s3_client()
    limits = get_tier_limits(tier)
    
    try:
        # Stream to temp file to avoid memory issues
        with tempfile.SpooledTemporaryFile(max_size=20*1024*1024) as temp_file:
            s3.download_fileobj(
                Bucket=settings.SPACES_BUCKET, 
                Key=object_key, 
                Fileobj=temp_file
            )
            temp_file.seek(0)
            
            # Determine file type from extension
            if object_key.lower().endswith('.csv'):
                row_count = count_csv_rows(temp_file, limits["max_rows"] + 1)
            elif object_key.lower().endswith(('.xlsx', '.xls')):
                row_count = count_xlsx_rows(temp_file, limits["max_rows"] + 1)
            else:
                raise Exception(f"Unsupported file type: {object_key}")
        
        if row_count > limits["max_rows"]:
            return {
                "status": "blocked",
                "reason": "row_limit",
                "message": f"File has {row_count:,} rows, exceeds {limits['max_rows']:,} limit",
                "upgradeUrl": settings.UPGRADE_URL,
                "limits": limits,
                "observed": {"rows": row_count}
            }
        
        return None
    except Exception as e:
        raise Exception(f"Failed to check row count: {str(e)}")

def preflight_check(object_key: str, tier: str) -> Optional[Dict[str, Any]]:
    """Run both size and row checks"""
    # First check size (faster)
    size_check = check_file_size(object_key, tier)
    if size_check:
        return size_check
    
    # Then check row count (requires download)  
    row_check = check_row_count(object_key, tier)
    if row_check:
        return row_check
    
    return None
