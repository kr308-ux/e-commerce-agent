"""Short-lived DOM observers. Selenium always rechecks the actual condition."""

from selenium.common.exceptions import WebDriverException

WAIT_FOR_CHANGE = """
const done = arguments[arguments.length - 1];
const root = document.documentElement;
if (!root || !window.MutationObserver) return done(false);
const observer = new MutationObserver(finish);
const timer = setTimeout(finish, 200);
function finish() {
  clearTimeout(timer);
  observer.disconnect();
  removeEventListener('popstate', finish);
  removeEventListener('hashchange', finish);
  done(true);
}
addEventListener('popstate', finish);
addEventListener('hashchange', finish);
observer.observe(root, {childList:true, subtree:true, characterData:true,
  attributes:true, attributeFilter:['class','hidden','disabled','aria-selected','aria-busy']});
"""


def on_page_change(condition):
    def probe(driver):
        result = condition(driver)
        if not result:
            try:
                driver.execute_async_script(WAIT_FOR_CHANGE)
            except WebDriverException:
                # Navigation may destroy the JavaScript context between probes.
                pass
        return result

    return probe


def center_is_clear(driver, element):
    return driver.execute_script(
        """const e = arguments[0], r = e.getBoundingClientRect();
        return e.isConnected && e.contains(document.elementFromPoint(
            r.left + r.width / 2, r.top + r.height / 2));""",
        element,
    )


def page_diagnostic(driver):
    """Capture only route and control counts, never input values or query strings."""
    try:
        info = driver.execute_script("""
            return [location.hostname, location.pathname, document.readyState,
                    document.querySelectorAll('[role=tab]').length,
                    document.querySelectorAll('[role=combobox]').length,
                    document.querySelectorAll('table').length];
        """)
        if isinstance(info, list) and len(info) == 6:
            return (" 页面 {}{}，文档 {}，页签 {}，下拉框 {}，表格 {}。").format(*info)
    except WebDriverException:
        pass
    return ""
