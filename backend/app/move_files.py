"""Copies every stored file from this computer to the S3 bucket and proves that each copy is right.

Run it while STORAGE_BACKEND is still "local": `python -m app.move_files`. Nothing is deleted or changed on
this computer, and files that are already there are only checked, so it can be run again at any time.
"""

import hashlib
import logging
import sys
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO

from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.models import StoredFile
from app.storage import LocalStorage, S3Storage

log = logging.getLogger("move_files")
MISSING = {"404", "NoSuchKey", "NoSuchBucket", "NotFound"}


def _is_missing(error: ClientError) -> bool:
    return error.response.get("Error", {}).get("Code") in MISSING


def _matches(data: bytes, file: StoredFile) -> bool:
    return hashlib.sha256(data).hexdigest() == file.sha256


def make_bucket(there: S3Storage) -> None:
    """Buckets are private unless someone makes them public."""
    try:
        there.client.head_bucket(Bucket=there.bucket)
    except ClientError as error:
        if not _is_missing(error):
            raise
        there.client.create_bucket(Bucket=there.bucket)
        log.info("made the private bucket %s", there.bucket)


def copy_file(here: LocalStorage, there: S3Storage, file: StoredFile) -> str:
    """Says "copied" or "already there", or what is wrong with this file."""
    try:
        if _matches(there.read(file.storage_key), file):
            return "already there"
    except ClientError as error:
        if not _is_missing(error):
            raise
    try:
        data = here.read(file.storage_key)
    except FileNotFoundError:
        return "not on this computer"
    if not _matches(data, file):
        return "damaged on this computer"
    there.put(file.storage_key, BytesIO(data), file.content_type)
    return "copied" if _matches(there.read(file.storage_key), file) else "damaged on the way"


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    settings = get_settings()
    if settings.storage_backend != "local":
        sys.exit("Nothing was copied: the app already keeps its files in S3.")
    if not settings.s3_bucket:
        sys.exit("Nothing was copied: set the S3_ and AWS_ lines in .env first.")
    here = LocalStorage(settings.local_storage_path)
    there = S3Storage(settings.s3_bucket, settings.s3_endpoint_url, settings.s3_region)
    with SessionLocal() as db:
        files = db.scalars(select(StoredFile).where(StoredFile.removed_at.is_(None))).all()
    try:
        if settings.s3_endpoint_url:  # at Amazon a bucket is made by hand, with its own rules
            make_bucket(there)
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(lambda file: copy_file(here, there, file), files))
    except (BotoCoreError, ClientError) as error:
        sys.exit(f"Stopped, and it is safe to run this again. The storage said: {error}")
    good = {"copied", "already there"}
    for file, result in zip(files, results, strict=True):
        if result not in good:
            log.error("file %s: %s", file.id, result)
    done = sum(result in good for result in results)
    log.info(
        "%s of %s files are in the bucket and checked, %s of them new",
        done,
        len(files),
        results.count("copied"),
    )
    if done < len(files):
        sys.exit("Do not switch to S3 yet: some files are not there.")


if __name__ == "__main__":
    main()
