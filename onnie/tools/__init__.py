"""Browser tools available to the agent."""

from onnie.tools import browser
from onnie.tools.browser import attach_requested_images
from onnie.tools import images

# Tools that work with any model.
BASE_TOOLS = [
    images.download_image,
    images.observe_image,
    browser.start_browser,
    browser.stop_browser,
    browser.search_web,
    browser.search_for_images,
    browser.open_page,
    browser.get_page_text_content,
    browser.get_page_raw_content,
    browser.click_element,
    browser.scroll_up,
    browser.scroll_down,
    browser.keyboard_type,
    browser.keyboard_press,
    browser.fill_input,
    browser.download_screenshot,
    browser.observe_screenshot,
]

# Coordinate-based tools: only useful with a capable vision-language model that correctly determines the coordinates of the elements.
# (enable with ENABLE_VISION_TOOLS: true in conf.yml).
VISION_TOOLS = [
    browser.mouse_move,
    browser.mouse_click,
    browser.mouse_double_click,
]


def default_tools(include_vision: bool = False) -> list:
    return [*BASE_TOOLS, *(VISION_TOOLS if include_vision else [])]


__all__ = ["attach_requested_images", "default_tools", "BASE_TOOLS", "VISION_TOOLS"]
