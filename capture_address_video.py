from __future__ import annotations

import argparse
import asyncio
import importlib.util
import importlib.metadata
import json
import os
import re
import sys
from pathlib import Path
from types import SimpleNamespace

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
AGENT_PATH = BASE_DIR / "ai-browser-agent" / "magento_cart_agent.py"
sys.path.insert(0, str(BASE_DIR))
sys.path.insert(0, str(AGENT_PATH.parent))

from video_client import UploadVideoDetails
from web_service import get_db_connection

spec = importlib.util.spec_from_file_location("magento_cart_agent", AGENT_PATH)
agent = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = agent
spec.loader.exec_module(agent)


def parse_args() -> argparse.Namespace:
    pre_parser = argparse.ArgumentParser(add_help=False)
    pre_parser.add_argument("--env-file", type=Path, default=BASE_DIR / ".env")
    pre_args, _ = pre_parser.parse_known_args()
    load_dotenv(pre_args.env_file, override=False)
    parser = argparse.ArgumentParser(description="Record QWFV address entry on Magento checkout")
    parser.add_argument("--company")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--extension-dir", type=Path, default=Path(os.getenv("QWFV_EXTENSION_DIR", str(BASE_DIR / "extensions" / "qwfv-integration-chrome-extension-1.0.0"))))
    parser.add_argument("--profile-dir", type=Path, default=Path(os.getenv("QWFV_PROFILE_DIR", str(BASE_DIR / ".chrome-profile"))))
    parser.add_argument("--server", default=os.getenv("SERVER_URL", "http://127.0.0.1"))
    parser.add_argument("--video-dir", type=Path, default=Path(os.getenv("VIDEO_DIR", str(BASE_DIR / "videos"))))
    parser.add_argument("--width", type=int, default=int(os.getenv("QWFV_VIDEO_WIDTH", "1280")))
    parser.add_argument("--height", type=int, default=int(os.getenv("QWFV_VIDEO_HEIGHT", "720")))
    parser.add_argument("--stop-on-first", action="store_true")
    parser.add_argument("--env-file", type=Path, default=pre_args.env_file)
    parser.add_argument("--output", type=Path, default=BASE_DIR / "results.json")
    parser.add_argument("--timeout", type=int, default=240)
    parser.add_argument("--max-steps", type=int, default=35)
    parser.add_argument("--model", default=os.getenv("DEEPSEEK_MODEL", "deepseek-chat"))
    parser.add_argument("--cdp-port", type=int, default=9222)
    parser.add_argument("--cdp-startup-timeout", type=int, default=20)
    args = parser.parse_args()

    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be >= 1")
    if args.width < 1 or args.height < 1:
        parser.error("--width and --height must be >= 1")
    if args.timeout < 1 or args.max_steps < 1:
        parser.error("--timeout and --max-steps must be >= 1")
    if not 1 <= args.cdp_port <= 65535:
        parser.error("--cdp-port must be between 1 and 65535")

    def resolve_project_path(path: Path) -> Path:
        path = path.expanduser()
        return path.resolve() if path.is_absolute() else (BASE_DIR / path).resolve()

    args.extension_dir = resolve_project_path(args.extension_dir)
    args.profile_dir = resolve_project_path(args.profile_dir)
    args.video_dir = resolve_project_path(args.video_dir)
    args.output = resolve_project_path(args.output)
    args.server = args.server.rstrip("/")

    if not args.server.startswith(("http://", "https://")):
        parser.error("--server must be an http:// or https:// URL")
    if not (args.extension_dir / "manifest.json").is_file():
        parser.error(f"QWFV manifest.json not found: {args.extension_dir}")

    args.profile_dir.mkdir(parents=True, exist_ok=True)
    args.video_dir.mkdir(parents=True, exist_ok=True)
    return args


def get_pending_companies(company_name: str | None, limit: int | None) -> list[tuple]:
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            query = """
                SELECT c.id, c.company_name, c.web, c.country,
                       c.postcode, c.city, c.street, c.house_no
                FROM companies c
                WHERE NOT EXISTS (
                    SELECT 1 FROM videos v
                    WHERE v.company_name = c.company_name
                      AND COALESCE(NULLIF(BTRIM(v.video_url), ''), NULL) IS NOT NULL
                )
            """
            params: list[object] = []
            if company_name:
                query += " AND c.company_name = %s"
                params.append(company_name)
            query += " ORDER BY c.id"
            if limit is not None:
                query += " LIMIT %s"
                params.append(limit)
            cursor.execute(query, params)
            return cursor.fetchall()
    finally:
        connection.close()


def read_company(company_id: int) -> tuple:
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT id, company_name, web, country, postcode, city, street, house_no FROM companies WHERE id = %s",
                (company_id,),
            )
            row = cursor.fetchone()
            if row is None:
                raise LookupError(f"Company id={company_id} disappeared")
            return row
    finally:
        connection.close()


def fill_missing_address(company: tuple) -> tuple[tuple, str]:
    company_id, company_name, web, country, postcode, city, street, house_no = company
    missing = any(not str(value or "").strip() for value in (postcode, city, street, house_no))
    source = "DB"
    if missing:
        if not os.getenv("DEEPSEEK_API_KEY"):
            raise RuntimeError("DEEPSEEK_API_KEY is required for Impressum fallback")

        # Import after parse_args() has loaded the selected .env file so that
        # enrich_companies reads the configured DEEPSEEK_MODEL value.
        from enrich_companies import process_company

        process_company(company)
        connection = get_db_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT raw_json FROM companies WHERE id = %s", (company_id,))
                raw_row = cursor.fetchone()
                legal_data = raw_row[0] if raw_row else None
                if isinstance(legal_data, str):
                    legal_data = json.loads(legal_data)
                postal = (legal_data or {}).get("postal_address") or {}
                if isinstance(postal, str):
                    postal = {}
                extracted = {
                    "postcode": postal.get("postcode"),
                    "city": postal.get("city"),
                    "street": postal.get("street"),
                    "house_no": postal.get("house_no"),
                }
                cursor.execute(
                    """
                    UPDATE companies SET
                        postcode = COALESCE(NULLIF(BTRIM(postcode), ''), NULLIF(BTRIM(%s), '')),
                        city = COALESCE(NULLIF(BTRIM(city), ''), NULLIF(BTRIM(%s), '')),
                        street = COALESCE(NULLIF(BTRIM(street), ''), NULLIF(BTRIM(%s), '')),
                        house_no = COALESCE(NULLIF(BTRIM(house_no), ''), NULLIF(BTRIM(%s), '')),
                        updated_at = NOW()
                    WHERE id = %s
                    """,
                    (extracted["postcode"], extracted["city"], extracted["street"], extracted["house_no"], company_id),
                )
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
        refreshed = read_company(company_id)
        _, _, _, country, postcode, city, street, house_no = refreshed
        source = "Impressum"
    values = {"postcode": postcode, "city": city, "street": street, "house_no": house_no}
    if any(not str(value or "").strip() for value in values.values()):
        connection = get_db_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute("UPDATE companies SET status = 3, updated_at = NOW() WHERE id = %s", (company_id,))
            connection.commit()
        finally:
            connection.close()
        raise ValueError("ADDRESS_INCOMPLETE: " + ", ".join(k for k, v in values.items() if not str(v or "").strip()))
    return refreshed if missing else company, source


def update_company_status(company_id: int, status: int = 0) -> None:
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute("UPDATE companies SET status = %s, updated_at = NOW() WHERE id = %s", (status, company_id))
        connection.commit()
    finally:
        connection.close()


def safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._") or "company"


async def find_visible_field(page, selectors):
    for selector in selectors:
        locator = page.locator(selector)
        count = await locator.count()

        for index in range(min(count, 20)):
            candidate = locator.nth(index)
            try:
                if await candidate.is_visible():
                    return candidate
            except Exception:
                continue

    raise LookupError(f"Checkout field not found: {selectors}")


async def input_value(field):
    try:
        return await field.input_value()
    except Exception:
        return (await field.text_content()) or ""

async def wait_for_address_match(field, target, timeout_ms=2500):
    deadline = asyncio.get_running_loop().time() + timeout_ms / 1000

    while asyncio.get_running_loop().time() < deadline:
        current = await input_value(field)

        if address_matches(current, target):
            return True

        await asyncio.sleep(0.2)

    return False

def normalize_address(value: str) -> str:
    """Normalize whitespace and case without changing address words."""
    return re.sub(r"\s+", " ", str(value or "")).strip().casefold()


def address_matches(actual: str, expected: str) -> bool:
    """Require a complete normalized match to avoid selecting another place."""
    return normalize_address(actual) == normalize_address(expected)

def normalize_street(value: str) -> str:
    value = normalize_address(value)
    value = value.replace("ß", "ss")

    # Раскрываем сокращение str. в конце названия улицы,
    # в том числе перед запятой, городом или номером дома.
    value = re.sub(r"str\.(?=\s|$|,)", "strasse", value)

    value = re.sub(r"[.,]", "", value)

    return value


def street_suggestion_matches(
    suggestion: str,
    expected_street: str,
    expected_city: str = "",
) -> bool:
    """Match a street suggestion, optionally validating its city."""
    parts = [part.strip() for part in str(suggestion).split(",")]

    if not parts:
        return False

    suggested_street = parts[0]

    if normalize_street(suggested_street) != normalize_street(expected_street):
        return False

    # If the suggestion contains a city, it must be the expected city.
    if expected_city and len(parts) > 1:
        suggestion_location = normalize_address(" ".join(parts[1:]))
        if normalize_address(expected_city) not in suggestion_location:
            return False

    return True

# QWFV markup can differ between Magento themes and extension builds.
# Keep selectors centralized so they can be adjusted after DOM inspection.
SUGGESTION_SELECTORS = (
    ".q-autocomplete-suggestions .q-autocomplete-suggestion, "
    '[role="listbox"] [role="option"], '
    '[role="listbox"] li, '
    '[role="option"], '
    '.ui-autocomplete li, '
    '[class*="autocomplete"] li, '
    '[class*="suggest"] li'
)

async def find_address_suggestion(
    page,
    target,
    field=None,
    field_name=None,
    city=None,
):
    """Find a matching visible address suggestion near the active input."""
    locator = page.locator(SUGGESTION_SELECTORS)

    try:
        count = await locator.count()
    except Exception:
        return None

    field_box = None

    if field is not None:
        try:
            field_box = await field.bounding_box()
        except Exception:
            pass

    for index in range(count):
        candidate = locator.nth(index)

        try:
            if not await candidate.is_visible():
                continue

            value = ""

            for attribute in ("val", "value", "data-value", "aria-label"):
                value = (await candidate.get_attribute(attribute)) or ""
                if value.strip():
                    break

            text = (await candidate.inner_text()).strip()

            # Ignore a stale dropdown belonging to another checkout field.
            if field_box is not None:
                option_box = await candidate.bounding_box()

                if option_box is not None:
                    horizontal_gap = max(
                        field_box["x"] - (option_box["x"] + option_box["width"]),
                        option_box["x"] - (field_box["x"] + field_box["width"]),
                        0,
                    )

                    vertical_gap = max(
                        field_box["y"] - (option_box["y"] + option_box["height"]),
                        option_box["y"] - (field_box["y"] + field_box["height"]),
                        0,
                    )

                    if (
                        horizontal_gap > max(field_box["width"], 80)
                        or vertical_gap > 350
                    ):
                        continue

            if field_name == "street":
                if (
                    street_suggestion_matches(text, target, city)
                    or street_suggestion_matches(value, target, city)
                ):
                    return candidate
            else:
                if (
                    address_matches(value, target)
                    or address_matches(text, target)
                ):
                    return candidate

        except Exception:
            continue

    return None


async def wait_for_address_suggestion(
    page,
    field,
    target,
    timeout_ms=600,
    field_name=None,
    city=None,
):
    """Poll for asynchronously rendered matching suggestions."""
    deadline = asyncio.get_running_loop().time() + timeout_ms / 1000

    while True:
        suggestion = await find_address_suggestion(
            page,
            target,
            field,
            field_name,
            city,
        )

        if suggestion is not None:
            return suggestion

        if asyncio.get_running_loop().time() >= deadline:
            return None

        await asyncio.sleep(0.15)


async def type_checkout_field(
    page,
    field,
    target,
    field_name,
    city=None,
):
    """Type an address and select the matching QWFV option using a mouse click."""
    target = str(target).strip()

    await field.click()
    await field.fill("")

    async def field_matches_target():
        current = await input_value(field)

        if field_name == "street":
            return normalize_street(current) == normalize_street(target)

        return address_matches(current, target)

    async def select_suggestion(suggestion):
        suggestion_text = (await suggestion.inner_text()).strip()

        print(
            f"[QWFV] Selecting {field_name}: {suggestion_text}"
        )

        box = await suggestion.bounding_box()

        if box is None:
            return False

        await page.mouse.click(
            box["x"] + box["width"] / 2,
            box["y"] + box["height"] / 2,
        )

        deadline = asyncio.get_running_loop().time() + 3

        while asyncio.get_running_loop().time() < deadline:
            if await field_matches_target():
                print(
                    f"[QWFV] {field_name} selected successfully: "
                    f"{await input_value(field)}"
                )
                return True

            await asyncio.sleep(0.15)

        raise RuntimeError(
            f"QWFV {field_name} suggestion was clicked, "
            f"but the field does not contain the expected value. "
            f"Expected: '{target}'. "
            f"Selected option: '{suggestion_text}'. "
            f"Current value: '{await input_value(field)}'"
        )

    for character in target:
        await field.type(character)

        # Task 5 requires a 500–700 ms pause after every character.
        await asyncio.sleep(0.6)

        suggestion = await wait_for_address_suggestion(
            page,
            field,
            target,
            timeout_ms=600,
            field_name=field_name,
            city=city,
        )

        if suggestion is not None:
            # Important: stop typing immediately after finding a match.
            return await select_suggestion(suggestion)

    # The final suggestion can arrive after the last key event/debounce.
    suggestion = await wait_for_address_suggestion(
        page,
        field,
        target,
        timeout_ms=2500,
        field_name=field_name,
        city=city,
    )

    if suggestion is not None:
        return await select_suggestion(suggestion)

    visible_options = []

    try:
        options = page.locator(SUGGESTION_SELECTORS)

        for index in range(min(await options.count(), 20)):
            option = options.nth(index)

            if await option.is_visible():
                text = (await option.inner_text()).strip()

                if text:
                    visible_options.append(text)

    except Exception:
        pass

    print(
        f"[QWFV] No matching {field_name} suggestion. "
        f"Visible options: {visible_options[:10]}"
    )

    raise RuntimeError(
        f"Could not find and select QWFV {field_name} suggestion "
        f"for '{target}'. "
        f"Current value: '{await input_value(field)}'. "
        f"Visible options: {visible_options[:10]}"
    )

async def enter_checkout_address(page, postcode, city, street, house_no):
    postcode = str(postcode).strip()
    city = str(city).strip()
    street = str(street).strip()
    house_no = str(house_no).strip()

    if not all((postcode, city, street, house_no)):
        raise ValueError("ADDRESS_INCOMPLETE: postal address has empty fields")

    country = await find_visible_field(page, (
        'select[name*="country"]',
        'select[id*="country"]',
        'select[name*="country_id"]',
    ))

    options = await country.locator("option").evaluate_all(
        "els => els.map(el => ({value: el.value, text: el.textContent.trim()}))"
    )

    country_option = next(
        (
            option for option in options
            if normalize_address(option["text"]) in {"deutschland", "germany"}
            or normalize_address(option["value"]) in {"de", "deu"}
        ),
        None,
    )

    if country_option is None:
        raise LookupError("Deutschland/Germany option not found")

    await country.select_option(value=country_option["value"])

    selected_country = await country.evaluate(
        """select => {
            const option = select.selectedOptions[0];

            return option
                ? {
                    value: option.value,
                    text: option.textContent.trim()
                }
                : null;
        }"""
    )

    if (
            selected_country is None
            or selected_country["value"] != country_option["value"]
            or normalize_address(selected_country["text"])
            != normalize_address(country_option["text"])
    ):
        raise RuntimeError(
            "Country selection could not be confirmed as Deutschland/Germany"
        )

    print(
        "[ADDRESS] Country confirmed: "
        f"{selected_country['text']} ({selected_country['value']})"
    )

    postcode_field = await find_visible_field(page, (
        'input[name*="postcode"]',
        'input[id*="postcode"]',
        'input[name*="zip"]',
        'input[id*="zip"]',
        'input[autocomplete="postal-code"]',
    ))

    await postcode_field.click()

    await postcode_field.press("Control+A")

    await page.keyboard.type(postcode)

    if normalize_address(
            await input_value(postcode_field)
    ) != normalize_address(postcode):
        raise RuntimeError(
            "Postcode value could not be confirmed"
        )

    city_field = await find_visible_field(page, (
        'input[name*="city"]',
        'input[id*="city"]',
        'input[autocomplete="address-level2"]',
    ))

    city_autofilled = await wait_for_address_match(city_field, city)

    if not city_autofilled:
        await type_checkout_field(page, city_field, city, "city")

    street_field = await find_visible_field(page, (
        'input[name*="street"]',
        'input[id*="street"]',
        'input[autocomplete="address-line1"]',
        'textarea[name*="street"]',
    ))

    street_suggested = await type_checkout_field(
        page,
        street_field,
        street,
        "street",
        city=city,
    )

    house_field = None

    for selector in (
        'input[name*="house"]',
        'input[id*="house"]',
        'input[name*="housenumber"]',
        'input[id*="housenumber"]',
    ):
        locator = page.locator(selector)

        for index in range(min(await locator.count(), 10)):
            candidate = locator.nth(index)

            if await candidate.is_visible():
                house_field = candidate
                break

        if house_field is not None:
            break

    if house_field is not None:
        await house_field.fill(house_no)
        actual_house = await input_value(house_field)

        if normalize_address(actual_house) != normalize_address(house_no):
            raise RuntimeError(
                f"House number was not entered: expected '{house_no}', "
                f"actual value '{actual_house}'"
            )

    else:
        current = (await input_value(street_field)).strip()

        if not normalize_address(current).endswith(normalize_address(house_no)):
            await street_field.click()
            await street_field.press("End")
            await page.keyboard.type(" " + house_no)
            await asyncio.sleep(0.7)

        final_street = (await input_value(street_field)).strip()

        normalized_street = normalize_street(street)
        normalized_final = normalize_street(final_street)

        if not normalized_final.startswith(normalized_street + " "):
            raise RuntimeError(
                f"Street value mismatch after house number entry: "
                f"'{final_street}', expected street '{street}' followed by house number"
            )

        if not normalize_address(final_street).endswith(normalize_address(house_no)):
            raise RuntimeError(
                f"House number was not entered: expected '{house_no}', "
                f"actual street value '{final_street}'"
            )

    return {
        "city_autofilled": city_autofilled,
        "street_suggested": street_suggested,
    }

async def wait_for_qwfv_extension(
    page,
    timeout_ms: int = 10000
) -> str:
    """Wait until the QWFV content script injects its autocomplete stylesheet."""

    deadline = (
        asyncio.get_running_loop().time()
        + timeout_ms / 1000
    )

    stylesheet_locator = page.locator(
        'link[rel="stylesheet"]'
    )

    while asyncio.get_running_loop().time() < deadline:
        try:
            stylesheet_urls = await stylesheet_locator.evaluate_all(
                "els => els.map(el => el.href || el.getAttribute('href') || '')"
            )
        except Exception:
            stylesheet_urls = []

        for stylesheet_url in stylesheet_urls:
            match = re.match(
                r"^chrome-extension://([^/]+)/css/qAutocomplete\.css(?:[?#].*)?$",
                stylesheet_url,
                flags=re.IGNORECASE,
            )

            if match:
                extension_id = match.group(1)

                print(
                    "[QWFV] Content script confirmed; "
                    f"extension_id={extension_id}"
                )

                return extension_id

        await asyncio.sleep(0.25)

    raise RuntimeError(
        "QWFV content script was not detected: "
        "chrome-extension://.../css/qAutocomplete.css was not injected"
    )


async def wait_for_address_form(page, timeout_ms: int = 30000):
    selectors = (
        'input[name*="postcode"]',
        'input[id*="postcode"]',
        'input[name*="zip"]',
        'input[id*="zip"]',
        'input[autocomplete="postal-code"]',
    )
    deadline = asyncio.get_running_loop().time() + timeout_ms / 1000

    while asyncio.get_running_loop().time() < deadline:
        for selector in selectors:
            try:
                locator = page.locator(selector)
                count = await locator.count()
            except Exception:
                continue

            for index in range(min(count, 20)):
                candidate = locator.nth(index)
                try:
                    if await candidate.is_visible():
                        return candidate
                except Exception:
                    continue

        await asyncio.sleep(0.25)

    raise TimeoutError("Checkout address form did not become visible")


async def process_one(company: tuple, index: int, args, context, cdp_browser, browser_use) -> dict:
    company_id, company_name, web, country, postcode, city, street, house_no = company
    result = {
        "company_name": company_name,
        "status": "error",
        "video_path": None,
        "video_url": None,
        "processed_video_url": None,
        "address_source": None,
        "country": "Deutschland",

        "extension_loaded": False,
        "extension_id": None,

        "city_autofilled": False,
        "street_suggested": False,

        "error": None,
    }
    recording_page = None
    recording_started = False
    try:
        company, address_source = fill_missing_address(company)
        _, _, web, country, postcode, city, street, house_no = company
        result["address_source"] = address_source
        if not web or not str(web).strip():
            raise ValueError("Company website is missing")
        url = agent.normalize_url(str(web))
        agent_args = SimpleNamespace(timeout=args.timeout, model=args.model, max_steps=args.max_steps)
        checkout_result = await agent.process_url(
            browser_use=browser_use,
            cdp_browser=cdp_browser,
            browser_context=context,
            url=url,
            index=index,
            args=agent_args,
            results=[],
            output_path=args.output.with_name("magento_agent_results.json"),
            screenshot_dir=args.video_dir / "screenshots",
        )
        result["platform"] = checkout_result.get("platform", "unknown")
        result["cart_status"] = checkout_result.get("cart_status", "not_attempted")

        # Task 5 uses the Magento-specific QWFV checkout integration.
        # Other platforms are not applicable, not processing errors.
        if checkout_result.get("status") == "non_magento":
            result["status"] = "non_magento"
            return result

        if not checkout_result.get("checkout_reached") or not checkout_result.get("cart_verified"):
            raise RuntimeError(
                checkout_result.get("error")
                or "Magento checkout/cart verification failed"
            )
        recording_page = await agent.find_checkout_page(cdp_browser, url)
        if recording_page is None:
            raise RuntimeError("Checkout page not found")
        postcode_field = await wait_for_address_form(recording_page)
        await postcode_field.scroll_into_view_if_needed()

        result["extension_id"] = await wait_for_qwfv_extension(recording_page)
        result["extension_loaded"] = True

        video_path = args.video_dir / f"{company_id}_{safe_name(company_name)}.webm"
        result["video_path"] = str(video_path)

        # Playwright's async Screencast API methods must be awaited. Start
        # only after the checkout address form is visible and in view.
        await recording_page.screencast.show_actions(
            cursor="pointer",
            duration=1200,
        )
        await recording_page.screencast.start(
            path=str(video_path),
            size={"width": args.width, "height": args.height},
        )
        recording_started = True
        outcome = await enter_checkout_address(
            recording_page,
            postcode=str(postcode),
            city=str(city),
            street=str(street),
            house_no=str(house_no),
        )
        result.update(outcome)
        result["video_path"] = str(video_path)
        result["status"] = "recorded"
    except Exception as error:
        result["error"] = str(error)
        if "ADDRESS_INCOMPLETE" in str(error):
            result["status"] = "address_incomplete"
    finally:
        if recording_started and recording_page is not None:
            try:
                await recording_page.screencast.stop()
            except Exception as stop_error:
                result["error"] = (result["error"] + "; " if result["error"] else "") + f"screencast stop failed: {stop_error}"
                result["status"] = "error"
    if result["status"] == "recorded":
        try:
            video_file = Path(result["video_path"])
            if not video_file.is_file() or video_file.stat().st_size == 0:
                result["status"] = "recording_failed"
                result["error"] = "Screencast did not produce a non-empty video file"
                return result

            uploaded = UploadVideoDetails(args.server, result["video_path"], company_name)
            if uploaded and uploaded.get("video_url"):
                # video_url is the original uploaded recording used by Task 5's
                # skip condition. The processed copy is tracked separately.
                result["video_url"] = uploaded["video_url"]
                result["processed_video_url"] = uploaded.get("processed_video_url")
                if uploaded.get("processing_error"):
                    result["processing_error"] = uploaded["processing_error"]
                update_company_status(company_id, 0)
                result["status"] = "success"
            else:
                result["status"] = "upload_failed"
                result["error"] = (uploaded or {}).get("error") or "Video upload failed"
        except Exception as upload_error:
            result["status"] = "upload_failed" if not result["video_url"] else "db_update_failed"
            result["error"] = str(upload_error)
    return result


async def main_async(args) -> None:
    companies = get_pending_companies(args.company, args.limit)
    results: list[dict] = []
    if not companies:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text("[]\n", encoding="utf-8")
        print("No companies without an available video.")
        return
    playwright = context = cdp_browser = browser_use = None
    try:
        agent_args = SimpleNamespace(
            profile_dir=args.profile_dir, extension_dir=args.extension_dir,
            headless=False, channel=None, executable_path=None, proxy=None,
            user_agent=None, viewport={"width": args.width, "height": args.height},
            cdp_port=args.cdp_port, cdp_startup_timeout=args.cdp_startup_timeout,
            stealth_js=None, cookies=None,
        )
        playwright, context, cdp_browser = await agent.start_browser(agent_args)
        agent.CDP_BROWSER = cdp_browser
        browser_use = await agent.connect_browser_use()
        for index, company in enumerate(companies, 1):
            result = await process_one(
                company, index, args, context, cdp_browser, browser_use
            )
            results.append(result)
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"{company[1]}: {result['status']}")

            if result.get("error"):
                print(f"ERROR DETAILS: {result['error']}")
            if args.stop_on_first and result["status"] != "success":
                break
    finally:
        agent.CDP_BROWSER = None
        if browser_use is not None:
            await browser_use.stop()
        if cdp_browser is not None:
            await cdp_browser.close()
        if context is not None:
            await context.close()
        if playwright is not None:
            await playwright.stop()


def verify_playwright_version() -> None:
    try:
        installed = importlib.metadata.version("playwright")
    except importlib.metadata.PackageNotFoundError as error:
        raise RuntimeError(
            "Playwright is not installed. Run: pip install -r requirements.txt"
        ) from error

    try:
        version_parts = tuple(int(part) for part in installed.split(".")[:2])
    except ValueError as error:
        raise RuntimeError(f"Could not parse Playwright version: {installed}") from error

    if version_parts < (1, 59):
        raise RuntimeError(
            f"Playwright {installed} is too old for the Screencast API. "
            "Install the pinned version with: pip install -r requirements.txt"
        )


def main() -> None:
    args = parse_args()
    verify_playwright_version()
    asyncio.run(main_async(args))


if __name__ == "__main__":
    main()
