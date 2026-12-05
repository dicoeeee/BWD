class S3Storage:
    def put_bytes(self, key: str, data: bytes) -> str:
        raise NotImplementedError("S3Storage is not configured")

    def get_bytes(self, uri: str) -> bytes:
        raise NotImplementedError("S3Storage is not configured")

    def exists(self, uri: str) -> bool:
        raise NotImplementedError("S3Storage is not configured")
