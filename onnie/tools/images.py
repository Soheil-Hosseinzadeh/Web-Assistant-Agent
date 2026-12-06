"""Tools for downloading image files."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

import requests
from PIL import Image, UnidentifiedImageError
from smolagents import tool


@tool
def download_image(image_link: str, download_path: str) -> str:
    """Download an image from a URL to a local file.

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
