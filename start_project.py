"""Run the two loopback services with a temporary sample workspace."""
import argparse
import json
import signal
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from board.http import LOOPBACK, serve_board
from observations.ingest import ingest
from release.http import serve_release


def stop_on_term(signum, frame):
    raise SystemExit(0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", choices=[LOOPBACK], default=LOOPBACK)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    sample_path = Path(__file__).resolve().parent / "samples" / "night.json"
    sample = json.loads(sample_path.read_text(encoding="utf-8"))
    signal.signal(signal.SIGTERM, stop_on_term)
    with TemporaryDirectory(prefix="star-chart-service-") as path:
        root = Path(path)
        with serve_board(root / "board.db") as board, serve_release(root / "release.db", board.server_port, args.port) as release:
            ingest(release.store, sample["observation_id"], sample["points"])
            thread = Thread(target=board.serve_forever, daemon=True)
            thread.start()
            try:
                release.serve_forever()
            finally:
                board.shutdown()
                thread.join()


if __name__ == "__main__":
    main()
