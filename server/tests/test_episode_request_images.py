import hashlib

from server.app.projects.request_images import preview_images


def test_preview_only_links_exact_visible_and_bound_images(tmp_path):
    directory = tmp_path / "project"
    folder = directory / "assets" / "images"
    hidden = folder / ".hidden"
    hidden.mkdir(parents=True)
    outside = tmp_path / "outside.png"
    linked = folder / "link.png"
    linked.symlink_to(outside)
    image = folder / "actual image.png"
    content = b"planned reference"
    for path in [outside, image, hidden / "staged.png"]:
        path.write_bytes(content)
    wrong = folder / "wrong.png"
    wrong.write_bytes(b"replacement")
    assets = [
        {
            "id": "actor",
            "label": "林岚",
            "reference_images": [
                str(p) for p in [linked, outside, hidden / "staged.png", wrong, image]
            ],
        }
    ]
    row = {"asset_id": "actor", "sha256": hashlib.sha256(content).hexdigest()}
    pending = {"asset_id": None, "sha256": None}
    requests = [{"images": [row.copy(), pending]}]
    preview_images("project", directory, assets, requests)
    assert requests[0]["images"] == [
        dict(
            row,
            label="林岚",
            media_url="/api/projects/project/media/assets/images/actual%20image.png",
        ),
        {"asset_id": None, "sha256": None},
    ]
    image.write_bytes(b"newer file")
    requests = [{"images": [row.copy()]}]
    preview_images("project", directory, assets, requests)
    assert requests == [{"images": [row]}]
