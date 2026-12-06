"""Tools for downloading image files."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

import requests
from PIL import Image, UnidentifiedImageError
from smolagents import tool
from .browser import _queue_pending_image


@tool
def download_image(image_link: str, download_path: str) -> str:
    """Download an image from a URL to a local file.
    The image is just downloaded, you won't be able to observe it visually. If you want to observe it visually, use the `observe_image` tool instead.

    Args:
        image_link: HTTP or HTTPS URL of the image to download.
        download_path: Local destination path, including the file name.
        
    Returns:
        A message indicating the result of the download operation.
    """
    if not image_link.startswith(("http://", "https://")):
        return "Invalid image URL. Only HTTP and HTTPS URLs are allowed."

    destination = Path(download_path).expanduser()
    if destination.exists() and destination.is_dir():
        return "Invalid download path. Provide a file path, not a directory."

    try:
        response = requests.get(image_link, timeout=30)
        response.raise_for_status()
        # Verify that the response is an image before saving it.  The raw
        # response bytes are preserved, so the original format is retained.
        with Image.open(BytesIO(response.content)) as image:
            image.verify()

        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(response.content)
    except requests.RequestException as exc:
        return f"Failed to download image: {exc}"
    except (OSError, UnidentifiedImageError) as exc:
        return f"Failed to save image: {exc}"

    return f"Image downloaded successfully to {destination}."


@tool
def observe_image(image_link: str) -> str:
    """Visual Observe an image file, you can use this tool to observe an image from a URL.

    Args:
        image_link: HTTP or HTTPS URL of the image to observe.

    Returns:
        A description that says the image has been successfully observed or not.
    """
    if not image_link.startswith(("http://", "https://")):
        return "Invalid image URL. Only HTTP and HTTPS URLs are allowed."

    try:
        response = requests.get(image_link, timeout=30)
        response.raise_for_status()
        image = Image.open(BytesIO(response.content))
        image.load()
        observed_image = image.copy()
        _queue_pending_image(observed_image)

    except Exception as exc:
        return f"Failed to observe image: {exc}"
    return "Image observed successfully."