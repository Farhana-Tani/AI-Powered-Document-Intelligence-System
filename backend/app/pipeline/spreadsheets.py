"""XLSX / XLS / CSV reading. Every sheet is returned as a grid plus a text rendering for search."""
import csv
import io
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime

from ..errors import CorruptedFileError, LimitExceededError


@dataclass
class SheetData:
    name: str
    grid: list[list] = field(default_factory=list)  # raw rows, trailing empties trimmed

    @property
    def text(self) -> str:
        return "\n".join("  ".join(cell_str(c) for c in r) for r in self.grid)


def cell_str(v) -> str:
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.date().isoformat() if v.time().isoformat() == "00:00:00" else v.isoformat(sep=" ")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _clean(rows):
    out = []
    for r in rows:
        r = list(r)
        while r and (r[-1] is None or (isinstance(r[-1], str) and not r[-1].strip())):
            r.pop()
        out.append(r)
    while out and not out[-1]:
        out.pop()
    return out


def _decode(raw: bytes) -> str:
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")


def read_csv(path, s) -> list[SheetData]:
    raw = open(path, "rb").read()
    text = _decode(raw)
    if not text.strip():
        raise CorruptedFileError("CSV file is empty")
    try:
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = []
    try:
        for i, row in enumerate(csv.reader(io.StringIO(text), dialect)):
            if i >= s.max_sheet_rows:
                raise LimitExceededError(f"CSV exceeds {s.max_sheet_rows} rows")
            rows.append(row)
    except csv.Error as e:
        raise CorruptedFileError(f"Malformed CSV: {e}") from e
    return [SheetData("csv", _clean(rows))]


def read_xlsx(path, s) -> list[SheetData]:
    import openpyxl
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except (zipfile.BadZipFile, KeyError, OSError, ValueError, Exception) as e:
        raise CorruptedFileError(f"Cannot open workbook: {e}") from e
    sheets = []
    try:
        for ws in wb.worksheets:
            rows = []
            try:
                for i, r in enumerate(ws.iter_rows(values_only=True)):
                    if i >= s.max_sheet_rows:
                        raise LimitExceededError(f"Sheet '{ws.title}' exceeds {s.max_sheet_rows} rows")
                    rows.append(r)
            except LimitExceededError:
                raise
            except Exception as e:
                raise CorruptedFileError(f"Sheet '{ws.title}' unreadable: {e}") from e
            sheets.append(SheetData(ws.title, _clean(rows)))
    finally:
        wb.close()
    return sheets


def read_xls(path, s) -> list[SheetData]:
    import pandas as pd
    try:
        book = pd.read_excel(path, sheet_name=None, header=None, engine="xlrd", dtype=object)
    except Exception as e:
        raise CorruptedFileError(f"Cannot open .xls workbook: {e}") from e
    out = []
    for name, df in book.items():
        if len(df) > s.max_sheet_rows:
            raise LimitExceededError(f"Sheet '{name}' exceeds {s.max_sheet_rows} rows")
        rows = [[None if (v is None or (isinstance(v, float) and v != v)) else v for v in r]
                for r in df.itertuples(index=False, name=None)]
        out.append(SheetData(str(name), _clean(rows)))
    return out


def read_spreadsheet(path, ftype, s) -> list[SheetData]:
    sheets = {"csv": read_csv, "xlsx": read_xlsx, "xls": read_xls}[ftype](path, s)
    if not any(sh.grid for sh in sheets):
        raise CorruptedFileError("Spreadsheet contains no data")
    return sheets
