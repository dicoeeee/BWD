from urllib.parse import urlsplit

import psycopg
from minio import Minio
from redis import Redis
from redis.backoff import NoBackoff
from redis.retry import Retry
from urllib3 import PoolManager, Timeout

from bwd.kernel.settings import Settings


class InfrastructureProbes:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def pg(self) -> bool:
        timeout = self.settings.probe_timeout_seconds
        with psycopg.connect(
            self.settings.postgres_dsn,
            connect_timeout=timeout,
            options=f"-c statement_timeout={timeout * 1000}",
        ) as connection:
            return connection.execute("SELECT 1").fetchone() == (1,)

    def redis(self) -> bool:
        timeout = self.settings.probe_timeout_seconds
        with Redis.from_url(
            self.settings.redis_dsn,
            socket_connect_timeout=timeout,
            socket_timeout=timeout,
            retry=Retry(NoBackoff(), 0),
        ) as client:
            return bool(client.ping())

    def storage(self) -> bool:
        endpoint = urlsplit(self.settings.storage_url)
        timeout = self.settings.probe_timeout_seconds
        with PoolManager(timeout=Timeout(connect=timeout, read=timeout), retries=False) as http:
            client = Minio(
                endpoint.netloc,
                secure=endpoint.scheme == "https",
                access_key=self.settings.storage_access_key.get_secret_value(),
                secret_key=self.settings.storage_secret_key.get_secret_value(),
                region=self.settings.storage_region,
                http_client=http,
            )
            return client.bucket_exists(self.settings.storage_bucket)
