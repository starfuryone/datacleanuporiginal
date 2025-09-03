import boto3
from botocore.client import Config
from .config import settings

def get_s3_client():
    """Get configured S3 client for DigitalOcean Spaces"""
    return boto3.client(
        's3',
        endpoint_url=settings.AWS_S3_ENDPOINT,
        aws_access_key_id=settings.AWS_ACCESS_KEY_ID,
        aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY,
        region_name=settings.SPACES_REGION,
        config=Config(signature_version='s3v4')
    )
