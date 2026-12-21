"""Blob Storage access (incoming requests, notifications, reports)."""

import os


def _service():
    from azure.storage.blob import BlobServiceClient

    connection_string = os.environ.get("STORAGE_CONNECTION_STRING")
    if connection_string:
        return BlobServiceClient.from_connection_string(connection_string)
    from azure.identity import DefaultAzureCredential

    return BlobServiceClient(os.environ["STORAGE_ACCOUNT_URL"], credential=DefaultAzureCredential())


def read_blob(container: str, name: str) -> bytes:
    return _service().get_blob_client(container, name).download_blob().readall()


def make_writer(container: str):
    """Return a function that writes text to the given container, replacing any blob of that name."""

    def write(name: str, text: str) -> None:
        _service().get_blob_client(container, name).upload_blob(text.encode("utf-8"), overwrite=True)

    return write
