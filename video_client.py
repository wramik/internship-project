
import os
import requests
import urllib.parse
from pathlib import Path


def UploadVideoDetails(server_url, video_path, company_name):
    """Upload a recording and return both original and processed URLs.

    The web service stores the original video before processing it. If
    processing fails afterwards, its error response still contains the
    original video_url; that is enough for Task 5's video-available check.
    """
    if not os.path.isfile(video_path):
        message = f"Video file not found: {video_path}"
        print(message)
        return {"error": message}

    url = f"{server_url.rstrip('/')}/upload"
    zoom_json_path = Path(video_path).with_suffix(".zoom.json")
    zoom_file = None

    try:
        with open(video_path, "rb") as video_file:
            files = {
                "video": (
                    os.path.basename(video_path),
                    video_file,
                    "video/webm",
                )
            }

            if zoom_json_path.is_file():
                zoom_file = open(zoom_json_path, "rb")
                files["zoom_json"] = (
                    zoom_json_path.name,
                    zoom_file,
                    "application/json",
                )

            try:
                response = requests.post(
                    url,
                    files=files,
                    data={"company_name": company_name},
                    timeout=120,
                )
            finally:
                if zoom_file is not None:
                    zoom_file.close()

        try:
            payload = response.json()
        except ValueError:
            payload = {}

        video_url = payload.get("video_url")
        parsed_url = urllib.parse.urlsplit(video_url)
        video_port = parsed_url.port
        processed_video_url = payload.get("processed_video_url")

        if response.status_code >= 400 and not video_url:
            response.raise_for_status()

        if not video_url:
            message = payload.get("error") or "Server response does not contain video_url"
            print(message)
            return {"error": message}

        processing_error = None
        if response.status_code >= 400:
            processing_error = (
                payload.get("details")
                or payload.get("error")
                or f"Server returned HTTP {response.status_code}"
            )

        print(f"Video uploaded: {video_url}:{video_port}")
        if processed_video_url:
            print(f"Processed video: {processed_video_url}")
        elif processing_error:
            print(f"Video was uploaded, but server-side processing failed: {processing_error}")
        else:
            print("Video was uploaded; server did not return a processed URL.")

        if zoom_json_path.is_file():
            print(f"Zoom events uploaded: {zoom_json_path}")

        return {
            "video_url": video_url,
            "processed_video_url": processed_video_url,
            "processing_error": processing_error,
        }

    except requests.RequestException as error:
        message = f"Video upload failed: {error}"
        print(message)
        return {"error": message}
    except OSError as error:
        message = f"Could not read video or zoom sidecar: {error}"
        print(message)
        return {"error": message}


def UploadVideo(server_url, video_path, company_name):
    """Backward-compatible upload helper returning the processed URL."""
    result = UploadVideoDetails(server_url, video_path, company_name)
    if not result:
        return None
    return result.get("processed_video_url")


def GetVideoURL(server_url, company_name):
    url = f"{server_url.rstrip('/')}/get_video_url"

    try:
        response = requests.get(
            url,
            params={"company_name": company_name},
            timeout=30
        )

        response.raise_for_status()
        result = response.json()

        processed_video_url = result.get("processed_video_url")

        if not processed_video_url:
            print("Server did not return processed video URL")
            return None

        print(f"Processed video URL: {processed_video_url}")
        return processed_video_url

    except requests.RequestException as error:
        print(f"Failed to get video URL: {error}")
        return None
