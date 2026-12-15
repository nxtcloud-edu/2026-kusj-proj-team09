"""Validate the checked-in synthetic corpus without printing annotation values."""
import json
from collections import Counter
from pathlib import Path

from PIL import Image
from pypdf import PdfReader


def main():
    folder = Path(__file__).resolve().parent
    labels = json.loads((folder / "labels.json").read_text(encoding="utf-8"))
    files = {p.name for p in (folder / "files").iterdir() if p.is_file()}
    assert files - labels.keys() == {
        "12_corrupted.png", "12_fake_extension.jpg", "12_encrypted.pdf", "12_over_11pages.pdf"
    }
    assert labels.keys() - files <= {"11_large_over_8mb.jpg"}
    counts = Counter()
    for name, record in labels.items():
        if name not in files:
            continue
        path = folder / "files" / name
        if record["file_type"] == "IMAGE":
            with Image.open(path) as image:
                dimensions = [image.size]
        else:
            dimensions = []
            for page in PdfReader(path).pages:
                size = (float(page.cropbox.width), float(page.cropbox.height))
                dimensions.append(size[::-1] if page.rotation % 180 else size)
        assert len(dimensions) == record["page_count"], name
        for annotation in record["annotations"]:
            page = annotation.get("page", 1)
            assert 1 <= page <= len(dimensions), name
            if "bbox" in annotation:
                x1, y1, x2, y2 = annotation["bbox"]
                width, height = dimensions[page - 1]
                assert 0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height, name
                counts["bbox"] += 1
            else:
                assert annotation.get("note"), name
                counts["note_only"] += 1
    print(f"files={len(files)} label_records={len(labels)} bbox={counts['bbox']} note_only={counts['note_only']}")


if __name__ == "__main__":
    main()
