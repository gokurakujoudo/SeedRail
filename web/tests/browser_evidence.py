"""Export only the summaries and optional cropped images from browser fixtures."""

import base64
import json
import os


def show_forms(tmp_path, capsys, *names):
    """Copy the selected fixture observations before the suite removes its workspace.

    :param tmp_path: Test-owned directory shared with the browser.
    :param capsys: Pytest stream capture.
    :param names: Fixed observation names supplied by this test.
    :returns: None.
    :raises OSError: An expected observation or requested image is missing.
    :raises ValueError: A summary contains invalid JSON.
    """
    with capsys.disabled():
        print()
        for name in names:
            report = json.loads((tmp_path / f"{name}.json").read_text(encoding="utf8"))
            print("Form history", name, json.dumps(report, sort_keys=True), flush=True)
            if os.environ.get("SEEDRAIL_GRID_SCREENSHOTS") == "1":
                image = (tmp_path / f"{name}.png").read_bytes()
                print("Form PNG", name, base64.b64encode(image).decode("ascii"), flush=True)
