"""Structured errors. Every failure the engine can report is an AlaavError with a stable code."""


class AlaavError(Exception):
    def __init__(self, code, message, **details):
        super().__init__(f"{code}: {message}")
        self.code, self.message, self.details = code, message, details

    def to_dict(self):
        return {"ok": False, "error": {"code": self.code, "message": self.message, "details": self.details}}
