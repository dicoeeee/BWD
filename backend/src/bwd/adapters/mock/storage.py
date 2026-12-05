from io import BytesIO
from urllib.parse import quote, unquote, urlsplit

from minio import Minio
from minio.error import S3Error

from bwd.kernel.errors import NotFoundError
from bwd.kernel.settings import Settings


def _key(value: str) -> str:
    if "\0" in value or "\\" in value or any(p in ("", ".", "..") for p in value.split("/")):
        raise ValueError("Expected a relative object key")
    return value


class MinioStorage:
    def __init__(self, settings: Settings) -> None:
        endpoint = urlsplit(settings.storage_url)
        self.bucket = settings.storage_bucket
        self.client = Minio(
            endpoint.netloc,
            secure=endpoint.scheme == "https",
            access_key=settings.storage_access_key.get_secret_value(),
            secret_key=settings.storage_secret_key.get_secret_value(),
            region=settings.storage_region,
        )

    def _parse(self, uri: str) -> str:
        parts = urlsplit(uri)
        if parts.scheme != "s3" or parts.netloc != self.bucket or parts.query or parts.fragment:
            raise ValueError("Expected a URI in the configured artifact bucket")
        return _key(unquote(parts.path.removeprefix("/")))

    def put_bytes(self, key: str, data: bytes) -> str:
        self.client.put_object(self.bucket, _key(key), BytesIO(data), length=len(data))
        return f"s3://{self.bucket}/{quote(key)}"

    def get_bytes(self, uri: str) -> bytes:
        try:
            response = self.client.get_object(self.bucket, self._parse(uri))
        except S3Error as error:
            if error.code == "NoSuchKey":
                raise NotFoundError("Missing artifact") from error
            raise
        try:
            return bytes(response.read())
        finally:
            response.close()
            response.release_conn()

    def exists(self, uri: str) -> bool:
        try:
            self.client.stat_object(self.bucket, self._parse(uri))
        except S3Error as error:
            if error.code == "NoSuchKey":
                return False
            raise
        return True
