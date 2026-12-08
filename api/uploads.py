"""Bounded local Parquet uploads for saved data sources."""

import os
from pathlib import Path
from uuid import uuid4

import pyarrow as pa
import pyarrow.parquet as pq
from fastapi import HTTPException, Request

MAX_UPLOAD_BYTES = 100 * 1024 * 1024


class UploadStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.mkdir(parents=True, mode=0o700, exist_ok=True)

    def exists(self, identifier: str) -> bool:
        return (self.path / (identifier + ".parquet")).is_file()

    def check_timestamp(self, identifier: str, column: str) -> None:
        try:
            with pq.ParquetFile(self.path / (identifier + ".parquet")) as parquet:
                columns = {name.lower() for name in parquet.schema_arrow.names}
        except (pa.ArrowException, OSError) as exc:
            raise HTTPException(status_code=422, detail="Cannot read uploaded Parquet") from exc
        if column.lower() not in columns:
            raise HTTPException(status_code=422, detail="Timestamp column not found in upload")

    async def save(self, request: Request) -> str:
        identifier = uuid4().hex
        path = self.path / (identifier + ".parquet")
        complete = False
        created = False
        try:
            size = 0
            descriptor = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            created = True
            with os.fdopen(descriptor, "wb") as output:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_UPLOAD_BYTES:
                        raise HTTPException(
                            status_code=413, detail="Parquet upload exceeds 100 MiB"
                        )
                    output.write(chunk)
            try:
                with pq.ParquetFile(path) as parquet:
                    columns = {name.lower() for name in parquet.schema_arrow.names}
                    if not {"open", "high", "low", "close"}.issubset(columns):
                        raise HTTPException(
                            status_code=422, detail="Parquet must contain OHLC columns"
                        )
                    if "volume" not in columns:
                        raise HTTPException(status_code=422, detail="Parquet must contain volume")
                    if parquet.metadata.num_rows == 0:
                        raise HTTPException(status_code=422, detail="Parquet must contain rows")
            except (pa.ArrowException, OSError) as exc:
                raise HTTPException(status_code=422, detail="Invalid Parquet file") from exc
            complete = True
            return identifier
        finally:
            if created and not complete:
                path.unlink(missing_ok=True)
