# Internship Task 5 — QWFV Magento Checkout Address Recording

This project records the postal-address entry on Magento checkout pages using the QWFV Chrome extension. It reuses the PostgreSQL company data, Impressum extraction, Magento cart-to-checkout automation, and video-upload service from the previous tasks.

The Task 5 runner is `capture_address_video.py`. The deterministic address-entry scenario is implemented in `address_entry.py`.

## What the tool does

For each company that does not yet have a non-empty `videos.video_url`, the runner:

1. Reads the company and its address from PostgreSQL.
2. If postcode, city, street, or house number is missing, runs the Task 3 Impressum extraction and fills only the missing address columns.
3. Marks an address that remains incomplete with `status = 3` and skips the company.
4. Starts the Playwright-bundled Chromium with a persistent profile and the unpacked QWFV extension.
5. Reuses the Task 4 Magento agent to add a product and reach checkout.
6. Waits until the checkout postal-address field is visible and scrolls it into view.
7. Starts a page-level Screencast, with pointer and interaction annotations enabled.
8. Selects Deutschland, enters the postcode, checks city autofill, selects a city suggestion when needed, selects a street suggestion, and enters the house number.
9. Stops the recording, uploads the original video through `POST /upload`, and updates the company status.
10. Writes per-company outcomes to `results.json` (or the path passed with `--output`).

The order is never submitted. The script does not fill unrelated name, email, or phone fields unless the checkout implementation itself requires them to expose the address form.

## Requirements

- Python 3.11 or newer for the current pinned `browser-use==1.0.6` dependency. The Task 5 brief states Python 3.9+, but the reused Task 4 agent dependency has a newer Python minimum.
- Docker Desktop with Docker Compose.
- Playwright's bundled Chromium (not system Chrome or Edge).
- The QWFV unpacked Chrome extension.
- A valid DeepSeek API key for the reused Task 4 Browser-Use agent; it is also used by the Impressum fallback when address fields are missing.

The Task 5 recording uses Playwright `1.63.0`. The extension is loaded by `launch_persistent_context()` and stays in the persistent profile between runs. Apache `mod_wsgi` is intentionally kept in `requirements-server.txt` and is installed only by the Linux Docker build; it is not required on the Windows machine running Chromium.

## 1. Prepare the Python environment (Windows PowerShell)

Run these commands from the project root:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
python -m playwright install chromium
```

If PowerShell blocks activation, allow script activation for the current terminal session:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

## 2. Prepare the QWFV extension

The project archive already contains the unpacked extension at:

```text
extensions/qwfv-integration-chrome-extension-1.0.0/
```

The directory must contain `manifest.json`. If the extension directory is missing, download the ZIP from:

<https://download.qaddress.com/test/qwfv-integration-chrome-extension-1.0.0.zip>

Then extract it so that `manifest.json` is directly inside the directory selected by `QWFV_EXTENSION_DIR` (not one directory deeper).

## 3. Configure environment variables

Create a local `.env` file:

```powershell
Copy-Item .env.example .env
notepad .env
```

Set the PostgreSQL credentials and `DEEPSEEK_API_KEY`. The key is used by the reused Task 4 Browser-Use agent and by Impressum extraction when needed. Do not commit `.env` or put secrets into source files.

Important settings:

| Variable | Purpose | Default in `.env.example` |
|---|---|---|
| `DB_HOST` | PostgreSQL host used by the local Task 5 runner | `127.0.0.1` |
| `DB_PORT` | PostgreSQL host port used by the local Task 5 runner | `5432` |
| `DB_HOST_PORT` | Host port published by Docker for PostgreSQL | `5432` |
| `DB_NAME` | Database name | `db` |
| `DB_USER` / `DB_PASSWORD` | Database credentials | Configure locally |
| `DEEPSEEK_API_KEY` | Key for the Browser-Use DeepSeek model and Impressum fallback | Configure locally |
| `DEEPSEEK_MODEL` | DeepSeek model | `deepseek-chat` |
| `SERVER_URL` | Base URL of the upload service | `http://127.0.0.1:8000` |
| `QWFV_EXTENSION_DIR` | Directory containing `manifest.json` | Project extension directory |
| `QWFV_PROFILE_DIR` | Persistent Chromium profile | `.chrome-profile` |
| `VIDEO_DIR` | Local recording directory | `videos` |
| `QWFV_VIDEO_WIDTH` / `QWFV_VIDEO_HEIGHT` | Maximum Screencast dimensions | `1280` / `720` |

If host port `5432` is already in use, choose another free port (for example `5433`) for both `DB_PORT` and `DB_HOST_PORT` in `.env`. The web-service container continues to use PostgreSQL's internal port `5432`.

## 4. Start PostgreSQL and the upload service

```powershell
docker compose up -d --build
docker compose ps
Invoke-RestMethod http://127.0.0.1:8000/health
```

The health endpoint must return a JSON status of `ok` and confirm the database connection. The Compose file publishes the database only on localhost and publishes the Flask upload service at port `8000`.

To inspect service logs:

```powershell
docker compose logs -f db web
```

## 5. Run Task 5

Process one selected company:

```powershell
python .\capture_address_video.py --company "ACME GmbH" --limit 1 --stop-on-first
```

Process the next pending company rows in database order:

```powershell
python .\capture_address_video.py --limit 5 --stop-on-first
```

Process all companies without an available video:

```powershell
python .\capture_address_video.py
```

The browser is headed and visible. Do not close the Chromium window while the script is running. Do not open the same `.chrome-profile` directory in another Chrome/Chromium process at the same time.

### Useful command-line options

| Option | Description |
|---|---|
| `--company` | Process only the company with this exact name |
| `--limit` | Maximum number of pending companies to process |
| `--extension-dir` | Override the unpacked QWFV extension directory |
| `--profile-dir` | Override the persistent Chromium profile directory |
| `--server` | Override the upload-service base URL |
| `--video-dir` | Override the local video output directory |
| `--width` / `--height` | Screencast maximum dimensions |
| `--stop-on-first` | Stop the batch after the first unsuccessful company |
| `--env-file` | Load settings from a different dotenv file |
| `--output` | Change the per-company JSON results path |
| `--timeout` / `--max-steps` | Configure the reused Task 4 browser agent |

## 6. Outputs and database behaviour

- Original recordings are written as `.webm` files under `VIDEO_DIR`.
- The upload service stores the original video URL in `videos.video_url` and, when processing succeeds, stores a separate `videos.processed_video_url`.
- The Task 5 `results.json` records `company_name`, `status`, `video_path`, `video_url`, `processed_video_url`, `address_source`, `country`, `city_autofilled`, `street_suggested`, and error information when available.
- A company is skipped on subsequent runs when a `videos` row contains a non-empty `video_url`.
- Existing non-empty address columns are not overwritten by Impressum extraction.
- An address that remains incomplete is marked with `companies.status = 3` and is not recorded.
- A successfully uploaded recording sets `companies.status = 0`.

The original video URL and the processed video URL are kept separate. The original URL is the value used to decide whether a company already has an available video, as required by Task 5.

## 7. Tests

Run the project tests after installing `requirements.txt`:

```powershell
python -m pytest -q
```

The Task 5 unit tests cover address validation, city-autofill checks, suggestion selection, and upload-response handling. Browser behaviour, extension autocomplete, the target shop's checkout DOM, and the complete server/database path still require a real end-to-end run.

## 8. Clean reruns

The persistent profile is stored in `.chrome-profile`. It retains browser cookies and extension state between runs. To start from a clean browser profile, first close the Task 5 browser and then remove the profile directory:

```powershell
Remove-Item -Recurse -Force .\.chrome-profile
```

This does not delete database records or video files. Do not remove the profile while Chromium is running.

## Notes

- Use Playwright's bundled Chromium. Do not pass `--channel chrome` or `--channel msedge`.
- Use the persistent browser context; `browser.new_context()` does not load the unpacked extension.
- The Screencast starts only after the checkout address form is visible. It is not combined with context-level `record_video_dir` recording.
- `results.json` is generated by a real run. No fabricated company run or video URL is included in the repository.
