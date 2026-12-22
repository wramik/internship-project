# Internship Project

A Docker-based application for company data enrichment, Magento browser automation, checkout address recording, and video processing.

## What the project does

- Imports company records from CSV into PostgreSQL.
- Extracts company and address information from Impressum pages using DeepSeek.
- Automates Magento stores with a browser agent and checks whether a product was added to the cart.
- Uses the QWFV browser extension to demonstrate address autocomplete on Magento checkout.
- Records the checkout address interaction and uploads the video to the Flask service.
- Processes uploaded videos with FFmpeg and stores video information in PostgreSQL.

## Requirements

- Docker Desktop with Docker Compose.
- A `.env` file in the project root.
- A DeepSeek API key if company enrichment needs to use the AI extraction step.
- A browser for opening the application and the noVNC screen.

The Docker image installs Python, Chromium, Playwright, FFmpeg, Apache, Xvfb, Fluxbox, x11vnc, and noVNC.

## Configuration

Create `.env` in the project root. At minimum, set the database values:

```env
DB_NAME=videos
DB_USER=video_user
DB_PASSWORD=change_this_password

# Optional: host port used to access PostgreSQL from Windows
DB_HOST_PORT=5432

# Required for Impressum extraction with DeepSeek
DEEPSEEK_API_KEY=your_deepseek_api_key
DEEPSEEK_MODEL=deepseek-chat
```

Use the same database values that your project expects. Do not commit `.env` or publish API keys and passwords.

Inside Docker Compose, the web container connects to PostgreSQL using host `db` and port `5432`. The database is exposed on `127.0.0.1:${DB_HOST_PORT}` on the host.

## Start the application

Run these commands from the project root:

```powershell
docker compose up -d --build
docker compose ps
```

The application is available at:

- Flask application: http://localhost:8000
- noVNC browser screen: http://localhost:6080

The PostgreSQL port is available on the host at `127.0.0.1`, using `DB_HOST_PORT` (default `5432`).

To view logs:

```powershell
docker compose logs -f web
```

To stop the containers:

```powershell
docker compose down
```

This keeps the named database and upload volumes. To remove the persistent data volumes as well, use `docker compose down -v`. **This permanently deletes the PostgreSQL data and uploaded files stored in those volumes.**

## Virtual display and noVNC

The `web` container starts a virtual desktop automatically:

- Xvfb creates display `:99` with a resolution of `1920x1080`.
- Fluxbox provides a lightweight window manager.
- Chromium runs in headed mode on that virtual display.
- x11vnc shares the display.
- noVNC makes the screen available in a browser at http://localhost:6080.

Open the noVNC address to watch the browser while Task 5 is running. The VNC server is configured without a password, but Compose binds port `6080` to `127.0.0.1`, so it is intended for local access only. Do not expose this port publicly.

The container sets `DISPLAY=:99` in its environment. When running browser automation inside the container, use the existing display. Do not use `xvfb-run`: it may start a separate virtual display instead of the one shown through noVNC.

## Company data

### Import companies

Open the upload page:

http://localhost:8000/upload_companies

Select a CSV file and upload it. Company records are stored in PostgreSQL.

### Enrich company information

Run the enrichment script inside the web container:

```powershell
docker compose exec web python enrich_companies.py
```

Process one company:

```powershell
docker compose exec web python enrich_companies.py --company "Example GmbH"
```

Limit the number of companies:

```powershell
docker compose exec web python enrich_companies.py --limit 10
```

Process companies with a particular status:

```powershell
docker compose exec web python enrich_companies.py --status 3
```

The script visits company websites, looks for an Impressum/Imprint page, extracts its visible text, and uses DeepSeek to extract available company information. Results and processing status are saved in PostgreSQL. If a website cannot be accessed or the required information is absent, extraction may remain incomplete.

### View companies

- Company list: http://localhost:8000/companies
- Filter by status: http://localhost:8000/companies?status=0

## Magento browser agent (Task 4)

The browser agent reads store URLs from `ai-browser-agent/urls.txt`, attempts to add a product to each Magento store's cart, independently checks the cart, and attempts to open checkout. It writes its results to:

```text
ai-browser-agent/results/results.json
```

Checkout screenshots are saved under:

```text
ai-browser-agent/checkout_screenshots/
```

The agent does not bypass Cloudflare challenges, enter personal or payment information, or submit orders.

The standalone client setup uses `requirements-client.txt` and Playwright's Chromium. Run it from the project root in a local Python environment if those client dependencies are not installed in the Docker image:

```powershell
python -m pip install -r requirements-client.txt
python -m playwright install chromium
python ai-browser-agent/magento_cart_agent.py --urls ai-browser-agent/urls.txt
```

Useful options:

```powershell
python ai-browser-agent/magento_cart_agent.py --help
python ai-browser-agent/magento_cart_agent.py --max-steps 20
python ai-browser-agent/magento_cart_agent.py --stop-on-success
```

## QWFV checkout address recording (Task 5)

Task 5 selects companies that do not yet have an uploaded video, opens a Magento checkout, records the QWFV address autocomplete interaction, and uploads the recording to the Flask service.

The workflow:

1. Selects a company that does not already have a non-empty uploaded `video_url`.
2. Checks the address fields stored in PostgreSQL.
3. If required address fields are missing, runs the Impressum extraction fallback. Existing non-empty address fields are preserved.
4. Opens the store, adds a product to the cart, and navigates to checkout.
5. Confirms that the checkout address form is visible and the QWFV extension is loaded.
6. Starts the screen recording after the address form is ready.
7. Selects Germany, enters the postcode, and checks whether the city is autofilled.
8. If necessary, types the city and street and selects matching QWFV suggestions.
9. Enters the house number, either in a separate field or after the street name.
10. Stops the recording, uploads the WebM file, and updates the database after a successful upload.

The script does not submit the order or intentionally fill unrelated checkout fields such as payment details.

### QWFV extension

The unpacked extension should be available at:

```text
extensions/qwfv-integration-chrome-extension-1.0.0/
```

The configured extension directory must contain `manifest.json` directly. If the extension is not included in the project, download and extract it from:

https://download.qaddress.com/test/qwfv-integration-chrome-extension-1.0.0.zip

The browser uses a persistent Chromium profile so that the extension can be loaded. The profile stores browser session data and should not be committed or shared. Do not run multiple Task 5 processes with the same profile at the same time.

### Run Task 5 in Docker

Start the containers first:

```powershell
docker compose up -d --build
```

Open http://localhost:6080 in a browser if you want to watch the virtual desktop.

Run all eligible companies:

```powershell
docker compose exec web python capture_address_video.py
```

Process one company:

```powershell
docker compose exec web python capture_address_video.py --company "Example GmbH"
```

Limit the batch:

```powershell
docker compose exec web python capture_address_video.py --limit 5
```

Stop after the first unsuccessful company:

```powershell
docker compose exec web python capture_address_video.py --stop-on-first
```

Show all available options:

```powershell
docker compose exec web python capture_address_video.py --help
```

Run the browser on the existing virtual display `:99`. Do not use `xvfb-run` for this workflow because the browser should appear in the noVNC session.

### Task 5 results

The script writes a JSON report (by default, `results.json` in the project directory) and stores uploaded video records in PostgreSQL. Local recording files are written to the configured video directory. The upload service stores files under `/app/uploads`, which is backed by the Docker `uploads` volume.

The report can contain the company name, processing result, local video path, original and processed video URLs, address source, extension state, city autofill result, street suggestion result, and error details.

Typical per-company result values include:

- `success` — recording uploaded and the database update completed.
- `recorded` — recording created locally but not uploaded.
- `address_incomplete` — required address data is unavailable.
- `recording_failed` — a usable recording was not created.
- `upload_failed` — upload did not complete.
- `db_update_failed` — upload completed but the database update failed.
- `error` — another error occurred.

These are script result values; they should not be confused with the numeric `companies.status` values stored in PostgreSQL.

## Video processing

Uploaded videos are processed by the Flask service using FFmpeg. The service can keep the original recording and create a zoom-processed version. The original and processed video URLs are stored separately.

To inspect the running services:

```powershell
docker compose ps
```

To inspect web-service logs:

```powershell
docker compose logs --tail=100 web
```

## Database commands

Open a PostgreSQL shell:

```powershell
docker compose exec db psql -U video_user -d videos
```

Replace `video_user` and `videos` with the values from your `.env`.

List companies:

```sql
SELECT id, company_name, postcode, city, street, house_no, status
FROM companies
ORDER BY id;
```

List uploaded videos:

```sql
SELECT * FROM videos ORDER BY id;
```

Count video records:

```sql
SELECT COUNT(*) FROM videos;
```

To delete all rows from `videos` while keeping the table:

```sql
DELETE FROM videos;
```

Be careful when deleting data. Do not use `docker compose down -v` unless you intend to delete the persistent database and upload volumes.

## Tests

Run the tests inside the web container:

```powershell
docker compose exec web python -m pytest -q
```

A real end-to-end Task 5 run additionally requires valid company address data, an available Magento store, the QWFV extension, and a working DeepSeek API key if the Impressum fallback is needed.

## Troubleshooting

**The containers do not start**

```powershell
docker compose logs
docker compose ps
```

Check that `.env` exists and contains `DB_NAME`, `DB_USER`, and `DB_PASSWORD`.

**The web service cannot connect to PostgreSQL**

Inside Docker Compose, the database host is `db` and the port is `5432`. Check the database health and logs:

```powershell
docker compose logs db
docker compose ps
```

**The noVNC page does not open**

Check that the web container is running and port `6080` is published:

```powershell
docker compose ps
docker compose logs web
```

Open http://localhost:6080. The noVNC service is provided by the `web` container.

**The QWFV extension is not detected**

- Check that `manifest.json` is directly inside the configured extension directory.
- Make sure the runner uses Playwright's bundled Chromium.
- Check the browser screen at http://localhost:6080.
- Do not run simultaneous processes with the same persistent profile.

**The checkout page or address fields are not found**

- Confirm that the store is accessible and that the cart can be verified.
- The checkout automation is designed for Magento address forms.
- Different Magento themes and checkout customizations may use different fields or suggestion markup.

**The city or street suggestion is not selected**

- Check that the postcode, city, street, and house number in PostgreSQL are correct.
- Confirm that the expected QWFV suggestion is visible.
- Street suggestions may use common abbreviations; the script normalizes supported street-name variations before comparing them.

**Impressum extraction does not work**

- Check that `DEEPSEEK_API_KEY` is configured.
- The website may block automated requests, be unavailable, or not publish all required address fields.
- Missing information should not be guessed.

**Video upload or processing fails**

```powershell
docker compose logs --tail=100 web
```

Check that the web container is running and that the `uploads` volume is available.


## Shareable video links and viewing progress (Task 6)

Task 6 adds a separate page for watching uploaded company videos. Each company with an uploaded video can receive an opaque link. The link does not expose the company name or database ID.

### Configuration

Add the following variables to `.env`:

```env
# Secret used to generate and validate video link tokens
VIDEO_LINK_SECRET=replace_with_a_long_random_secret

# Base address used when generating links
VIDEO_BASE_URL=http://localhost:8000
```

Use a long, random value for `VIDEO_LINK_SECRET`. Keep the real `.env` file private and do not commit it to Git. The same secret must remain configured when validating links that were generated earlier. Changing it makes previously generated HMAC tokens invalid.

The web service receives these values through Docker Compose. `.env.example` should contain only a placeholder for the secret, never the real value.

### Generate video links

Run the link generator inside the web container:

```powershell
docker compose exec web python make_video_links.py
```

The script generates links for companies that have an uploaded video and do not already have a link token. It stores each token in `companies.link_token` and prints the resulting watch URL.

To regenerate tokens for eligible companies:

```powershell
docker compose exec web python make_video_links.py --force
```

Use `--force` only when existing links should be replaced. If `VIDEO_LINK_SECRET` has not changed, the HMAC token for the same company ID is deterministic and will be the same.

### Open a video

A generated link has this format:

```text
http://localhost:8000/watch?id=<token>
```

Open the URL in a browser to watch the video. The page uses the uploaded video URL stored in the database and displays the final Demo Shop screen after playback ends.

The watch endpoint returns:

- `400` if the `id` parameter is missing.
- `404` if the supplied token is unknown or invalid.

### Viewing progress

The page tracks media time while the video is actually playing. Paused time, seeking, and waiting for the video to load are not counted as watched time.

Progress is sent to:

```text
POST /watch_progress
```

The endpoint accepts a JSON request containing the link token and watched seconds:

```json
{
  "token": "<token>",
  "seconds": 12.5
}
```

Views of 5 seconds or less are ignored. For a view longer than 5 seconds, `companies.video_opened` is updated only when the new watched time is greater than the value already stored. The database therefore keeps the maximum recorded viewing time rather than adding repeated visits together.

The `video_opened` column stores an integer number of seconds.

### Check generated links and viewing progress

List companies that have a generated token:

```powershell
docker compose exec db psql -U video_user -d videos -c "SELECT company_name, link_token IS NOT NULL AS has_token FROM companies ORDER BY id;"
```

Check the maximum recorded viewing time:

```powershell
docker compose exec db psql -U video_user -d videos -c "SELECT company_name, video_opened FROM companies ORDER BY id;"
```

Check one company:

```powershell
docker compose exec db psql -U video_user -d videos -c "SELECT company_name, video_opened FROM companies WHERE company_name = 'Example GmbH';"
```

The `link_token` and `video_opened` columns belong to the `companies` table. The video link generator uses the existing uploaded video records; it does not create or upload videos.
