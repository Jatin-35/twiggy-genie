class AppError(Exception):
    """An expected failure. The REST API and the MCP server both show it to the caller."""

    def __init__(self, code: str, message: str, status: int = 400, **details):
        super().__init__(message)
        self.code, self.message, self.status, self.details = code, message, status, details

    def as_dict(self) -> dict:
        return {"error": {"code": self.code, "message": self.message, **self.details}}
