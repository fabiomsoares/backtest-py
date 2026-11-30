"""Download a parquet file from an explicit data-provider URL."""

import argparse
import shutil
from pathlib import Path
from urllib.request import urlopen


def download(url: str, output: str) -> Path:
    destination = Path(output)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with urlopen(url, timeout=60) as response, destination.open("wb") as stream:
        shutil.copyfileobj(response, stream)
    return destination


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Download licensed market data supplied as parquet."
    )
    parser.add_argument("url", help="Provider URL for the parquet file")
    parser.add_argument(
        "--output",
        default="data/raw/WIN$N.parquet",
        help="Destination parquet path",
    )
    args = parser.parse_args()
    output = download(args.url, args.output)
    print("Downloaded {}".format(output))


if __name__ == "__main__":
    main()
