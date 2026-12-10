"""Validated, bounded inputs for local causal backtests."""

import hashlib
import http.client
import ipaddress
import socket
import ssl
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, time as day_time, timedelta, timezone
from pathlib import Path
from typing import Generator
from urllib.parse import urljoin, urlsplit

import pyarrow.parquet as pq

from api.models.schemas import BacktestSetup, ZoneInfo
from api.uploads import MAX_UPLOAD_BYTES, UploadStore
from backtest.data.parquet import load_parquet_bars
from backtest.models.market_data import TimeFrame, TimeUnit

MAX_ROWS = 300_000
MAX_UNCOMPRESSED_BYTES = 256 * 1024 * 1024
DOWNLOAD_SECONDS = 120


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host: str, port: int, address: str):
        super().__init__(host, port, timeout=15, context=ssl.create_default_context())
        self.address = address

    def connect(self) -> None:
        raw = socket.create_connection((self.address, self.port), self.timeout)
        try:
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except BaseException:
            raw.close()
            raise


def _validated_url(url: str):
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        raise ValueError("data URL and redirects must be HTTPS without credentials or fragments")
    port = parsed.port or 443
    addresses = socket.getaddrinfo(parsed.hostname, port, type=socket.SOCK_STREAM)
    if not addresses:
        raise ValueError("data URL hostname has no addresses")
    resolved = []
    for item in addresses:
        address = item[4][0]
        ip = ipaddress.ip_address(address)
        if (
            not ip.is_global
            or ip.is_multicast
            or (ip.version == 6 and ip.ipv4_mapped and not ip.ipv4_mapped.is_global)
        ):
            raise ValueError("data URL must resolve only to public addresses")
        resolved.append(address)
    return parsed, port, resolved[0]


def _download(url: str, path: Path) -> None:
    deadline = time.monotonic() + DOWNLOAD_SECONDS
    for _ in range(4):
        parsed, port, address = _validated_url(url)
        connection = _PinnedHTTPSConnection(parsed.hostname, port, address)
        try:
            target = parsed.path or "/"
            if parsed.query:
                target += "?" + parsed.query
            connection.request("GET", target, headers={"Accept-Encoding": "identity"})
            response = connection.getresponse()
            if response.status in (301, 302, 303, 307, 308):
                location = response.getheader("Location")
                if not location:
                    raise ValueError("data URL redirect has no location")
                url = urljoin(url, location)
                continue
            if response.status != 200:
                raise ValueError("data URL returned HTTP {}".format(response.status))
            length = response.getheader("Content-Length")
            if length is not None and int(length) > MAX_UPLOAD_BYTES:
                raise ValueError("data file exceeds 100 MiB")
            size = 0
            with path.open("wb") as output:
                while True:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("data download exceeded its time limit")
                    chunk = response.read1(64 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > MAX_UPLOAD_BYTES:
                        raise ValueError("data file exceeds 100 MiB")
                    output.write(chunk)
            if length is not None and size != int(length):
                raise ValueError("data download was incomplete")
            return
        finally:
            connection.close()
    raise ValueError("too many data URL redirects")


@contextmanager
def source_file(setup: BacktestSetup, uploads: UploadStore) -> Generator[Path, None, None]:
    if setup.source.kind == "upload":
        identifier = setup.source.upload_id
        if identifier is None or not uploads.exists(identifier):
            raise ValueError("uploaded data source not found")
        yield uploads.path / (identifier + ".parquet")
        return
    if setup.source.url is None:
        raise ValueError("data URL is missing")
    with tempfile.TemporaryDirectory(prefix="backtest-input-") as directory:
        path = Path(directory) / "data.parquet"
        _download(setup.source.url, path)
        yield path


def load_run_bars(setup: BacktestSetup, path: Path):
    with pq.ParquetFile(path) as parquet:
        names = [name.lower() for name in parquet.schema_arrow.names]
        required = {setup.timestamp_column.lower(), "open", "high", "low", "close", "volume"}
        if len(set(names)) != len(names) or not required.issubset(names):
            raise ValueError("Parquet requires unique timestamp and OHLCV columns")
        metadata = parquet.metadata
        if metadata.num_rows > MAX_ROWS:
            raise ValueError("Parquet exceeds the 300,000 row limit")
        if (
            sum(metadata.row_group(i).total_byte_size for i in range(metadata.num_row_groups))
            > MAX_UNCOMPRESSED_BYTES
        ):
            raise ValueError("Parquet exceeds the 256 MiB uncompressed limit")
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    bars = load_parquet_bars(
        str(path),
        setup.trading_pair,
        timeframe=TimeFrame(TimeUnit.MINUTE, setup.bar_minutes),
        timestamp_column=setup.timestamp_column,
    )
    tz = ZoneInfo(setup.timezone)
    start = datetime.combine(setup.start_date, day_time.min, tzinfo=tz).astimezone(timezone.utc)
    end = datetime.combine(setup.end_date + timedelta(days=1), day_time.min, tzinfo=tz).astimezone(
        timezone.utc
    )
    for bar in bars:
        if bar.timestamp.tzinfo is None or bar.timestamp.utcoffset() is None:
            raise ValueError("Parquet timestamps must include a timezone")
    selected = [bar for bar in bars if start <= bar.timestamp.astimezone(timezone.utc) < end]
    if not selected:
        raise ValueError("the selected period contains no bars")
    return selected, end, digest.hexdigest()
