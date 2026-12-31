import hashlib
import os
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import BinaryIO, Protocol
from urllib.parse import quote

import boto3
from botocore.config import Config
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import utcnow
from app.models import StoredFile, User
from app.security import sign_file


class Storage(Protocol):
    def put(self, key: str, data: BinaryIO, content_type: str) -> None: ...
    def read(self, key: str) -> bytes: ...
    def delete(self, key: str) -> None: ...  # no error if it is already gone
    def link(self, file: StoredFile) -> str: ...


class LocalStorage:
    def __init__(self, root: Path):
        self.root = root.resolve()

    def path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("Storage key is outside the storage folder")
        return path

    def put(self, key: str, data: BinaryIO, content_type: str) -> None:
        path = self.path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        # Write to a temporary name first so a crash never leaves a half-written original.
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            while chunk := data.read(1024 * 1024):
                tmp.write(chunk)
        os.replace(tmp.name, path)

    def read(self, key: str) -> bytes:
        return self.path(key).read_bytes()

    def delete(self, key: str) -> None:
        self.path(key).unlink(missing_ok=True)

    def link(self, file: StoredFile) -> str:
        expires = int(utcnow().timestamp()) + get_settings().file_link_seconds
        return f"/api/files/{file.id}/content?expires={expires}&signature={sign_file(file.id, expires)}"


class S3Storage:
    def __init__(self, bucket: str, endpoint_url: str | None, region: str):
        self.bucket = bucket
        config = Config(signature_version="s3v4")
        if (
            endpoint_url
        ):  # Supabase and others: the bucket goes in the path, and Amazon's own extras are left out
            config = config.merge(
                Config(
                    s3={"addressing_style": "path"},
                    request_checksum_calculation="when_required",
                    response_checksum_validation="when_required",
                )
            )
        self.client = boto3.client("s3", endpoint_url=endpoint_url or None, region_name=region, config=config)

    def put(self, key: str, data: BinaryIO, content_type: str) -> None:
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type)

    def read(self, key: str) -> bytes:
        return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=key)

    def link(self, file: StoredFile) -> str:
        return self.client.generate_presigned_url(
            "get_object",
            Params={
                "Bucket": self.bucket,
                "Key": file.storage_key,
                "ResponseContentDisposition": f"inline; filename*=UTF-8''{quote(file.filename)}",
            },
            ExpiresIn=get_settings().file_link_seconds,
        )


@lru_cache
def get_storage() -> Storage:
    s = get_settings()
    if s.storage_backend == "s3":
        return S3Storage(s.s3_bucket, s.s3_endpoint_url, s.s3_region)
    return LocalStorage(s.local_storage_path)


def store_original(db: Session, user: User, filename: str, content_type: str, data: BinaryIO) -> StoredFile:
    """Keep the original bytes under their hash. The same file is stored once per company.

    A bid PDF that was removed after reading comes back, and then stays. While every bid PDF is kept, each
    file is marked, so that a worker with another setting on another computer leaves it alone too."""
    digest = hashlib.sha256()
    size = 0
    data.seek(0)
    while chunk := data.read(1024 * 1024):
        digest.update(chunk)
        size += len(chunk)
    sha = digest.hexdigest()

    key = f"{user.company_id}/{sha[:2]}/{sha}"
    find = select(StoredFile).where(StoredFile.company_id == user.company_id, StoredFile.sha256 == sha)
    # The lock stops bid_files.py from removing a file that is just being brought in again.
    find = find.with_for_update(key_share=True).execution_options(populate_existing=True)
    if existing := db.scalar(find):
        if existing.removed_at:
            data.seek(0)
            get_storage().put(key, data, content_type)
            existing.removed_at, existing.kept = None, True
        return existing
    data.seek(0)
    get_storage().put(key, data, content_type)
    db.execute(
        insert(StoredFile)
        .values(
            company_id=user.company_id,
            sha256=sha,
            filename=filename,
            content_type=content_type,
            size_bytes=size,
            storage_key=key,
            created_by=user.id,
            kept=get_settings().keep_bid_pdfs,
        )
        .on_conflict_do_nothing()
    )
    return db.scalars(find).one()
