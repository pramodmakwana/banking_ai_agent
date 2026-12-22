"""Document storage (DI-1, SEC-3): S3/MinIO with server-side encryption, or local disk."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Protocol

from app.core.config import get_settings


class Storage(Protocol):
    def put(self, key: str, data: bytes, content_type: str) -> None: ...
    def get(self, key: str) -> bytes: ...
    def url(self, key: str, expires_seconds: int = 300) -> str: ...


class LocalStorage:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    def _path(self, key: str) -> Path:
        """Second line of defence behind ``safe_filename``: stay inside the root (TM-04)."""
        root = os.path.abspath(self.root)
        path = os.path.normpath(os.path.join(root, key))
        if ".." in Path(key).parts or not path.startswith(root + os.sep):
            raise ValueError("storage key leaves the document folder")
        return Path(path)

    def put(self, key: str, data: bytes, content_type: str) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def url(self, key: str, expires_seconds: int = 300) -> str:
        from app.core.security import create_token

        token = create_token({"key": key}, ttl_minutes=max(1, expires_seconds // 60))
        return f"/api/v1/documents/raw/{key}?t={token}"  # short-lived link (SEC-3)


class S3Storage:
    def __init__(
        self, endpoint: str | None, access_key: str | None, secret_key: str | None, bucket: str
    ) -> None:
        """No endpoint and no keys = AWS S3 with the default credential chain (ECS task role)."""
        import boto3

        self.bucket = bucket
        self.client = boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
        )
        try:
            self.client.head_bucket(Bucket=bucket)
        except Exception:
            self.client.create_bucket(Bucket=bucket)

    def put(self, key: str, data: bytes, content_type: str) -> None:
        self.client.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
            ServerSideEncryption="AES256",
        )

    def get(self, key: str) -> bytes:
        body: bytes = self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        return body

    def url(self, key: str, expires_seconds: int = 300) -> str:
        """Short-lived link (SEC-3)."""
        url: str = self.client.generate_presigned_url(
            "get_object", Params={"Bucket": self.bucket, "Key": key}, ExpiresIn=expires_seconds
        )
        return url


@lru_cache
def get_storage() -> Storage:
    s = get_settings()
    if s.storage_backend == "s3":
        return S3Storage(
            s.s3_endpoint_url or None, s.s3_access_key or None, s.s3_secret_key or None, s.s3_bucket
        )
    return LocalStorage(s.local_storage_dir)
