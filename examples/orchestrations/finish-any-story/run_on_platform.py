"""Run Finish Any Story on the platform: start it, poll it, download the file it returns.

    python run_on_platform.py <orchestration id> lighthouse.txt

Needs PERCEIVO_API_KEY in the environment. Set PERCEIVO_API_URL to use another platform.
"""

import base64
import sys
import time
from pathlib import Path

from perceivo_client import Client

FINISHED = {"COMPLETED", "FAILED", "CANCELLED", "CANCELED", "TIMEOUT"}
POLL_SECONDS = 3


def main(orchestration_id: str, story_file: str) -> int:
    story = Path(story_file)

    with Client() as client:
        # 1. Start. A file goes up as base64; the call returns at once, before any work is done.
        execution = client.orchestrations.run(
            orchestration_id,
            {
                "artifact": {
                    "type": "file",
                    "content": base64.b64encode(story.read_bytes()).decode("ascii"),
                    "mime_type": "text/plain",
                    "file_name": story.name,
                }
            },
        )
        run_id = (execution.result or {}).get("run_id")
        if not run_id:
            print("The input was queued, so there is no run yet:", execution.result)
            return 1
        print("Started run", run_id)

        # 2. Poll until the run finishes.
        while True:
            status = client.runs.get(run_id)
            print("Status:", status.status)
            if (status.status or "").upper() in FINISHED:
                break
            time.sleep(POLL_SECONDS)

        if status.status.upper() != "COMPLETED":
            print("The run did not complete:", status.error)
            return 1

        # 3. Download. The End returned a file: its name and contents are on the artifact.
        artifact = client.runs.artifacts(run_id).artifact
        output = Path(artifact["file_name"])
        output.write_text(artifact["data"], encoding="utf-8")
        print("Saved", output)
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1], sys.argv[2]))
