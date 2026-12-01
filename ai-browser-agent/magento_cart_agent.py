"""
Magento cart and checkout automation.

Setup:
    pip install -r requirements.txt
    Put DEEPSEEK_API_KEY=... in the selected .env file.

Run:
    python magento_cart_agent.py --urls urls.txt

Optional browser, proxy, cookie, model, timeout, screenshot and output settings
are available as command-line options and MAGENTO_*/DEEPSEEK_MODEL environment
variables. The script controls Chromium through Playwright/CDP; Browser-Use drives
the same browser session.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import tempfile
import urllib.request
from collections import defaultdict
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlsplit

from browser_use import Agent, Browser, Tools
from dotenv import load_dotenv
from playwright.async_api import Browser as PlaywrightBrowser
from playwright.async_api import BrowserContext, Page, Playwright, async_playwright


BASE_DIR = Path(__file__).resolve().parent
URLS_FILE = BASE_DIR / "urls.txt"
DEFAULT_OUTPUT = BASE_DIR / "results" / "results.json"
DEFAULT_SCREENSHOT_DIR = BASE_DIR / "checkout_screenshots"

CDP_HOST = "127.0.0.1"
CDP_URL = ""
CURRENT_URL: str | None = None
CDP_BROWSER: PlaywrightBrowser | None = None

TOOLS = Tools()


# -----------------------------------------------------------------------------
# URL and host helpers
# -----------------------------------------------------------------------------


def normalize_url(value: str) -> str:
    value = value.strip()
    return value if "://" in value else f"https://{value}"


def load_urls(path: Path) -> list[str]:
    if not path.is_file():
        raise FileNotFoundError(f"URL input file not found: {path}")

    urls: list[str] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        value = line.strip()
        if not value or value.startswith("#"):
            continue

        url = normalize_url(value)
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError(f"Invalid URL on line {line_number}: {value}")
        urls.append(url)

    return urls


def normalize_host(host: str | None) -> str:
    return (host or "").lower().rstrip(".").removeprefix("www.")


def host_matches(page_url: str, target_url: str) -> bool:
    page_host = normalize_host(urlsplit(page_url).hostname)
    target_host = normalize_host(urlsplit(target_url).hostname)

    if not page_host or not target_host:
        return False

    # Accept the exact host, its www alias, and subdomains of the target host.
    return page_host == target_host or page_host.endswith(f".{target_host}")


def get_site_pages(browser: PlaywrightBrowser, url: str) -> list[Page]:
    pages: list[Page] = []
    for context in browser.contexts:
        for page in context.pages:
            if not page.is_closed() and host_matches(page.url, url):
                pages.append(page)

    target_host = normalize_host(urlsplit(url).hostname)
    pages.sort(
        key=lambda page: normalize_host(urlsplit(page.url).hostname) == target_host
    )
    return pages


# -----------------------------------------------------------------------------
# Magento cart tool
# -----------------------------------------------------------------------------

CART_READER_SCRIPT = """() => {
    const raw = window.localStorage.getItem('mage-cache-storage');
    if (raw === null) return { found: false };

    try {
        const data = JSON.parse(raw);
        return {
            found: true,
            cart: data && typeof data.cart === 'object' ? data.cart : null
        };
    } catch (error) {
        return { found: true, parse_error: String(error) };
    }
}"""


def to_int(value: Any) -> int:
    try:
        return int(float(value or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


async def read_cart_from_page(page: Page) -> dict[str, Any]:
    try:
        data = await page.evaluate(CART_READER_SCRIPT)
    except Exception as error:
        return {
            "found": False,
            "in_cart": False,
            "summary_count": 0,
            "items_count": 0,
            "items": [],
            "error": f"Could not read localStorage: {error}",
        }

    if not isinstance(data, dict):
        return {
            "found": False,
            "in_cart": False,
            "summary_count": 0,
            "items_count": 0,
            "items": [],
            "error": "Unexpected localStorage response",
        }

    if data.get("parse_error"):
        return {
            "found": True,
            "in_cart": False,
            "summary_count": 0,
            "items_count": 0,
            "items": [],
            "error": data["parse_error"],
        }

    if not data.get("found"):
        return {
            "found": False,
            "in_cart": False,
            "summary_count": 0,
            "items_count": 0,
            "items": [],
            "error": "mage-cache-storage is missing",
        }

    cart = data.get("cart")
    if not isinstance(cart, dict):
        return {
            "found": True,
            "in_cart": False,
            "summary_count": 0,
            "items_count": 0,
            "items": [],
            "error": "Magento cart data not found",
        }

    raw_items = cart.get("items")
    if isinstance(raw_items, list):
        items = raw_items
    elif isinstance(raw_items, dict):
        items = list(raw_items.values())
    else:
        items = []

    summary_count = to_int(cart.get("summary_count"))
    items_count = len(items)

    return {
        "found": True,
        "in_cart": summary_count > 0 or items_count > 0,
        "summary_count": summary_count,
        "items_count": items_count,
        "items": items,
        "subtotal": cart.get("subtotalAmount"),
        "page_url": page.url,
    }


@TOOLS.action(
    "Verify the Magento shopping cart by reading localStorage['mage-cache-storage'] "
    "from a tab belonging to the current target site's host. Returns found, in_cart, "
    "summary_count, items_count and the cart items."
)
async def verify_magento_cart() -> dict[str, Any]:
    """Read the current site's Magento cart through the shared CDP browser."""
    if not CURRENT_URL:
        return {
            "found": False,
            "in_cart": False,
            "summary_count": 0,
            "items_count": 0,
            "items": [],
            "error": "Current target URL is not set",
        }

    if CDP_BROWSER is None:
        return {
            "found": False,
            "in_cart": False,
            "summary_count": 0,
            "items_count": 0,
            "items": [],
            "error": "CDP browser connection is not initialized",
        }

    pages = get_site_pages(CDP_BROWSER, CURRENT_URL)
    if not pages:
        return {
            "found": False,
            "in_cart": False,
            "summary_count": 0,
            "items_count": 0,
            "items": [],
            "error": f"No browser tab found for {urlsplit(CURRENT_URL).hostname}",
        }

    last_result: dict[str, Any] | None = None
    for page in reversed(pages):
        result = await read_cart_from_page(page)
        if result.get("found"):
            return result
        last_result = result

    return last_result or {
        "found": False,
        "in_cart": False,
        "summary_count": 0,
        "items_count": 0,
        "items": [],
        "error": "Magento cart storage was not found",
    }


# -----------------------------------------------------------------------------
# Store and Cloudflare inspection
# -----------------------------------------------------------------------------

INSPECT_PAGE_SCRIPT = """() => {
    const title = document.title || '';
    const text = (document.body?.innerText || '').toLowerCase();
    const html = (document.documentElement?.outerHTML || '').toLowerCase();
    const scriptUrls = Array.from(document.scripts, script => script.src || '').join(' ').toLowerCase();

    let storageKeys = [];
    try {
        storageKeys = Object.keys(window.localStorage || {}).map(key => key.toLowerCase());
    } catch (error) {
        // Some pages restrict storage access. Other platform markers remain usable.
    }

    const source = `${html} ${text} ${scriptUrls}`;
    return {
        title,
        url: location.href,
        storage_keys: storageKeys,
        signals: {
            shopify: Boolean(window.Shopify) || source.includes('cdn.shopify.com') ||
                source.includes('/cart.js') || source.includes('powered by shopify') ||
                storageKeys.some(key => key.startsWith('shopify:')),
            woocommerce: source.includes('woocommerce') || source.includes('/wp-content/') ||
                source.includes('/wp-json/'),
            shopware: Boolean(window.shopware) || source.includes('shopware'),
            jtl: source.includes('jtl-'),
            magento_storage: storageKeys.includes('mage-cache-storage'),
            magento: source.includes('magento') || source.includes('mage-cache-storage')
        },
        challenge: {
            just_a_moment: title.toLowerCase().includes('just a moment') || text.includes('just a moment'),
            attention_required: title.toLowerCase().includes('attention required') || text.includes('attention required'),
            challenge_form: Boolean(document.querySelector('#challenge-form')),
            challenge_running: Boolean(document.querySelector('#challenge-running')) ||
                html.includes('challenge-running'),
            captcha: title.toLowerCase().includes('captcha') ||
                (text.includes('captcha') && (text.includes('challenge') || text.includes('verify you are human')))
        }
    };
}"""


async def inspect_current_site(browser: PlaywrightBrowser, url: str) -> dict[str, Any]:
    pages = get_site_pages(browser, url)
    if not pages:
        return {
            "page_found": False,
            "platform": "unknown",
            "cloudflare": False,
            "markers": [],
            "page_url": None,
        }

    page = pages[-1]
    try:
        info = await page.evaluate(INSPECT_PAGE_SCRIPT)
    except Exception as error:
        return {
            "page_found": True,
            "platform": "unknown",
            "cloudflare": False,
            "markers": [],
            "page_url": page.url,
            "inspection_error": str(error),
        }

    markers: list[str] = []
    challenge = info.get("challenge", {})
    for field, marker in (
        ("just_a_moment", "page: Just a moment"),
        ("attention_required", "page: Attention Required"),
        ("challenge_form", "element: #challenge-form"),
        ("challenge_running", "element: #challenge-running"),
        ("captcha", "page: CAPTCHA challenge"),
    ):
        if challenge.get(field):
            markers.append(marker)

    try:
        context = page.context
        cookies = await context.cookies([url])
        cookie_names = {str(cookie.get("name", "")).lower() for cookie in cookies}
        if "__cf_bm" in cookie_names:
            markers.append("cookie: __cf_bm")
        if "cf_clearance" in cookie_names:
            markers.append("cookie: cf_clearance")
    except Exception:
        pass

    signals = info.get("signals", {})
    platform = "unknown"
    if signals.get("magento_storage"):
        platform = "Magento"
    elif signals.get("shopify"):
        platform = "Shopify"
    elif signals.get("woocommerce"):
        platform = "WooCommerce"
    elif signals.get("shopware"):
        platform = "Shopware"
    elif signals.get("jtl"):
        platform = "JTL"
    elif signals.get("magento"):
        platform = "Magento"

    return {
        "page_found": True,
        "platform": platform,
        "cloudflare": bool(markers),
        "markers": sorted(set(markers)),
        "page_url": info.get("url", page.url),
        "title": info.get("title", ""),
        "storage_keys": info.get("storage_keys", []),
    }


async def add_cloudflare_response_marker(
    response: Any,
    inspection: dict[str, Any],
) -> None:
    if response is None or response.status != 403:
        return

    try:
        headers = await response.all_headers()
    except Exception:
        headers = {}

    server = str(headers.get("server", "")).lower()
    if "cloudflare" in server:
        inspection.setdefault("markers", []).append("HTTP 403 / Server: Cloudflare")
        inspection["cloudflare"] = True


# -----------------------------------------------------------------------------
# Browser launcher and CDP connection
# -----------------------------------------------------------------------------


def check_cdp_endpoint(url: str) -> bool:
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"{url}/json/version", timeout=1):
            return True
    except Exception:
        return False


async def wait_for_cdp(url: str, timeout: int) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout

    while loop.time() < deadline:
        if await asyncio.to_thread(check_cdp_endpoint, url):
            return
        await asyncio.sleep(0.25)

    raise TimeoutError(f"Chromium CDP endpoint did not become ready: {url}")


async def start_browser(
    args: argparse.Namespace,
) -> tuple[Playwright, BrowserContext, PlaywrightBrowser, Path | None]:
    global CDP_URL

    playwright = await async_playwright().start()
    temporary_profile: Path | None = None
    browser_context: BrowserContext | None = None

    if args.profile_dir:
        profile_dir = args.profile_dir.expanduser().resolve()
        profile_dir.mkdir(parents=True, exist_ok=True)
    else:
        temporary_profile = Path(tempfile.mkdtemp(prefix="magento-agent-"))
        profile_dir = temporary_profile

    CDP_URL = f"http://{CDP_HOST}:{args.cdp_port}"
    chromium_args = [
        f"--remote-debugging-port={args.cdp_port}",
        "--remote-allow-origins=*",
    ]

    launch_options: dict[str, Any] = {
        "headless": args.headless,
        "args": chromium_args,
    }

    if args.channel:
        launch_options["channel"] = args.channel
    if args.executable_path:
        launch_options["executable_path"] = str(args.executable_path.expanduser().resolve())
    if args.proxy:
        launch_options["proxy"] = {"server": args.proxy}
    if args.user_agent:
        launch_options["user_agent"] = args.user_agent
    if args.viewport:
        launch_options["viewport"] = args.viewport

    try:
        # user_data_dir is a required positional argument in Playwright.
        browser_context = await playwright.chromium.launch_persistent_context(
            str(profile_dir),
            **launch_options,
        )

        if args.stealth_js:
            stealth_path = args.stealth_js.expanduser().resolve()
            await browser_context.add_init_script(
                stealth_path.read_text(encoding="utf-8")
            )

        if args.cookies:
            cookies_path = args.cookies.expanduser().resolve()
            cookie_data = json.loads(cookies_path.read_text(encoding="utf-8"))
            if isinstance(cookie_data, dict):
                cookie_data = cookie_data.get("cookies", [])
            if not isinstance(cookie_data, list):
                raise ValueError("Cookies file must contain a JSON list or an object with a 'cookies' list")
            await browser_context.add_cookies(cookie_data)

        await wait_for_cdp(CDP_URL, args.cdp_startup_timeout)
        cdp_browser = await playwright.chromium.connect_over_cdp(CDP_URL)

        return playwright, browser_context, cdp_browser, temporary_profile

    except Exception:
        if browser_context is not None:
            await browser_context.close()
        await playwright.stop()
        if temporary_profile:
            shutil.rmtree(temporary_profile, ignore_errors=True)
        raise


async def connect_browser_use() -> Browser:
    browser = Browser(cdp_url=CDP_URL, keep_alive=True)
    await browser.start()
    return browser


# -----------------------------------------------------------------------------
# Agent prompt, result parsing and independent verification
# -----------------------------------------------------------------------------


def build_agent_task(url: str) -> str:
    return f"""You are an autonomous e-commerce browser automation agent.

Target website: {url}

Your task is to inspect the actual website, identify its platform and page type,
add exactly one product to the cart only when the platform is Magento, verify
that cart through the registered tool, and reach the shipping address form.

Follow these steps in order:

1. DETECT AND INSPECT
- Inspect the page that is actually open. Determine whether it is a homepage,
  category/listing, product page, search page, cart, checkout, CMS page or error page.
- Identify the actual shop platform: Magento, Shopify, WooCommerce, Shopware,
  JTL, another platform, or unknown. Use page content, scripts and browser storage.
- Check for Cloudflare: "Just a moment...", "Attention Required", CAPTCHA,
  #challenge-form, #challenge-running, __cf_bm or cf_clearance.
- If Cloudflare blocks access, report the marker and stop. Never bypass CAPTCHA
  or anti-bot protection and do not spend steps retrying it.
- If the platform is not Magento, report the detected platform and stop. A missing
  mage-cache-storage key on another platform is expected, not an add-to-cart failure.

2. DISMISS OVERLAYS
- Before interacting, dismiss obstructing cookie consent banners, Usercentrics,
  CookieFirst, eRecht24, newsletter popups, age/region gates, chat widgets and modals.
- Prefer "Accept all", "Alle akzeptieren" or "Alles akzeptieren" when available.
  Otherwise use a reasonable dismissal option.
- Re-check for overlays after every navigation. Never click through an overlay.
- A hard CAPTCHA or login wall is a blocker; report it and stop.

3. FIND AND ADD ONE PRODUCT
- Continue only on an accessible Magento store.
- Inspect the current page before navigating. If it is already a product page,
  inspect that product. If it is a homepage or listing, open a suitable product.
- Prefer an in-stock simple product without configurable options. If options are
  required, select valid options such as size or color.
- Add exactly one unit of exactly one product. Wait for the site response and
  inspect success/error feedback and the cart counter when available.
- Do not repeatedly browse products and do not add more than one product.

4. VERIFY THE CART
- After attempting Add to Cart, call verify_magento_cart as a registered tool /
  function call. Do not write it as Python code and do not fabricate its result.
- Treat the cart as present only when the actual tool response has in_cart: true.
- If the tool returns false, inspect the real cart state and report failure.

5. PROCEED TO CHECKOUT
- Only after the tool confirms in_cart: true, open the cart and confirm the product.
- Select "Proceed to Checkout", "Zur Kasse", "Checkout" or "Kasse" as appropriate.
- Reach the delivery/shipping address form with fields such as email, first name,
  last name, street, ZIP/postal code, city, country and phone.
- Do not fill personal information, enter payment details or submit an order.
- Scroll the form into view and leave the browser on that form.

6. FINAL REPORT
Return one JSON object with these fields:
{{
  "platform": "Magento, Shopify, WooCommerce, Shopware, JTL, other, or unknown",
  "cloudflare": false,
  "online_store": true,
  "page_loaded": true,
  "cart_add_attempted": false,
  "cart_verified": false,
  "cart_item_count": 0,
  "checkout_reached": false,
  "error": null,
  "description": "Brief description of actions actually completed"
}}

Report only actions that actually happened. Never claim that an operation succeeded
unless the browser or registered tool confirmed it.
"""


def parse_agent_report(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return value

    if not isinstance(value, str):
        return None

    candidate = value.strip()
    if candidate.startswith("```"):
        candidate = re.sub(r"^```(?:json)?\s*", "", candidate, flags=re.IGNORECASE)
        candidate = re.sub(r"\s*```$", "", candidate)

    try:
        parsed = json.loads(candidate)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        decoder = json.JSONDecoder()
        for position, character in enumerate(candidate):
            if character != "{":
                continue
            try:
                parsed, _ = decoder.raw_decode(candidate[position:])
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                return parsed

    return None


def get_agent_final_result(history: Any) -> str:
    final_result = getattr(history, "final_result", None)
    if callable(final_result):
        value = final_result()
    else:
        value = getattr(history, "text", None)

    if value is None:
        value = str(history)
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def item_identity(item: dict[str, Any]) -> str | None:
    for field in ("sku", "product_id", "item_id", "id"):
        value = item.get(field)
        if value not in (None, ""):
            return f"{field}:{value}"

    name = item.get("name") or item.get("product_name")
    if name:
        return f"name:{name}"

    product_url = item.get("product_url") or item.get("url")
    if product_url:
        return f"url:{product_url}"

    return None


def item_quantity(item: dict[str, Any]) -> int:
    return to_int(item.get("qty", item.get("quantity", 1))) or 1


def cart_has_new_item(before: dict[str, Any], after: dict[str, Any]) -> bool:
    if not after.get("in_cart"):
        return False

    if after.get("summary_count", 0) > before.get("summary_count", 0):
        return True
    if after.get("items_count", 0) > before.get("items_count", 0):
        return True

    before_quantities: dict[str, int] = defaultdict(int)
    after_quantities: dict[str, int] = defaultdict(int)

    for item in before.get("items", []):
        if isinstance(item, dict):
            identity = item_identity(item)
            if identity:
                before_quantities[identity] += item_quantity(item)

    for item in after.get("items", []):
        if isinstance(item, dict):
            identity = item_identity(item)
            if identity:
                after_quantities[identity] += item_quantity(item)

    return any(
        quantity > before_quantities.get(identity, 0)
        for identity, quantity in after_quantities.items()
    )


async def run_agent(
    browser: Browser,
    task: str,
    model: str,
    max_steps: int,
    timeout: int,
) -> Any:
    llm_name = model if model.startswith("deepseek:") else f"deepseek:{model}"
    agent = Agent(
        task=task,
        llm=llm_name,
        browser=browser,
        tools=TOOLS,
        judge=False,
    )
    return await agent.run(max_steps=max_steps, timeout=timeout)


# -----------------------------------------------------------------------------
# Checkout screenshot and result persistence
# -----------------------------------------------------------------------------

CHECKOUT_PATH_MARKERS = ("checkout", "onepage", "kasse", "cassa")


def resolve_output_path(path: Path) -> Path:
    return path.expanduser().resolve() if path.is_absolute() else (BASE_DIR / path).resolve()


async def find_checkout_page(browser: PlaywrightBrowser, url: str) -> Page | None:
    candidates: list[Page] = []
    for page in get_site_pages(browser, url):
        path = (urlsplit(page.url).path or "").lower()
        if any(marker in path for marker in CHECKOUT_PATH_MARKERS):
            candidates.append(page)

    return candidates[-1] if candidates else None


async def save_checkout_screenshot(
    browser: PlaywrightBrowser,
    url: str,
    index: int,
    screenshot_dir: Path,
) -> str:
    checkout_page = await find_checkout_page(browser, url)
    if checkout_page is None:
        raise RuntimeError("Checkout page was not found on the current site's host")

    domain = normalize_host(urlsplit(url).hostname) or "unknown"
    safe_domain = re.sub(r"[^a-zA-Z0-9._-]+", "_", domain)
    screenshot_dir.mkdir(parents=True, exist_ok=True)
    screenshot_path = screenshot_dir / f"{index:02d}_{safe_domain}.png"

    await checkout_page.screenshot(path=str(screenshot_path), full_page=True)

    try:
        return str(screenshot_path.resolve().relative_to(BASE_DIR))
    except ValueError:
        return str(screenshot_path.resolve())


def save_results(results: list[dict[str, Any]], output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(results, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


# -----------------------------------------------------------------------------
# CLI and orchestration
# -----------------------------------------------------------------------------


def parse_viewport(value: str) -> dict[str, int]:
    match = re.fullmatch(r"\s*(\d+)\s*[xX]\s*(\d+)\s*", value)
    if not match:
        raise argparse.ArgumentTypeError("Viewport must use WIDTHxHEIGHT, for example 1365x900")

    width, height = (int(part) for part in match.groups())
    if width < 1 or height < 1:
        raise argparse.ArgumentTypeError("Viewport dimensions must be positive")
    return {"width": width, "height": height}


def env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def parse_args() -> argparse.Namespace:
    pre_parser = argparse.ArgumentParser(add_help=False)
    pre_parser.add_argument("--env-file", type=Path, default=BASE_DIR.parent / ".env")
    pre_args, _ = pre_parser.parse_known_args()

    # Load the selected env file before argparse reads environment defaults.
    load_dotenv(pre_args.env_file.expanduser(), override=False)

    parser = argparse.ArgumentParser(
        description="AI browser agent: add one Magento product and capture checkout"
    )
    parser.add_argument("--urls", type=Path, default=Path(os.getenv("MAGENTO_URLS", str(URLS_FILE))))
    parser.add_argument("--env-file", type=Path, default=pre_args.env_file)
    parser.add_argument(
        "--cdp-port",
        type=int,
        default=int(os.getenv("MAGENTO_CDP_PORT", "9222")),
    )
    parser.add_argument("--cdp-startup-timeout", type=int, default=int(os.getenv("MAGENTO_CDP_STARTUP_TIMEOUT", "20")))
    parser.add_argument("--profile-dir", type=Path, default=os.getenv("MAGENTO_PROFILE_DIR"))
    parser.add_argument("--channel", choices=("chrome", "msedge"), default=os.getenv("MAGENTO_CHANNEL"))
    parser.add_argument("--executable-path", type=Path, default=os.getenv("MAGENTO_EXECUTABLE_PATH"))
    parser.add_argument(
        "--headless",
        action=argparse.BooleanOptionalAction,
        default=env_bool("MAGENTO_HEADLESS", False),
    )
    parser.add_argument("--proxy", default=os.getenv("MAGENTO_PROXY"))
    parser.add_argument("--user-agent", default=os.getenv("MAGENTO_USER_AGENT"))
    parser.add_argument("--viewport", type=parse_viewport, default=os.getenv("MAGENTO_VIEWPORT"))
    parser.add_argument("--cookies", type=Path, default=os.getenv("MAGENTO_COOKIES"))
    parser.add_argument("--stealth-js", type=Path, default=os.getenv("MAGENTO_STEALTH_JS"))
    parser.add_argument("--model", default=os.getenv("DEEPSEEK_MODEL", "deepseek-flash"))
    parser.add_argument("--timeout", type=int, default=int(os.getenv("MAGENTO_TIMEOUT", "240")))
    parser.add_argument("--max-steps", type=int, default=int(os.getenv("MAGENTO_MAX_STEPS", "35")))
    parser.add_argument(
        "--stop-on-success",
        action="store_true",
        help="Stop after the first independently verified cart addition",
    )
    parser.add_argument(
        "--screenshot-dir",
        type=Path,
        default=Path(os.getenv("MAGENTO_SCREENSHOT_DIR", str(DEFAULT_SCREENSHOT_DIR))),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(os.getenv("MAGENTO_OUTPUT", str(DEFAULT_OUTPUT))),
    )

    args = parser.parse_args()

    if args.max_steps < 1:
        parser.error("--max-steps must be at least 1")
    if args.timeout < 1:
        parser.error("--timeout must be at least 1")
    if args.cdp_startup_timeout < 1:
        parser.error("--cdp-startup-timeout must be at least 1")
    if not 1 <= args.cdp_port <= 65535:
        parser.error("--cdp-port must be between 1 and 65535")
    if args.channel and args.executable_path:
        parser.error("Use either --channel or --executable-path, not both")

    if args.profile_dir:
        args.profile_dir = Path(args.profile_dir)
    if args.cookies:
        args.cookies = Path(args.cookies)
    if args.stealth_js:
        args.stealth_js = Path(args.stealth_js)
    if isinstance(args.viewport, str):
        try:
            args.viewport = parse_viewport(args.viewport)
        except argparse.ArgumentTypeError as error:
            parser.error(str(error))

    if not os.getenv("DEEPSEEK_API_KEY"):
        parser.error("DEEPSEEK_API_KEY is missing. Set it in the selected .env file or environment.")

    return args


async def process_url(
    browser_use: Browser,
    cdp_browser: PlaywrightBrowser,
    browser_context: BrowserContext,
    url: str,
    index: int,
    args: argparse.Namespace,
    results: list[dict[str, Any]],
    output_path: Path,
    screenshot_dir: Path,
) -> dict[str, Any]:
    global CURRENT_URL
    CURRENT_URL = url

    result: dict[str, Any] = {
        "url": url,
        "platform": "unknown",
        "cloudflare": False,
        "cloudflare_markers": [],
        "status": "processing",
        "agent_success": False,
        "cart_add_attempted": False,
        "cart_verified": False,
        "cart_item_count": 0,
        "cart_line_count": 0,
        "cart_summary_count": 0,
        "checkout_reached": False,
        "cart_status": "not_attempted",
        "error": None,
        "final_result": None,
        "cart": None,
        "screenshot": None,
    }

    print(f"\n{'=' * 72}\nProcessing: {url}\n{'=' * 72}")

    try:
        # One fresh tab per URL keeps navigation isolated; cart reads remain host-scoped.
        page = await browser_context.new_page()
        response = None
        try:
            response = await page.goto(
                url,
                wait_until="domcontentloaded",
                timeout=args.timeout * 1000,
            )
        except Exception as navigation_error:
            result["error"] = str(navigation_error)

        inspection = await inspect_current_site(cdp_browser, url)
        await add_cloudflare_response_marker(response, inspection)

        result["platform"] = inspection.get("platform", "unknown")
        result["cloudflare"] = bool(inspection.get("cloudflare"))
        result["cloudflare_markers"] = inspection.get("markers", [])

        if result["cloudflare"]:
            result["status"] = "blocked"
            result["error"] = "blocked by Cloudflare: " + ", ".join(result["cloudflare_markers"])
            print(result["error"])
            results.append(result)
            save_results(results, output_path)
            return result

        if not inspection.get("page_found"):
            result["status"] = "unavailable"
            result["error"] = result["error"] or "The target page did not load"
            results.append(result)
            save_results(results, output_path)
            print(result["error"])
            return result

        # Capture the cart before the agent acts. A missing Magento key at this
        # point is valid for a new/empty cart and for non-Magento platforms.
        baseline = await verify_magento_cart()

        history = await run_agent(
            browser=browser_use,
            task=build_agent_task(url),
            model=args.model,
            max_steps=args.max_steps,
            timeout=args.timeout,
        )

        agent_final = get_agent_final_result(history)
        report = parse_agent_report(agent_final)
        result["final_result"] = agent_final
        agent_success = getattr(history, "success", False)
        if callable(agent_success):
            agent_success = agent_success()
        result["agent_success"] = bool(agent_success)

        # Re-inspect the actual page after the agent has finished.
        final_inspection = await inspect_current_site(cdp_browser, url)
        if final_inspection.get("platform") != "unknown":
            result["platform"] = final_inspection["platform"]
        elif report and report.get("platform"):
            result["platform"] = str(report["platform"])

        result["cloudflare"] = bool(final_inspection.get("cloudflare"))
        result["cloudflare_markers"] = final_inspection.get("markers", [])
        if report and report.get("cloudflare") and not result["cloudflare"]:
            result["cloudflare"] = True
            result["cloudflare_markers"].append("reported by agent")

        if report:
            result["cart_add_attempted"] = bool(report.get("cart_add_attempted", False))
            result["agent_reported_checkout_reached"] = bool(report.get("checkout_reached", False))
            result["error"] = report.get("error") or result["error"]

        if result["cloudflare"]:
            result["status"] = "blocked"
            result["error"] = "blocked by Cloudflare: " + ", ".join(result["cloudflare_markers"])
            result["cart_status"] = "not_verified"
            results.append(result)
            save_results(results, output_path)
            return result

        if not report:
            result["status"] = "invalid_report"
            result["error"] = result["error"] or "Agent did not return a valid JSON object"
            results.append(result)
            save_results(results, output_path)
            return result

        page_loaded = report.get("page_loaded") is not False
        if not page_loaded:
            result["status"] = "unavailable"
            results.append(result)
            save_results(results, output_path)
            return result

        platform_name = str(result.get("platform", "unknown")).strip().lower()
        is_magento = platform_name.startswith("magento") or platform_name == "magento 2"

        if not is_magento:
            result["cart_status"] = "not_applicable"
            result["status"] = "non_magento" if platform_name != "unknown" else "platform_unknown"
            results.append(result)
            save_results(results, output_path)
            print(f"Detected platform: {result['platform']}; Magento cart check is not applicable.")
            return result

        # Independent ground-truth read: do not trust the agent's JSON claim.
        verification = await verify_magento_cart()
        result["cart"] = verification
        result["cart_item_count"] = verification.get("summary_count", 0)
        result["cart_line_count"] = verification.get("items_count", 0)
        result["cart_summary_count"] = verification.get("summary_count", 0)

        baseline_is_readable = isinstance(baseline, dict) and not (
            baseline.get("error") and baseline.get("error") != "mage-cache-storage is missing"
        )
        if baseline_is_readable:
            result["cart_verified"] = cart_has_new_item(baseline, verification)
        else:
            result["cart_verified"] = False
            result["error"] = result["error"] or "Could not capture the cart baseline before agent actions"

        if not verification.get("in_cart"):
            result["cart_status"] = "not_verified"
            result["error"] = result["error"] or verification.get("error") or "Magento cart is empty"
            result["status"] = "cart_not_verified"
            results.append(result)
            save_results(results, output_path)
            return result

        if not result["cart_verified"]:
            result["cart_status"] = "not_verified"
            result["error"] = result["error"] or "Cart contents did not change after the agent action"
            result["status"] = "cart_not_verified"
            results.append(result)
            save_results(results, output_path)
            return result

        result["cart_status"] = "verified"

        checkout_page = await find_checkout_page(cdp_browser, url)
        result["checkout_reached"] = checkout_page is not None
        if not checkout_page:
            result["status"] = "checkout_not_reached"
            result["error"] = result["error"] or "Cart verified, but checkout page was not found"
            results.append(result)
            save_results(results, output_path)
            return result

        try:
            result["screenshot"] = await save_checkout_screenshot(
                browser=cdp_browser,
                url=url,
                index=index,
                screenshot_dir=screenshot_dir,
            )
            result["status"] = "completed"
            print(f"Checkout screenshot saved: {result['screenshot']}")
        except Exception as screenshot_error:
            result["status"] = "screenshot_error"
            result["error"] = f"Screenshot failed: {screenshot_error}"

        print("Cart independently verified.")
        print(f"Cart quantity: {result['cart_item_count']}; line items: {result['cart_line_count']}")

    except Exception as error:
        result["status"] = "error"
        result["error"] = str(error)
        print(f"Failed to process {url}: {error}")

    results.append(result)
    save_results(results, output_path)
    return result


async def main() -> None:
    global CDP_BROWSER

    args = parse_args()
    urls_path = resolve_output_path(args.urls)
    output_path = resolve_output_path(args.output)
    screenshot_dir = resolve_output_path(args.screenshot_dir)
    urls = load_urls(urls_path)

    if not urls:
        print(f"No URLs found in {urls_path}")
        return

    print(f"Loaded {len(urls)} URL(s)")
    print(f"Results file: {output_path}")
    print(f"Screenshots directory: {screenshot_dir}")

    results: list[dict[str, Any]] = []
    playwright: Playwright | None = None
    browser_context: BrowserContext | None = None
    cdp_browser: PlaywrightBrowser | None = None
    browser_use: Browser | None = None
    temporary_profile: Path | None = None

    try:
        playwright, browser_context, cdp_browser, temporary_profile = await start_browser(args)
        CDP_BROWSER = cdp_browser
        browser_use = await connect_browser_use()
        print("Browser-Use connected to the Playwright browser over CDP.")

        for index, url in enumerate(urls, start=1):
            result = await process_url(
                browser_use=browser_use,
                cdp_browser=cdp_browser,
                browser_context=browser_context,
                url=url,
                index=index,
                args=args,
                results=results,
                output_path=output_path,
                screenshot_dir=screenshot_dir,
            )

            if args.stop_on_success and result.get("cart_verified"):
                print("Verified cart detected. Stopping as requested.")
                break

    finally:
        CDP_BROWSER = None

        if browser_use is not None:
            await browser_use.stop()
        if cdp_browser is not None:
            # Disconnects Playwright's CDP client; it does not terminate Chromium.
            await cdp_browser.close()
        if browser_context is not None:
            await browser_context.close()
        if playwright is not None:
            await playwright.stop()
        if temporary_profile is not None:
            shutil.rmtree(temporary_profile, ignore_errors=True)

    save_results(results, output_path)
    print(f"Results saved: {output_path}")


if __name__ == "__main__":
    asyncio.run(main())
