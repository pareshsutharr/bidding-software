from io import BytesIO

import pytest
from moto import mock_aws

from app import move_files
from app.config import get_settings
from app.storage import S3Storage, get_storage, store_original


@pytest.fixture
def bucket(monkeypatch, factory):
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(name, "test")
    monkeypatch.setattr(move_files, "SessionLocal", factory)
    monkeypatch.setattr(get_settings(), "s3_bucket", "company-files")
    monkeypatch.setattr(get_settings(), "s3_region", "us-east-1")
    with mock_aws():
        yield S3Storage("company-files", None, "us-east-1")


def test_files_are_copied_checked_and_left_in_place(bucket, db, manager, monkeypatch, caplog):
    move_files.make_bucket(bucket)
    move_files.make_bucket(bucket)  # the second time there is nothing to do
    files = [store_original(db, manager, f"{n}.pdf", "application/pdf", BytesIO(b"%d" % n)) for n in range(3)]
    db.commit()
    caplog.set_level("INFO", "move_files")
    move_files.main()
    assert "3 of 3 files are in the bucket and checked, 3 of them new" in caplog.text
    assert [bucket.read(f.storage_key) for f in files] == [b"0", b"1", b"2"]
    assert [get_storage().read(f.storage_key) for f in files] == [b"0", b"1", b"2"]

    # A wrong copy is replaced. A file that is damaged or lost here is named, and is not copied.
    bucket.put(files[0].storage_key, BytesIO(b"half"), "application/pdf")
    move_files.main()
    assert "3 of 3 files are in the bucket and checked, 1 of them new" in caplog.text
    assert bucket.read(files[0].storage_key) == b"0"
    for file in files[1:]:
        bucket.delete(file.storage_key)
    get_storage().put(files[1].storage_key, BytesIO(b"broken"), "application/pdf")
    get_storage().delete(files[2].storage_key)
    with pytest.raises(SystemExit, match="Do not switch"):
        move_files.main()
    assert f"file {files[1].id}: damaged on this computer" in caplog.text
    assert f"file {files[2].id}: not on this computer" in caplog.text


def test_it_stops_when_there_is_nowhere_to_copy_to(bucket, db, manager, monkeypatch):
    store_original(db, manager, "a.pdf", "application/pdf", BytesIO(b"a"))
    db.commit()
    with pytest.raises(SystemExit, match="NoSuchBucket"):
        move_files.main()
    monkeypatch.setattr(get_settings(), "s3_bucket", "")
    with pytest.raises(SystemExit, match="set the S3_"):
        move_files.main()
    monkeypatch.setattr(get_settings(), "storage_backend", "s3")
    with pytest.raises(SystemExit, match="already keeps"):
        move_files.main()


def test_supabase_links_keep_the_bucket_in_the_path(bucket, db, manager):
    file = store_original(db, manager, "a.pdf", "application/pdf", BytesIO(b"a"))
    home = "https://project.storage.supabase.co/storage/v1/s3"
    link = S3Storage("company-files", home, "ap-south-1").link(file)
    assert link.startswith(f"{home}/company-files/{file.storage_key}?") and "X-Amz-Signature=" in link
