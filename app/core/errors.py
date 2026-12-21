"""Ошибки предметной области, которые не приходят из PostgreSQL."""


class NotFoundError(Exception):
    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__(message)


class QueueEmptyError(Exception):
    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__(message)


class ImportFileError(Exception):
    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__(message)
