class ArtelvynError(Exception):
    def __init__(self, code: str, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.retryable = retryable

    def as_dict(self) -> dict[str, str | bool]:
        return {"code": self.code, "message": str(self), "retryable": self.retryable}


class JobCancelled(ArtelvynError):
    def __init__(self):
        super().__init__("CANCELLED", "The job was cancelled")
