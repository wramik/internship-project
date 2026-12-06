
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

An AI-powered browser automation agent for testing Magento online stores.

The agent uses Playwright to launch Chromium and Browser-Use to interact with websites through the Chrome DevTools Protocol (CDP). DeepSeek is used as the language model.

### Features

- Reads store URLs from a text file.
- Automatically normalizes URLs and skips empty lines and comments.
- Launches Chromium with a persistent browser profile.
- Connects Browser-Use to the same browser session through CDP.
- Uses AI to identify the website platform and interact with the store.
- Attempts to add a product to the shopping cart.
- Independently verifies the Magento cart using `mage-cache-storage` in local storage.
- Detects Cloudflare challenges and inaccessible pages.
- Identifies non-Magento platforms.
- Navigates to checkout after successful cart verification.
- Saves a screenshot of the checkout page using Python.
- Stores individual website results in JSON format.

The agent does not bypass Cloudflare challenges, enter personal or payment information, or submit orders.

### Configuration

Set the following variables in the root `.env` file:

```env
DEEPSEEK_API_KEY=your_deepseek_api_key
DEEPSEEK_MODEL=deepseek-chat
```

The agent loads the `.env` file from the project root.

### URLs

Store URLs are configured in:

```text
ai-browser-agent/urls.txt
```

Add one website URL per line:

```text
https://example-store.com
https://another-store.com
```

Empty lines and lines beginning with `#` are ignored.

### Run

Install all requirements:
```python -m pip install -r requirements-client.txt
python -m playwright install chromium
```

Run the agent from the project root:

```bash
python ai-browser-agent/magento_cart_agent.py
```

### Command-line Options

Specify a custom URL file:

```bash
python ai-browser-agent/magento_cart_agent.py --urls ai-browser-agent/urls.txt
```

Set the maximum number of AI agent steps per website:

```bash
python ai-browser-agent/magento_cart_agent.py --max-steps 20
```

Stop after the first independently verified cart addition:

```bash
python ai-browser-agent/magento_cart_agent.py --stop-on-success
```

Display available options:

```bash
python ai-browser-agent/magento_cart_agent.py --help
```

### Results

The agent saves its results to:

```text
ai-browser-agent/results/results.json
```

The JSON report includes:

- Website URL and detected platform.
- Cloudflare detection and page availability.
- Cart addition attempt and independent verification status.
- Number of items in the cart.
- Checkout status.
- Errors and execution status.
- Screenshot path, if checkout was reached after successful cart verification.

Checkout screenshots are saved to:

```text
ai-browser-agent/checkout_screenshots/
```

The browser's persistent profile is stored in:

```text
ai-browser-agent/browser-profile/
```
