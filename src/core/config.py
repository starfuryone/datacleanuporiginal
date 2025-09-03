import os
from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    # DigitalOcean Spaces
    AWS_ACCESS_KEY_ID: str = os.getenv("AWS_ACCESS_KEY_ID", "")
    AWS_SECRET_ACCESS_KEY: str = os.getenv("AWS_SECRET_ACCESS_KEY", "")
    AWS_S3_ENDPOINT: str = "https://sfo3.digitaloceanspaces.com"
    SPACES_BUCKET: str = "datacleanupbucket"
    SPACES_REGION: str = "sfo3"
    
    # File limits
    FREE_MAX_MB: int = 1
    FREE_MAX_ROWS: int = 1000
    PAID_MAX_MB: int = 100
    PAID_MAX_ROWS: int = 5000
    
    # URLs
    UPGRADE_URL: str = "https://datacleanup.pro/upgrade"
    
    # Local storage paths
    WORK_DIR: str = "/tmp/datacleanup/work"
    REPORTS_DIR: str = "/tmp/datacleanup/reports"
    BUNDLES_DIR: str = "/tmp/datacleanup/bundles"
    
    # Stripe Configuration
    STRIPE_PUBLISHABLE_KEY: str = os.getenv("STRIPE_PUBLISHABLE_KEY", "")
    STRIPE_SECRET_KEY: str = os.getenv("STRIPE_SECRET_KEY", "")
    STRIPE_WEBHOOK_SECRET: str = os.getenv("STRIPE_WEBHOOK_SECRET", "")
    
    # Stripe Price IDs
    STRIPE_PRICE_PRO_MONTHLY: str = os.getenv("STRIPE_PRICE_PRO_MONTHLY", "")
    STRIPE_PRICE_PRO_YEARLY: str = os.getenv("STRIPE_PRICE_PRO_YEARLY", "")
    STRIPE_PRICE_BUSINESS_MONTHLY: str = os.getenv("STRIPE_PRICE_BUSINESS_MONTHLY", "")
    STRIPE_PRICE_BUSINESS_YEARLY: str = os.getenv("STRIPE_PRICE_BUSINESS_YEARLY", "")
    
    class Config:
        env_file = ".env"

settings = Settings()

# Ensure directories exist
for directory in [settings.WORK_DIR, settings.REPORTS_DIR, settings.BUNDLES_DIR]:
    os.makedirs(directory, exist_ok=True)
