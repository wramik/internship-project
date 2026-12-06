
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


## QWFV Checkout Address Recording (Task 5)

Task 5 extends the Magento browser automation workflow: for each company that does not yet have an uploaded video, the script opens the store checkout, records the QWFV address autocomplete/autofill interaction, uploads the recording, and updates the company status.

The existing sections above remain applicable:
- **Company Data Enrichment** describes importing company data and extracting legal/address information from Impressum.
- **AI Browser Agent** describes the Magento cart and checkout automation used by Task 5.
- **Zoom Video Processing** describes the server-side processing applied to uploaded recordings.

### Task 5 Features

- Selects companies that do not have a non-empty `video_url` in the `videos` table.
- Uses the address already stored in PostgreSQL; if postcode, city, street, or house number is missing, runs the Impressum extraction fallback.
- Does not overwrite address fields that are already populated.
- Launches Playwright's bundled Chromium with the unpacked QWFV extension in a persistent browser profile.
- Reuses the browser automation agent to add a product to the cart and reach the Magento checkout address form.
- Starts the screencast only after the address form is visible.
- Shows the pointer and highlights mouse actions in the recording.
- Selects `Deutschland`, enters the postcode, checks whether the city was autofilled, and otherwise types the city character by character and selects the QWFV suggestion.
- Types the street character by character and selects its suggestion with a real mouse click.
- Adds the house number to the street value (or uses a separate house-number field if available).
- Does not submit the order.
- Uploads the WebM recording to the existing Flask service and stores per-company results in JSON.

### Requirements and Dependencies

Use Python 3.9 or newer. The browser automation client uses the dependencies in `requirements-client.txt`, which includes the root `requirements.txt`. Playwright is pinned in the project requirements; install its matching Chromium browser.

The Task 5 runner must execute on a machine with a graphical session because Chromium is launched in headed mode. Do not use the system Chrome/Edge channel for extension loading: the runner uses Playwright's bundled Chromium.

Install the dependencies from the project root:

```bash
python -m venv .venv
```

Activate the environment:

**Linux / macOS**
```bash
source .venv/bin/activate
```

**Windows PowerShell**
```powershell
.venv\Scripts\Activate.ps1
```

Install Python packages and Chromium:

```bash
python -m pip install --upgrade pip
pip install -r requirements-client.txt
python -m playwright install chromium
```

### QWFV Chrome Extension

The project archive includes the unpacked extension at:

```text
extensions/qwfv-integration-chrome-extension-1.0.0/
```

The directory passed to the runner must contain `manifest.json` directly. The default extension path is already configured in `.env.example`.

If the extension files are not present, download the extension ZIP from:

```text
https://download.qaddress.com/test/qwfv-integration-chrome-extension-1.0.0.zip
```

Extract it so that the resulting extension directory contains `manifest.json`, then set `QWFV_EXTENSION_DIR` or pass `--extension-dir`.

The runner uses a persistent Chromium profile. This is required because extensions are not loaded in ordinary temporary Playwright browser contexts. The profile directory is:

```text
.chrome-profile/
```

It is created automatically and retains browser session data between runs. Do not run multiple instances against the same profile simultaneously. The profile contains cookies and session data; do not commit or share it.

### Task 5 Configuration

Set these variables in the root `.env` file. The same file is used by the enrichment and browser-agent components.

```env
# PostgreSQL
DB_HOST=127.0.0.1
DB_PORT=5432
DB_NAME=db
DB_USER=db_user
DB_PASSWORD=change_this_password

# DeepSeek: required if a company needs Impressum address extraction
DEEPSEEK_API_KEY=your_deepseek_api_key
DEEPSEEK_MODEL=deepseek-chat

# Upload service
SERVER_URL=http://127.0.0.1:8000

# QWFV extension and persistent browser profile
QWFV_EXTENSION_DIR=./extensions/qwfv-integration-chrome-extension-1.0.0
QWFV_PROFILE_DIR=./.chrome-profile

# Recording output
VIDEO_DIR=./videos
QWFV_VIDEO_WIDTH=1280
QWFV_VIDEO_HEIGHT=720
```

The values above are examples; use the actual database credentials and API key for your environment. Keep `.env` out of version control.

### Start the Database and Upload Service

Start the Docker services from the project root:

```bash
docker compose up -d --build
```

The Compose configuration starts PostgreSQL and the Flask upload service. The service is exposed on port `8000`; the database is exposed on the host port configured by `DB_HOST_PORT` in `.env`.

Check the containers:

```bash
docker compose ps
```

Check the upload service:

```bash
curl http://127.0.0.1:8000/health
```

For the host-side Task 5 runner, `DB_HOST` and `DB_PORT` must point to the host-accessible PostgreSQL address and port. Inside the Compose network, the web service connects to PostgreSQL using the Docker service name `db` and port `5432`.

### Run Task 5

Run the command from the project root, with the virtual environment activated:

```bash
python capture_address_video.py
```

Process one company:

```bash
python capture_address_video.py --company "Example GmbH"
```

Limit the batch:

```bash
python capture_address_video.py --limit 5
```

Stop the batch after the first company that does not finish successfully:

```bash
python capture_address_video.py --stop-on-first
```

Use custom paths and recording dimensions:

```bash
python capture_address_video.py \
  --extension-dir ./extensions/qwfv-integration-chrome-extension-1.0.0 \
  --profile-dir ./.chrome-profile \
  --server http://127.0.0.1:8000 \
  --video-dir ./videos \
  --width 1280 \
  --height 720 \
  --output ./results.json
```

On Windows PowerShell, enter the command on one line or use PowerShell's backtick for line continuation.

### Task 5 Command-line Options

| Option | Description |
|---|---|
| `--company` | Process only the company with this exact company name |
| `--limit` | Maximum number of pending companies to process |
| `--extension-dir` | Directory containing the unpacked extension and its `manifest.json` |
| `--profile-dir` | Persistent Chromium user-data directory |
| `--server` | Base URL of the Flask upload service |
| `--video-dir` | Directory where local WebM recordings are stored |
| `--width` | Recording width in pixels |
| `--height` | Recording height in pixels |
| `--stop-on-first` | Stop after the first company whose result is not `success` |
| `--env-file` | Path to the environment file |
| `--output` | JSON file for per-company results; default is `results.json` in the project root |
| `--timeout` | Browser-Use agent timeout in seconds |
| `--max-steps` | Maximum Browser-Use agent steps |
| `--model` | Model name passed to the Browser-Use agent |
| `--cdp-port` | Local Chrome DevTools Protocol port |
| `--cdp-startup-timeout` | Timeout for starting the CDP browser, in seconds |

Display all options:

```bash
python capture_address_video.py --help
```

### How the Address Recording Works

1. The script selects companies that do not have a non-empty `video_url` in `videos`. Existing uploaded videos are skipped.
2. It checks `postcode`, `city`, `street`, and `house_no` in the company record.
3. If one or more address fields are missing, it calls the existing Impressum extraction logic. Extracted values are written only into empty database fields. If the address remains incomplete, the company is marked with status `3` and skipped.
4. The browser agent opens the company website, adds a product to the cart, and navigates to the checkout address form.
5. The script verifies that the QWFV extension is active and that the address form is visible. Only then does it start the screencast.
6. It selects Germany (`Deutschland`) before entering the address.
7. It enters the postcode and waits briefly for the city field to be autofilled. If it is not, the city is typed one character at a time, with an approximately 600 ms pause after each character. A matching QWFV suggestion is selected by mouse click.
8. The street is entered character by character in the same way. The matching street suggestion is selected with a mouse click.
9. The house number is entered after the street name, separated by a space, unless the checkout exposes a separate house-number field.
10. The screencast is stopped and saved as a WebM file. The recording is uploaded to `POST /upload`, and the company status is updated after a successful upload.

The script does not place an order. It does not intentionally fill unrelated checkout fields such as name, email, phone, or payment details.

### Results and Video Files

By default, local recordings are written to:

```text
videos/
```

The per-company JSON report is written to:

```text
results.json
```

The report is updated as companies are processed. It includes the company name, processing status, local video path, original and processed video URLs when available, address source (`DB` or `Impressum`), extension state, city autofill outcome, street suggestion outcome, and error details.

The upload service stores the original video and may also create a processed video using the FFmpeg zoom-processing workflow described earlier in this README. The original `video_url` is used to determine whether a company already has an available recording; the processed URL is tracked separately.

Typical result statuses include:

- `success` — recording uploaded and company status updated.
- `recorded` — recording completed locally, before upload.
- `address_incomplete` — required postal-address data could not be completed.
- `recording_failed` — the screencast did not produce a usable video file.
- `upload_failed` — the video could not be uploaded.
- `db_update_failed` — upload succeeded, but the subsequent company update failed.
- `error` — another processing or browser error occurred.

### Troubleshooting

**The QWFV extension is not detected**
- Check that `manifest.json` exists directly inside the configured extension directory.
- Use Playwright's bundled Chromium, installed with `python -m playwright install chromium`.
- Do not use `--channel chrome` or Microsoft Edge for this extension-loading workflow.
- Confirm that the browser is running in headed mode.

**The browser profile cannot be opened**
- Close other Chromium instances using the same `.chrome-profile` directory.
- Do not run multiple Task 5 processes with the same profile at the same time.
- If necessary, stop the browser and create a fresh profile directory. A fresh profile loses saved cookies and session state.

**The checkout address form is not found**
- Check that the store is reachable and that the Browser-Use agent can add a product to the cart.
- The Task 5 checkout automation targets Magento address forms; non-Magento stores may not expose compatible fields.
- Inspect the store's checkout DOM if its field names or layout differ from the expected Magento selectors.

**The city is not autofilled or no suggestion appears**
- Confirm that the postcode and city stored in PostgreSQL are correct.
- QWFV suggestions can take time to appear. The scenario waits after each typed character before checking the suggestion list.
- Suggestion markup can vary by extension/store version. Check the QWFV suggestion elements in the browser's developer tools if matching fails.

**The address is incomplete**
- Check the company's Impressum data and the `postal_address` extraction result.
- Ensure `DEEPSEEK_API_KEY` is configured when Impressum fallback is required.
- Existing non-empty address columns are deliberately preserved.

**Database or upload service connection fails**
- Verify the `DB_*` values and ensure the database container is healthy.
- Verify that `SERVER_URL` points to the running Flask service.
- Check `docker compose ps` and the web-service logs with `docker compose logs web`.

### Sample command

```bash
docker compose exec web python .\capture_address_video.py --company "name-of-company" --limit 1 --stop-on-first --profile-dir .\.qwf-profile-clean-test
```

### Run the Tests

Run the project's tests from the root directory:

```bash
python -m pytest -q
```

The tests cover the existing video, enrichment, and browser automation components. A real end-to-end Task 5 run additionally requires a reachable PostgreSQL database, the upload service, a working DeepSeek key when fallback extraction is needed, and accessible Magento storefronts.
