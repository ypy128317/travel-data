import csv
import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "app" / "static"


def test_every_database_scenic_spot_has_an_exact_cached_image():
    with (ROOT / "seeds" / "2_product" / "scenic_spots.csv").open(
        encoding="utf-8-sig", newline=""
    ) as file:
        spot_names = {row["scenic_name"] for row in csv.DictReader(file)}
    manifest = json.loads(
        (STATIC / "images" / "scenic" / "manifest.json").read_text(encoding="utf-8")
    )
    mapped_names = {item["scenicName"] for item in manifest}

    assert spot_names <= mapped_names
    for item in manifest:
        image_path = STATIC / item["file"].lstrip("/")
        assert image_path.is_file()
        assert image_path.stat().st_size > 10_000


def test_image_mapping_and_assets_are_served():
    client = TestClient(app)

    script = client.get("/scenic-images.js")
    image = client.get("/images/scenic/scenicreal0001.jpg")
    category = client.get("/images/spots/beach.jpg")

    assert script.status_code == 200
    assert "SCENIC_PHOTO_BY_NAME" in script.text
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/jpeg"
    assert category.status_code == 200
