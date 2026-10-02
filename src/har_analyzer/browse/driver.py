"""Attach Selenium to the Firefox the user started with ``-marionette`` (plan section 1)."""

import logging

log = logging.getLogger(__name__)

FIREFOX_HINT = ('Start Firefox Developer Edition with Marionette first, e.g.\n'
                '  "C:\\Program Files\\Firefox Developer Edition\\firefox.exe" -marionette\n'
                "(close all its windows before, so the flag takes effect).")


def connect(port: int = 2828, geckodriver: str | None = None):
    """WebDriver session on the running browser; its profile, login and extensions stay as they are."""
    try:
        from selenium import webdriver
        from selenium.common.exceptions import WebDriverException
        from selenium.webdriver.firefox.options import Options
        from selenium.webdriver.firefox.service import Service
    except ImportError:
        raise SystemExit("Selenium is missing – install it with: pip install -e .[automation]") from None

    service = Service(executable_path=geckodriver,
                      service_args=["--connect-existing", "--marionette-port", str(port)])
    try:
        driver = webdriver.Firefox(service=service, options=Options())
    except WebDriverException as e:
        raise SystemExit(f"Could not connect to Firefox on Marionette port {port}: {e.msg}\n{FIREFOX_HINT}") from None
    log.info("connected to %s %s", driver.capabilities.get("browserName"),
             driver.capabilities.get("browserVersion"))
    return driver


def disconnect(driver) -> None:
    """End the WebDriver session. geckodriver leaves a browser it did not start running."""
    try:
        driver.quit()
    except Exception as e:  # the browser may already be gone
        log.debug("disconnect: %s", e)
