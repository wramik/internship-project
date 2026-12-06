import video_client


class FakeResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self.payload = payload
        self.reason = "test response"

    def json(self):
        return self.payload

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(f"HTTP {self.status_code}")


def test_upload_video_details_returns_both_video_urls(tmp_path, monkeypatch):
    video_path = tmp_path / "sample.webm"
    video_path.write_bytes(b"video")
    response = FakeResponse(
        201,
        {
            "video_url": "http://server/media/sample.webm",
            "processed_video_url": "http://server/media/sample_processed.mp4",
        },
    )
    monkeypatch.setattr(video_client.requests, "post", lambda *args, **kwargs: response)

    result = video_client.UploadVideoDetails(
        "http://server", str(video_path), "Example GmbH"
    )

    assert result == {
        "video_url": "http://server/media/sample.webm",
        "processed_video_url": "http://server/media/sample_processed.mp4",
        "processing_error": None,
    }


def test_upload_video_details_keeps_original_url_when_processing_fails(
    tmp_path, monkeypatch
):
    video_path = tmp_path / "sample.webm"
    video_path.write_bytes(b"video")
    response = FakeResponse(
        500,
        {
            "error": "Video uploaded, but processing failed",
            "details": "ffmpeg failed",
            "video_url": "http://server/media/sample.webm",
        },
    )
    monkeypatch.setattr(video_client.requests, "post", lambda *args, **kwargs: response)

    result = video_client.UploadVideoDetails(
        "http://server", str(video_path), "Example GmbH"
    )

    assert result["video_url"] == "http://server/media/sample.webm"
    assert result["processed_video_url"] is None
    assert result["processing_error"] == "ffmpeg failed"


def test_legacy_upload_video_still_returns_processed_url(tmp_path, monkeypatch):
    video_path = tmp_path / "sample.webm"
    video_path.write_bytes(b"video")
    monkeypatch.setattr(
        video_client,
        "UploadVideoDetails",
        lambda *args, **kwargs: {
            "video_url": "http://server/media/sample.webm",
            "processed_video_url": "http://server/media/sample_processed.mp4",
            "processing_error": None,
        },
    )

    assert video_client.UploadVideo(
        "http://server", str(video_path), "Example GmbH"
    ) == "http://server/media/sample_processed.mp4"
