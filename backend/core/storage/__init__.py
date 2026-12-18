"""Object storage (S3 API; MinIO in development).

Callers use get_storage(); tests swap in InMemoryStorage via the `storage` fixture.
"""

from typing import Any, Protocol

from django.conf import settings


class Storage(Protocol):
    def presigned_post(
        self, key: str, *, content_type: str, max_bytes: int, expires: int
    ) -> dict[str, Any]: ...
    def presigned_get(self, key: str, *, expires: int, filename: str | None = None) -> str: ...
    def size(self, key: str) -> int | None: ...
    def read(self, key: str) -> bytes: ...
    def put(self, key: str, data: bytes, *, content_type: str) -> None: ...
    def delete(self, keys: list[str]) -> None: ...


def public_url(key: str) -> str:
    return f"{settings.MEDIA_PUBLIC_URL.rstrip('/')}/{key}"


class S3Storage:
    def __init__(self) -> None:
        import boto3
        from botocore.config import Config

        conf = settings.S3
        common = {
            "region_name": conf["region"],
            "aws_access_key_id": conf["access_key"] or None,
            "aws_secret_access_key": conf["secret_key"] or None,
            "config": Config(signature_version="s3v4", s3={"addressing_style": "path"}),
        }
        self.bucket = conf["bucket"]
        self.client = boto3.client("s3", endpoint_url=conf["endpoint_url"], **common)
        # Presigning is local (no network call); use the host browsers can reach.
        self.signer = boto3.client(
            "s3", endpoint_url=conf["public_endpoint_url"] or conf["endpoint_url"], **common
        )

    def presigned_post(self, key: str, *, content_type: str, max_bytes: int, expires: int) -> dict[str, Any]:
        """Browser upload limited to this key, content type and size (enforced by S3 itself)."""
        result: dict[str, Any] = self.signer.generate_presigned_post(
            self.bucket,
            key,
            Fields={"Content-Type": content_type},
            Conditions=[{"Content-Type": content_type}, ["content-length-range", 1, max_bytes]],
            ExpiresIn=expires,
        )
        return result

    def presigned_get(self, key: str, *, expires: int, filename: str | None = None) -> str:
        params: dict[str, str] = {"Bucket": self.bucket, "Key": key}
        if filename:
            params["ResponseContentDisposition"] = f'attachment; filename="{filename}"'
        url: str = self.signer.generate_presigned_url("get_object", Params=params, ExpiresIn=expires)
        return url

    def size(self, key: str) -> int | None:
        from botocore.exceptions import ClientError

        try:
            return int(self.client.head_object(Bucket=self.bucket, Key=key)["ContentLength"])
        except ClientError:
            return None

    def read(self, key: str) -> bytes:
        data: bytes = self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        return data

    def put(self, key: str, data: bytes, *, content_type: str) -> None:
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type)

    def delete(self, keys: list[str]) -> None:
        for start in range(0, len(keys), 1000):  # S3 batch limit
            chunk = [{"Key": k} for k in keys[start : start + 1000]]
            self.client.delete_objects(Bucket=self.bucket, Delete={"Objects": chunk, "Quiet": True})


class InMemoryStorage:
    """Test double with the same behaviour as far as the app can observe."""

    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}

    def presigned_post(self, key: str, *, content_type: str, max_bytes: int, expires: int) -> dict[str, Any]:
        return {"url": "http://storage.test/bucket", "fields": {"key": key, "Content-Type": content_type}}

    def presigned_get(self, key: str, *, expires: int, filename: str | None = None) -> str:
        return f"http://storage.test/bucket/{key}?signed"

    def size(self, key: str) -> int | None:
        return len(self.objects[key][0]) if key in self.objects else None

    def read(self, key: str) -> bytes:
        return self.objects[key][0]

    def put(self, key: str, data: bytes, *, content_type: str) -> None:
        self.objects[key] = (data, content_type)

    def delete(self, keys: list[str]) -> None:
        for k in keys:
            self.objects.pop(k, None)


_instance: Storage | None = None  # tests put an InMemoryStorage here (root conftest)


def get_storage() -> Storage:
    global _instance  # one shared client per process
    if _instance is None:
        _instance = S3Storage()
    return _instance
