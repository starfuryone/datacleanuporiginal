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
