from concurrent.futures import ThreadPoolExecutor
from html import unescape
from pathlib import Path
import re
from urllib.parse import quote_plus, urlencode
from io import BytesIO

from playwright.sync_api import sync_playwright
from smolagents import ActionStep, tool
from PIL import Image

from onnie.config import get_settings

# One persistent thread for ALL Playwright operations
browser_executor = ThreadPoolExecutor(max_workers=1)


def _run_browser_task(func, *args, **kwargs):
    """Run a function in the dedicated Playwright thread."""
    return browser_executor.submit(func, *args, **kwargs).result()


# Browser state (accessed only from the browser thread)
playwright = None
browser = None
context = None
page = None

PENDING_IMAGES = []
ctr = 1


def _add_visual_cursor():
    page.evaluate("""
        () => {
            if (document.getElementById('__agent_cursor')) return;

            const cursor = document.createElement('div');
            cursor.id = '__agent_cursor';

            Object.assign(cursor.style, {
                position: 'fixed',
                width: '16px',
                height: '16px',
                background: 'red',
                border: '2px solid white',
                borderRadius: '50%',
                zIndex: '2147483647',
                pointerEvents: 'none',
                transform: 'translate(-50%, -50%)',
                left: '0px',
                top: '0px'
            });

            document.documentElement.appendChild(cursor);

            document.addEventListener('mousemove', (event) => {
                cursor.style.left = event.clientX + 'px';
                cursor.style.top = event.clientY + 'px';
            });
        }
    """)


# --------------------------------------------------
# Internal browser management functions
# --------------------------------------------------


def _stop_browser():
    global playwright, browser, context, page

    if playwright is None and browser is None:
        return

    try:
        if browser is not None:
            browser.close()
    finally:
        try:
            if playwright is not None:
                playwright.stop()
        finally:
            playwright = None
            browser = None
            context = None
            page = None
            PENDING_IMAGES.clear()


def _start_browser():
    global playwright, browser, context, page

    if browser is not None and browser.is_connected():
        return "Browser is already open."

    _stop_browser()

    new_playwright = sync_playwright().start()
    new_browser = None

    try:
        launch_options = {"headless": False}
        proxy = get_settings().proxy
        if proxy:
            launch_options["proxy"] = {"server": proxy}

        new_browser = new_playwright.chromium.launch(**launch_options)

        new_context = new_browser.new_context(
            viewport={"width": 1280, "height": 720},
            device_scale_factor=1,
        )
        new_page = new_context.new_page()

        new_page.set_default_navigation_timeout(60000)

    except Exception:
        try:
            if new_browser is not None:
                new_browser.close()
        finally:
            new_playwright.stop()
        raise

    playwright = new_playwright
    browser = new_browser
    context = new_context
    page = new_page

    return "Chromium browser opened successfully."


def _search_web(query, max_results):
    _start_browser()
    current_page = page

    current_page.goto(
        f"https://duckduckgo.com/?q={quote_plus(query)}",
        wait_until="domcontentloaded",
    )

    _add_visual_cursor()

    current_page.wait_for_selector("[data-testid='result']")

    results = current_page.locator("[data-testid='result']").all()
    output = []

    for result in results[:max_results]:
        title = result.locator("[data-testid='result-title-a']").inner_text()
        url = result.locator("[data-testid='result-title-a']").get_attribute("href")
        snippet = result.locator("[data-result='snippet']").inner_text()

        output.append(f"Title: {title}\nURL: {url}\nDescription: {snippet}")

    return "\n\n".join(output) if output else "No results found."


def _search_for_images(query, max_results=10):
    """Fetch structured image-search results from DuckDuckGo."""
    _start_browser()

    search_url = (
        "https://duckduckgo.com/?"
        + urlencode({
            "q": query,
            "iax": "images",
            "ia": "images",
        })
    )

    try:
        # Navigate the actual browser so image searches are visible to the
        # user, just like _search_web.  page.request runs out-of-band and
        # therefore never updates the headed Chromium window.
        search_response = page.goto(
            search_url,
            wait_until="domcontentloaded",
            timeout=60000,
        )
        _add_visual_cursor()

        if search_response is None or not search_response.ok:
            status = search_response.status if search_response is not None else "no response"
            return f"Image search failed (HTTP {status})."

        token_match = re.search(
            r"vqd\s*=\s*['\"]?([^'\"&;\s]+)",
            search_response.text(),
        )

        if token_match is None:
            return "DuckDuckGo image search did not return a search token."

        # Request structured image results.
        image_url = "https://duckduckgo.com/i.js?" + urlencode({
            "o": "json",
            "q": query,
            # DuckDuckGo occasionally HTML-escapes the token in the search
            # response.  Decode it before urlencode() encodes it for the API.
            "vqd": unescape(token_match.group(1)),
            "f": ",,,,",
            "p": "1",
        })

        image_response = page.request.get(
            image_url,
            timeout=60000,
            headers={
                "Accept": "application/json, text/javascript, */*; q=0.01",
                "Referer": "https://duckduckgo.com/",
                "User-Agent": "Mozilla/5.0",
                "X-Requested-With": "XMLHttpRequest",
            },
        )

        if not image_response.ok:
            return f"Image search failed (HTTP {image_response.status})."

        data = image_response.json()
        if not isinstance(data, dict):
            return "Image search returned an unexpected response."

        results = data.get("results", [])
        if not isinstance(results, list):
            return "Image search returned an unexpected response."

        # Extract useful image metadata.
        images = []

        for result in results:
            if not isinstance(result, dict):
                continue

            image = result.get("image")

            if not isinstance(image, str) or not image:
                continue

            images.append({
                "title": result.get("title") if isinstance(result.get("title"), str) else "",
                "image_url": image,
                "thumbnail_url": result.get("thumbnail") if isinstance(result.get("thumbnail"), str) else "",
                "source_url": result.get("url") if isinstance(result.get("url"), str) else "",
                "source": result.get("source") if isinstance(result.get("source"), str) else "",
                "width": result.get("width") if isinstance(result.get("width"), int) else None,
                "height": result.get("height") if isinstance(result.get("height"), int) else None,
            })

            if len(images) >= max_results:
                break

        return images

    except Exception as e:
        return f"Image search error: {type(e).__name__}: {e}"


def _open_page(url):
    page.goto(url, wait_until="domcontentloaded", timeout=120000)
    _add_visual_cursor()

    return f"Title: {page.title()}\nURL: {page.url}"


def _get_page_raw_content():
    return page.content()


def _get_page_content():
    return page.locator("body").inner_text()


def _mouse_move(x, y):
    page.mouse.move(x, y)
    return f"Mouse moved to ({x}, {y})."


def _mouse_click(x, y):
    width = page.evaluate("window.innerWidth")
    height = page.evaluate("window.innerHeight")

    if not (0 <= x < width and 0 <= y < height):
        return (
            f"Click rejected: ({x}, {y}) is outside the viewport. "
            f"Viewport dimensions: {width}x{height}."
        )

    page.mouse.click(x, y)

    return f"Click dispatched at ({x}, {y}). " f"Viewport: {width}x{height}."


def _mouse_double_click(x, y):
    page.mouse.dblclick(x, y)
    return f"Double-clicked at ({x}, {y})."


def _scroll_page(delta_y):
    before = page.evaluate("window.scrollY")

    page.mouse.wheel(0, delta_y)

    page.wait_for_timeout(200)

    after = page.evaluate("window.scrollY")

    return (
        f"Scroll requested: {'down' if delta_y > 0 else 'up'}\n"
        f"Previous scroll position: {before}\n"
        f"Current scroll position: {after}\n"
        f"Direction: {'down' if after > before else 'up' if after < before else 'unchanged'}"
    )


def _keyboard_type(text):
    page.keyboard.type(text)
    return f"Typed: {text}"


def _keyboard_press(key):
    page.keyboard.press(key)
    return f"Pressed key: {key}"


def _download_screenshot(screenshot_path: str = "images/screenshot_image.jpg"):
    destination = Path(screenshot_path).expanduser()
    if destination.exists() and destination.is_dir():
        return "Invalid screenshot path. Provide a file path, not a directory."

    if not destination.suffix:
        destination = destination.with_suffix(".jpg")

    screenshot_type_by_suffix = {
        ".jpg": "jpeg",
        ".jpeg": "jpeg",
        ".png": "png",
    }
    screenshot_type = screenshot_type_by_suffix.get(destination.suffix.lower())
    if screenshot_type is None:
        return "Invalid screenshot path. Use a .jpg, .jpeg, or .png file extension."

    destination.parent.mkdir(parents=True, exist_ok=True)

    page.screenshot(
        path=str(destination),
        type=screenshot_type,
    )

    return f"Screenshot captured and saved to {destination}."


def _observe_screenshot():
    screenshot_bytes = page.screenshot(
        type="jpeg",
    )

    image = Image.open(BytesIO(screenshot_bytes)).convert("RGB")
    PENDING_IMAGES.append(image.copy())

    viewport = page.evaluate("""
        () => ({
            width: window.innerWidth,
            height: window.innerHeight,
            devicePixelRatio: window.devicePixelRatio
        })
    """)

    return (
        f"Screenshot observed successfully.\n"
        f"Screenshot dimensions: {image.width}x{image.height}\n"
        f"Viewport dimensions: {viewport['width']}x{viewport['height']}\n"
        f"Device pixel ratio: {viewport['devicePixelRatio']}\n"
        f"Current URL: {page.url}"
    )


def _drain_pending_images():
    images = PENDING_IMAGES.copy()
    PENDING_IMAGES.clear()
    return images


def _queue_pending_image(image: Image.Image) -> None:
    """Queue a fully-loaded image for attachment to the next agent step."""
    PENDING_IMAGES.append(image)


def _click(role, name):
    locator = page.get_by_role(role=role, name=name)
    count = locator.count()
    if count == 0:
        return f"No element found: {role} named {name}"
    if count > 1:
        return (
            f"Ambiguous target: found {count} matching elements. "
            "Inspect the page and narrow down the target."
        )
    locator.click()
    return f"Successfully clicked {role}: {name}"


def _fill_input(selector: str, value: str):
    locator = page.locator(selector)

    count = locator.count()

    if count == 0:
        return f"No input element found matching: {selector}"

    if count > 1:
        return (
            f"Ambiguous selector: found {count} elements. "
            "Please provide a more specific selector."
        )

    locator.fill(value)

    return f"Successfully filled '{selector}' with the provided value."


# --------------------------------------------------
# Browser tools
# --------------------------------------------------


@tool
def start_browser() -> str:
    """Launch Chromium and create a browser context and page."""
    return _run_browser_task(_start_browser)


@tool
def stop_browser() -> str:
    """Close Chromium and stop the Playwright process."""
    return _run_browser_task(_stop_browser) or "Chromium browser closed successfully."


@tool
def search_web(query: str, max_results: int = 5) -> str:
    """
    Search the web using DuckDuckGo.

    Args:
        query: Search query.
        max_results: Maximum number of results.
    """
    return _run_browser_task(_search_web, query, max_results)



@tool
def search_for_images(query: str, max_results: int = 10) -> list:
    """Search DuckDuckGo Images and return image metadata.

    Args:
        query: Description of the images to search for.
        max_results: Maximum number of image results (1-30).

    Returns:
        A list of dictionaries. Each dictionary represents one image
        and contains the following attributes:

        - title (str): Image title or description.
        - image_url (str): URL of the original image. Use this URL
          when downloading the image.
        - thumbnail_url (str): URL of the image thumbnail.
        - source_url (str): URL of the webpage hosting the image.
        - source (str): Name of the image source or website.
        - width (int | None): Original image width in pixels.
        - height (int | None): Original image height in pixels.

        Example output:
        [
            {
                "title": "Orange Cat",
                "image_url": "https://example.com/cat.jpg",
                "thumbnail_url": "https://example.com/thumb.jpg",
                "source_url": "https://example.com/cats",
                "source": "Example Website",
                "width": 1920,
                "height": 1080
            }
        ]

        Returns an empty list if no images are found.
        Returns an error message if the search fails.
    """
    if not query.strip():
        return "Image search query cannot be empty."

    max_results = max(1, min(max_results, 30))

    return _run_browser_task(
        _search_for_images,
        query.strip(),
        max_results,
    )



@tool
def open_page(url: str) -> str:
    """
    Open a website in the browser.

    Args:
        url: HTTP or HTTPS URL.
    """
    if not url.startswith(("https://", "http://")):
        return "Invalid URL. Only HTTP and HTTPS URLs are allowed."

    return _run_browser_task(_open_page, url)


@tool
def get_page_raw_content() -> str:
    """
    get the whole raw HTML page as text.
    This tool is useful when you need to know more about the HTML elements in a page besides its text information.
    """
    return _run_browser_task(_get_page_raw_content)


@tool
def get_page_text_content() -> str:
    """Get readable text from the current webpage. Without HTML syntax."""
    return _run_browser_task(_get_page_content)


@tool
def mouse_move(x: int, y: int) -> str:
    """
    Move the mouse to the specified screen coordinates.
    The coordinate origin begins at the top-left corner of the webpage.
    On the horizontal axis, positive values are to the right, and negative values are to the left.
    On the vertical axis, positive values are downward, and negative values are upward.

    Args:
        x: Horizontal coordinate relative to the main frame's viewport in CSS pixels.
        y: Vertical coordinate relative to the main frame's viewport in CSS pixels.

    Returns:
        a text that says: 'Mouse moved to ({x}, {y}).
    """
    return _run_browser_task(_mouse_move, x, y)


@tool
def mouse_click(x: int, y: int) -> str:
    """
    Click at the specified browser viewport coordinates.
    The coordinate origin begins at the top-left corner of the webpage.
    On the horizontal axis, positive values are to the right, and negative values are to the left.
    On the vertical axis, positive values are downward, and negative values are upward.

    Args:
        x: horizontal coordinate relative to the main frame's viewport in CSS pixels.
        y: vertical coordinate relative to the main frame's viewport in CSS pixels.

    Returns:
        a text that says: 'Clicked at ({x}, {y}).
    """
    return _run_browser_task(_mouse_click, x, y)


@tool
def mouse_double_click(x: int, y: int) -> str:
    """
    Double-click at specified coordinates.
    The coordinate origin begins at the top-left corner of the webpage.
    On the horizontal axis, positive values are to the right, and negative values are to the left.
    On the vertical axis, positive values are downward, and negative values are upward.

    Args:
        x: Horizontal coordinate relative to the main frame's viewport in CSS pixels.
        y: Vertical coordinate relative to the main frame's viewport in CSS pixels.

    Returns:
        a text that says Double-clicked at ({x}, {y}).
    """
    return _run_browser_task(_mouse_double_click, x, y)


@tool
def scroll_up(amount: int) -> str:
    """
    Scroll the current page up by the requested number of pixels.

    Args:
        amount: Positive number of pixels to scroll up.

    Returns:
        The previous and current vertical scroll positions.
    """
    if amount <= 0:
        return "Scroll amount must be a positive number of pixels."
    return _run_browser_task(_scroll_page, -amount)


@tool
def scroll_down(amount: int) -> str:
    """
    Scroll the current page down by the requested number of pixels.

    Args:
        amount: Positive number of pixels to scroll down.

    Returns:
        The previous and current vertical scroll positions.
    """
    if amount <= 0:
        return "Scroll amount must be a positive number of pixels."
    return _run_browser_task(_scroll_page, amount)


@tool
def keyboard_type(text: str) -> str:
    """
    Type the provided text using the browser keyboard.

    Args:
        text: The text to type.
    """
    return _run_browser_task(_keyboard_type, text)


@tool
def keyboard_press(key: str) -> str:
    """
    Press a keyboard key or key combination.

    Args:
        key: Key to press, such as Enter, Tab, Escape, ArrowDown,
             Control+A, or Shift+Tab.
    """
    return _run_browser_task(_keyboard_press, key)


@tool
def download_screenshot(path: str = "images/screenshot_image.jpg") -> str:
    """
    Capture the current page and download it into the `path`, you won't be able to observe it visually. If you just want to observe it visually, use the `observe_screenshot` tool instead.

    Args:
        path: File path where the screenshot should be saved. If no extension
            is provided, .jpg is added. Only .jpg, .jpeg, and .png are
            supported.

    Returns:
        a text that confirms Screenshot captured.
    """
    return _run_browser_task(_download_screenshot, path)


@tool
def observe_screenshot() -> str:
    """
    Capture the current page and observe it visually, you can use this tool to observe a screenshot of the current page. The screenshot won't be downloaded and saved into a file.

    Returns:
        A string describing the result of the observation.
    """
    return _run_browser_task(_observe_screenshot)

@tool
def click_element(role: str, name: str) -> str:
    """
    Click a webpage element using its accessibility role and name.

    Args:
        role: The accessibility role of the target element.
              Examples: "button", "link", "textbox", "checkbox".

        name: The accessible name of the target element.
              Examples: "Sign in", "Forgot password?", "Email".

    Returns:
        A string describing the result.
    """

    try:
        return _run_browser_task(_click, role, name)
    except Exception as e:
        return f"Failed to click {role} named '{name}': {str(e)}"


@tool
def fill_input(selector: str, value: str) -> str:
    """
    Fill an input field with the provided value.

    Args:
        selector: CSS selector identifying the input element.
                  Examples:
                  - input[name="email"]
                  - input#username
                  - textarea
                  - input[placeholder="Search"]
                  - [contenteditable="true"]

        value: The text to enter into the input field.
    """

    try:
        return _run_browser_task(_fill_input, selector, value)

    except Exception as e:
        return f"Failed to fill input '{selector}': {str(e)}"


# --------------------------------------------------
# Screenshot observation management
# --------------------------------------------------


def attach_requested_images(step_log: ActionStep) -> None:
    screenshots = _run_browser_task(_drain_pending_images)

    if not screenshots:
        return

    step_log.observations_images = [
        *(step_log.observations_images or []),
        *screenshots,
    ]
