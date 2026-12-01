
# Zoom Video Processing

A Camtasia-style zoom effect for recorded videos using FFmpeg.

## Features

- Press `F5` to zoom in/out during recording.
- Supports programmatic zoom via `window.__zoomAt(x, y)`.
- Saves zoom events to a `.zoom.json` sidecar file.
- Applies smooth zoom-in, hold, and zoom-out effects.
- Supports multiple zoom events and open-ended zoom.
- Automatically processes uploaded videos in Docker.
- Stores original and processed video URLs in PostgreSQL.

## Requirements

- Python 3
- Docker and Docker Compose
- FFmpeg

## Run

Start the application:

```bash
docker compose up -d --build
```

Record and upload videos:

```bash
python capture_video.py --server http://localhost:8000
```

Process a video manually:

```bash
python apply_zoom.py --video "video/example.webm"
```

Preview the FFmpeg command without processing:

```bash
python apply_zoom.py --video "video/example.webm" --dry-run
```

Run tests:

```bash
python -m pytest -q
```

Stop the application:

```bash
docker compose down
```

## Company Data Enrichment

### Upload Companies

Open the upload page in your browser:

```text
http://localhost:8000/upload_companies
```

Select a CSV file and upload it.

Companies are imported into PostgreSQL. Re-importing the same CSV does not duplicate records or overwrite enrichment results.

### Enrich Companies

Run the enrichment script:

```bash
docker compose exec web python enrich_companies.py
```

The script automatically selects companies that have not been successfully processed and:

- Opens each company's website.
- Finds the Impressum/Imprint page.
- Extracts visible page text.
- Optimizes the text to reduce token usage.
- Sends the text to DeepSeek for legal data extraction.
- Saves the extracted information and processing status in PostgreSQL.

Each company is processed individually. Errors do not stop the remaining batch.

### Enrich a Specific Company

```bash
docker compose exec web python enrich_companies.py --company "Example GmbH"
```

### Limit the Number of Companies

```bash
docker compose exec web python enrich_companies.py --limit 10
```

### Process Companies by Status

```bash
docker compose exec web python enrich_companies.py --status 3
```

### View Company Data

Open the list of companies:

```text
http://localhost:8000/companies
```

View a specific company:

```text
http://localhost:8000/companies/Example%20GmbH
```

Filter companies by status:

```text
http://localhost:8000/companies?status=0
```

## AI Browser Agent

AI-агент для автоматизированной проверки интернет-магазинов Magento. Скрипт получает список сайтов, запускает Chromium через Playwright и подключает Browser-Use к этому же браузеру через Chrome DevTools Protocol (CDP). DeepSeek используется как языковая модель агента.

### Features

- Reads URLs from a text file: one URL per line.
- Ignores empty lines and lines starting with `#`.
- Adds `https://` to URLs without a scheme.
- Launches a persistent Chromium context and exposes it through CDP.
- Connects Browser-Use to the same browser session.
- Detects the page type and shop platform.
- Detects Cloudflare challenges and records blocked websites without attempting to bypass protection.
- Identifies non-Magento platforms, including Shopify, WooCommerce, Shopware and JTL.
- Dismisses obstructing cookie banners and other overlays where possible.
- Attempts to add exactly one product to the cart on accessible Magento stores.
- Verifies the Magento cart using the `mage-cache-storage` entry in `localStorage`.
- Independently checks the cart after the agent finishes; the agent's own success message is not treated as proof.
- Proceeds to checkout only after the cart addition has been independently verified.
- Saves a screenshot of the checkout page.
- Writes a JSON result for each processed URL.

The agent stops at the delivery/shipping form. It does not enter personal or payment information, submit an order, solve CAPTCHAs or bypass Cloudflare protection. For non-Magento stores, the Magento-specific cart check is not applicable.

### Requirements

- Python 3.11+
- `browser-use==1.0.6`
- Playwright
- `python-dotenv`
- DeepSeek API key
- Playwright Chromium, or an installed Google Chrome / Microsoft Edge browser

Install the Python dependencies from the project directory:

```bash
python -m pip install -r requirements.txt
```

Install Playwright Chromium if you are not using an installed Chrome or Edge browser:

```bash
python -m playwright install chromium
```

### Configuration

Create a `.env` file in the project root (the parent directory of `ai-browser-agent`) and set the DeepSeek API key:

```env
DEEPSEEK_API_KEY=your_deepseek_api_key
DEEPSEEK_MODEL=deepseek-flash
```

`DEEPSEEK_API_KEY` is required. The default model is `deepseek-flash`; it can be changed with `DEEPSEEK_MODEL` or the `--model` argument.

The script loads the `.env` file before parsing environment-based defaults. By default, it looks for `.env` one directory above `magento_cart_agent.py`. A different file can be specified with `--env-file`.

Do not commit `.env` or publish your API key.

### URLs

The default input file is `urls.txt` in the same directory as `magento_cart_agent.py`.

Example:

```text
https://example-store.de
another-store.de
# This line is ignored
https://another-shop.com
```

Each non-empty line must contain one URL. Lines beginning with `#` are ignored. If a URL does not contain `://`, the script prepends `https://`.

### Run

Run the script from the `ai-browser-agent` directory:

```bash
python magento_cart_agent.py --urls urls.txt
```

Or specify paths from the project root:

```bash
python ai-browser-agent/magento_cart_agent.py --urls ai-browser-agent/urls.txt
```

By default, the browser opens in headed mode. To run it without a visible browser window:

```bash
python magento_cart_agent.py --urls urls.txt --headless
```

### Command-line Options

Show all available options:

```bash
python magento_cart_agent.py --help
```

Use a different input file:

```bash
python magento_cart_agent.py --urls other_urls.txt
```

Set the maximum number of Browser-Use steps per website:

```bash
python magento_cart_agent.py --max-steps 20
```

Set the agent timeout in seconds:

```bash
python magento_cart_agent.py --timeout 300
```

Stop after the first independently verified cart addition:

```bash
python magento_cart_agent.py --stop-on-success
```

Use the installed Google Chrome or Microsoft Edge:

```bash
python magento_cart_agent.py --channel chrome
python magento_cart_agent.py --channel msedge
```

Use a custom persistent browser profile:

```bash
python magento_cart_agent.py --profile-dir ./browser-profile
```

When `--profile-dir` is not provided, the script creates a temporary browser profile and removes it during cleanup. It does not use a permanent `browser-profile` directory by default.

Other supported options include:

| Option | Description |
|---|---|
| `--env-file` | Path to the environment file |
| `--cdp-port` | CDP port (default: `9222`) |
| `--cdp-startup-timeout` | Time to wait for the CDP endpoint |
| `--profile-dir` | Persistent browser profile directory |
| `--channel` | Installed browser: `chrome` or `msedge` |
| `--executable-path` | Path to a browser executable |
| `--headless` / `--no-headless` | Enable or disable headless mode |
| `--proxy` | Proxy server |
| `--user-agent` | Custom User-Agent |
| `--viewport` | Browser viewport, for example `1365x900` |
| `--cookies` | JSON file containing browser cookies |
| `--stealth-js` | JavaScript file added as an initialization script |
| `--model` | DeepSeek model name |
| `--timeout` | Agent timeout in seconds |
| `--max-steps` | Maximum agent steps per URL |
| `--stop-on-success` | Stop after the first independently verified cart addition |
| `--screenshot-dir` | Screenshot output directory |
| `--output` | JSON results file |

`--channel` and `--executable-path` cannot be used together.

### Environment Variables

The following environment variables can be used to configure the script:

| Variable | Description |
|---|---|
| `DEEPSEEK_API_KEY` | Required DeepSeek API key |
| `DEEPSEEK_MODEL` | DeepSeek model (default: `deepseek-flash`) |
| `MAGENTO_URLS` | Input URL file |
| `MAGENTO_CDP_PORT` | CDP port |
| `MAGENTO_CDP_STARTUP_TIMEOUT` | CDP startup timeout |
| `MAGENTO_PROFILE_DIR` | Persistent browser profile directory |
| `MAGENTO_CHANNEL` | Installed browser channel |
| `MAGENTO_EXECUTABLE_PATH` | Browser executable path |
| `MAGENTO_HEADLESS` | Headless mode (`1`, `true`, `yes` or `on`) |
| `MAGENTO_PROXY` | Proxy server |
| `MAGENTO_USER_AGENT` | Custom User-Agent |
| `MAGENTO_VIEWPORT` | Viewport size, for example `1365x900` |
| `MAGENTO_COOKIES` | Cookies JSON file |
| `MAGENTO_STEALTH_JS` | Initialization JavaScript file |
| `MAGENTO_TIMEOUT` | Agent timeout in seconds |
| `MAGENTO_MAX_STEPS` | Maximum agent steps per URL |
| `MAGENTO_SCREENSHOT_DIR` | Screenshot output directory |
| `MAGENTO_OUTPUT` | JSON results file |

### Magento Cart Verification

Magento stores client-side cart information in `localStorage` under the `mage-cache-storage` key.

The custom Browser-Use tool `verify_magento_cart` reads this key from a browser tab belonging to the current website. The host check prevents cart data from a previously processed website from being mistaken for the current site's cart.

The tool reports:

- `found` — whether `mage-cache-storage` was found;
- `in_cart` — whether the cart contains products;
- `summary_count` — Magento's cart summary count;
- `items_count` — number of cart line items;
- `items` — cart item data.

The script also reads the cart independently after the agent run. A successful agent response alone does not mean that the product was added successfully.

For non-Magento platforms, the absence of `mage-cache-storage` is expected. The script records the detected platform and does not treat the missing Magento storage key as a Magento cart failure.

### Cloudflare and Platform Detection

If Cloudflare protection is detected (for example, a challenge page, CAPTCHA, `Just a moment`, `Attention Required`, challenge elements, Cloudflare cookies or an HTTP 403 response from a Cloudflare server), the URL is recorded as blocked. The agent does not attempt to bypass the protection.

The script also detects common non-Magento platforms, including Shopify, WooCommerce, Shopware and JTL. Magento cart verification and checkout automation are performed only for Magento stores.

### Results

By default, the JSON results are saved to:

```text
results/results.json
```

The output directory is created automatically when necessary. Each URL receives an individual result containing fields such as:

- `url` — processed website URL;
- `platform` — detected shop platform;
- `cloudflare` and `cloudflare_markers` — Cloudflare detection result and markers;
- `status` — processing status;
- `agent_success` — Browser-Use execution result;
- `cart_add_attempted` — whether the agent attempted to add a product;
- `cart_verified` — whether the cart was independently verified;
- `cart_item_count`, `cart_line_count`, `cart_summary_count` — cart counts;
- `checkout_reached` — whether checkout was reached;
- `error` — error description, if any;
- `final_result` — final response returned by the agent;
- `cart` — independently read cart data;
- `screenshot` — saved checkout screenshot path, if available.

### Checkout Screenshots

Screenshots are saved to:

```text
checkout_screenshots/
```

The default filename contains the URL sequence number and website domain, for example:

```text
checkout_screenshots/01_example-store.de.png
```

A screenshot is taken by the Python script after a verified cart addition and successful navigation to checkout.

### Safety

- Keep the DeepSeek API key in `.env` or an environment variable.
- Do not commit `.env`, cookie files or browser profile data.
- The script does not enter personal information or payment details.
- The script does not submit orders.
- Cloudflare and CAPTCHA protections are reported as blockers and are not bypassed.
