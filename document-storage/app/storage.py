import os
import boto3
from botocore.client import Config
from botocore.exceptions import ClientError

S3_ENDPOINT_URL = os.getenv("S3_ENDPOINT_URL") or None
S3_PUBLIC_ENDPOINT_URL = os.getenv("S3_PUBLIC_ENDPOINT_URL") or S3_ENDPOINT_URL
S3_ACCESS_KEY = os.getenv("S3_ACCESS_KEY") or None
S3_SECRET_KEY = os.getenv("S3_SECRET_KEY") or None
S3_BUCKET_NAME = os.getenv("S3_BUCKET_NAME", "healthcare-docs")
S3_REGION = os.getenv("S3_REGION", "ap-south-1")


def _build_client(endpoint_url: str | None):
    kwargs = {
        "region_name": S3_REGION,
        "config": Config(signature_version="s3v4"),
    }
    if endpoint_url:
        kwargs["endpoint_url"] = endpoint_url
    if S3_ACCESS_KEY and S3_SECRET_KEY:
        kwargs["aws_access_key_id"] = S3_ACCESS_KEY
        kwargs["aws_secret_access_key"] = S3_SECRET_KEY
    return boto3.client("s3", **kwargs)


s3_client = _build_client(S3_ENDPOINT_URL)
s3_presign_client = _build_client(S3_PUBLIC_ENDPOINT_URL)


def ensure_bucket_exists() -> None:
    try:
        s3_client.head_bucket(Bucket=S3_BUCKET_NAME)
    except ClientError:
        params = {"Bucket": S3_BUCKET_NAME}
        if S3_ENDPOINT_URL is None and S3_REGION != "us-east-1":
            params["CreateBucketConfiguration"] = {"LocationConstraint": S3_REGION}
        s3_client.create_bucket(**params)


def upload_fileobj(file_obj, s3_key: str, content_type: str) -> None:
    s3_client.upload_fileobj(
        file_obj,
        S3_BUCKET_NAME,
        s3_key,
        ExtraArgs={"ContentType": content_type},
    )


def generate_presigned_url(s3_key: str, expires_in: int = 3600) -> str:
    return s3_presign_client.generate_presigned_url(
        "get_object",
        Params={"Bucket": S3_BUCKET_NAME, "Key": s3_key},
        ExpiresIn=expires_in,
    )

def generate_internal_presigned_url(s3_key: str, expires_in: int = 3600) -> str:
    """Presigned URL using the internal Docker S3 endpoint for ai-worker."""
    return s3_client.generate_presigned_url(
        "get_object",
        Params={"Bucket": S3_BUCKET_NAME, "Key": s3_key},
        ExpiresIn=expires_in,
    )



def delete_object(s3_key: str) -> None:
    s3_client.delete_object(Bucket=S3_BUCKET_NAME, Key=s3_key)
