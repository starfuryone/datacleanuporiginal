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
