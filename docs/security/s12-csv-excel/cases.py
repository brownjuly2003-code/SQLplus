"""CSV formula probes written by the export field and line code of SQLplus.

Usage, from `api/`: `.venv/Scripts/python.exe ../docs/security/s12-csv-excel/cases.py
OUT.csv [--old]`. `--old` applies the guard before S12-EXPORT-01: an apostrophe
only before a formula prefix at the field start.
"""

import re
import sys

from sqlplus.execution import stream

TAB, CR, LF, Q = chr(9), chr(13), chr(10), '"'
# (label first, fields); every probe formula evaluates to a number.
CASES = [
    (True, ["a;=1+1"]),
    (True, [TAB + "=1+1"]),
    (True, [CR + "=1+1"]),
    (True, ["x" + TAB + "=1+1"]),
    (True, [" =1+1"]),
    (True, ["=1+1"]),
    (True, ["x,y", "b;=1+1"]),
    (True, ["b;=1+1;c"]),
    (True, ["＝1+1"]),
    (True, ["a;-2+3"]),
    (True, ["a;@SUM(1,1)"]),
    (True, [LF + "=1+1"]),
    (True, ["a" + LF + "=1+1"]),
    (True, ["a;" + Q + "=1+1"]),
    (True, ["a; =1+1"]),
    (True, ["a;'=1+1"]),
    (True, ["a" + LF + "=1+1;x"]),
    (True, ["a;" + Q + "=1+1;b"]),
    (True, ["a;" + Q + Q + "=1+1;b"]),
    (True, ["x" + TAB + Q + "=1+1" + TAB + "b"]),
    (True, ["a" + LF + Q + "=1+1;x"]),
    (False, [Q + "=1+1;b"]),
    (False, ["a;=1+1", "z"]),
    (True, ["plain"]),
]


def main() -> None:
    if "--old" in sys.argv:
        stream._CSV_SPLIT_FORMULA = re.compile("(?!)")
    out = bytearray()
    for n, (label, fields) in enumerate(CASES, 1):
        cells = [stream._csv_field(f"c{n}", 1000, True)[0]] if label else []
        cells += [stream._csv_field(f, 1000, True)[0] for f in fields]
        out += stream._csv_line(cells)
    with open(sys.argv[1], "wb") as fh:
        fh.write(bytes(out))


if __name__ == "__main__":
    main()
