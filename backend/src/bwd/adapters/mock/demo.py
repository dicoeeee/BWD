"""MinIO fixture provisioning, limited to objects under demo/."""

from io import BytesIO
from urllib.parse import urlsplit

from minio import Minio
from minio.error import S3Error

from bwd.kernel.settings import Settings


class MinioDemoArtifacts:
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

    def store(self, key: str, data: bytes, *, reset: bool) -> str:
        name = f"demo/{key}"
        uri = f"s3://{self.bucket}/{name}"
        try:
            response = self.client.get_object(self.bucket, name)
        except S3Error as error:
            if error.code != "NoSuchKey":
                raise
        else:
            try:
                if not reset or response.read() == data:
                    return uri
            finally:
                response.close()
                response.release_conn()
        self.client.put_object(self.bucket, name, BytesIO(data), length=len(data))
        return uri
