import base64
import io
import zipfile

import pytest
from fastapi import HTTPException
from PIL import Image

from catalogue_bulk_data import unpack
from review_photos import normalize
from sona_ai.images import compact_concept_image


def test_tiff_decoder_not_called_by_any_image_entry(monkeypatch):
    raw = io.BytesIO()
    Image.new("RGB", (8, 8), "white").save(raw, format="TIFF")
    data = raw.getvalue()
    Image.init()
    _, accept = Image.OPEN["TIFF"]

    def forbidden(*args, **kwargs):
        raise AssertionError("TIFF decoder must not run")

    monkeypatch.setitem(Image.OPEN, "TIFF", (forbidden, accept))
    with pytest.raises(ValueError):
        compact_concept_image(base64.b64encode(data).decode())
    with pytest.raises(HTTPException) as exc:
        normalize(data, "image/jpeg")
    assert exc.value.status_code == 422
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("TEST_1.jpg", data)
    with pytest.raises(ValueError):
        unpack(base64.b64encode(archive.getvalue()).decode())
