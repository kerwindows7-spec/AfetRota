"""Errors shared by all modules. Each one names the stage that failed."""


class RotaError(Exception):
    """Base class; the message is shown to the user."""


class Cancelled(RotaError):
    def __init__(self):
        super().__init__("İşlem iptal edildi.")


class DownloadError(RotaError):
    pass


class GraphError(RotaError):
    pass


class ProjectError(RotaError):
    pass


def check_cancel(cancel) -> None:
    if cancel is not None and cancel.is_set():
        raise Cancelled()
