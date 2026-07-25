import argparse
import math
import re
from datetime import date, datetime
from datetime import timedelta

import pandas as pd
import pyodbc
from sqlalchemy import create_engine
import urllib.parse
from openpyxl import load_workbook

from kweri import NETWORK_TRAFFIC_HISTORY


DEFAULT_SQL_CONN = (
    "DRIVER={ODBC Driver 17 for SQL Server};"
    "SERVER=TIGO;"
    "DATABASE=GSM_KPI;"
    "UID=pmuser;"
    "PWD=Pmuser@123;"
)


HOUR_RE = re.compile(r"^\d{2}:\d{2}$")


def _normalize_text(v) -> str:
    if v is None:
        return ""
    return str(v).strip()


# Volume/counter columns pasted as intraday running totals (00:00 -> hour).
CUMULATIVE_TREND_COLUMNS = frozenset({
    "2G_Voice_Kerls",
    "2G_Data_GB",
    "3G_Voice_Kerls",
    "3G_Data_TB",
    "4G_Data_TB",
    "5G_Data_TB",
    "CS_Traffic_Kerls",
    "PS_Traffic_TB",
    "Avg_SMMO",
    "Total_SMMO_Attempts",
    "CORE_TRAFFIC",
    "Total_Traffic",
})


def _hour_sort_key(hour_val):
    s = _normalize_text(hour_val)
    if not s:
        return 999
    if ":" in s:
        part = s.split(":")[0]
        return int(part) if part.isdigit() else 999
    digits = "".join(ch for ch in s if ch.isdigit())
    if not digits:
        return 999
    n = int(digits)
    if n > 23:
        return n // 100
    return n


def is_cumulative_trend_column(column_name: str) -> bool:
    return column_name in CUMULATIVE_TREND_COLUMNS


def apply_intraday_cumulative(df: pd.DataFrame, value_cols, date_col="DATE_ID", hour_col="HOUR_ID"):
    """Replace hourly counter values with running daily totals through each hour."""
    if df is None or df.empty:
        return df
    out = df.copy()
    out[date_col] = pd.to_datetime(out[date_col], errors="coerce").dt.date
    out["_hour_sort"] = out[hour_col].map(_hour_sort_key)
    out = out.sort_values([date_col, "_hour_sort"], kind="stable")
    for col in value_cols:
        if col not in out.columns:
            continue
        nums = pd.to_numeric(out[col], errors="coerce").fillna(0.0)
        out[col] = nums.groupby(out[date_col], dropna=False).cumsum()
    return out.drop(columns=["_hour_sort"])


def _normalize_kpi_name(v) -> str:
    """
    Normalize KPI labels so template text variations still match:
    - trims, lowercases
    - converts spaces/hyphens to underscores
    - removes other punctuation
    """
    s = _normalize_text(v).lower()
    s = re.sub(r"[\s\-\/]+", "_", s)
    s = re.sub(r"[^a-z0-9_]+", "", s)
    s = re.sub(r"_+", "_", s).strip("_")
    return s


def _as_date(v):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return None
    if isinstance(v, date) and not isinstance(v, datetime):
        return v
    if isinstance(v, datetime):
        return v.date()
    s = str(v).strip()
    if not s:
        return None
    # Accept "mm/dd/yyyy" (query) and common Excel display formats
    for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%d/%m/%Y", "%m/%d/%y"):
        try:
            return datetime.strptime(s, fmt).date()
        except Exception:
            pass
    try:
        return pd.to_datetime(s, errors="coerce").date()
    except Exception:
        return None


def fetch_history(sql_conn_str: str):
    """
    Fetch history data. If the "today/yesterday/last week" window returns no rows,
    automatically retry using the latest DATE_ID in dbo.Network_traffic_History as
    the reference "today".
    """

    def _engine_from_odbc_conn_str(odbc_conn_str: str):
        params = urllib.parse.quote_plus(odbc_conn_str)
        return create_engine(f"mssql+pyodbc:///?odbc_connect={params}", fast_executemany=True)

    def _read_sql(q: str) -> pd.DataFrame:
        engine = _engine_from_odbc_conn_str(sql_conn_str)
        with engine.connect() as conn:
            return pd.read_sql(q, conn)

    df = _read_sql(NETWORK_TRAFFIC_HISTORY)
    if not df.empty:
        return df, "dbo.Network_traffic_History"

    # Fallback: use latest available date in the table as "today"
    fallback_query = """
WITH maxd AS (
    SELECT MAX(CAST(DATE_ID AS DATE)) AS max_date
    FROM dbo.Network_traffic_History
)
SELECT
    CONVERT(varchar(10), h.DATE_ID, 101) AS DATE_ID,
    RIGHT('00' + CAST(TRY_CONVERT(int, TRY_CONVERT(float, h.HOUR_ID)) AS varchar(2)), 2) + ':00' AS HOUR_ID,

    -- Original columns
    h.VOICE_ERL_2G,
    h.VAMOS_ER_2G,
    h.DATA_VOL_MB_2G,
    h.VOICE_ERL_3G,
    h.DATA_VOL_MB_3G,
    h.DATA_VOL_MB_4G,
    h.DATA_VOL_MB_5G,

    -- Calculated KPIs
    (h.VOICE_ERL_2G + h.VAMOS_ER_2G) / 1000.0 AS [2G_Voice_Kerls],
    h.DATA_VOL_MB_2G / 1024.0 AS [2G_Data_GB],
    h.VOICE_ERL_3G / 1000.0 AS [3G_Voice_Kerls],
    h.DATA_VOL_MB_3G / 1000000.0 AS [3G_Data_TB],
    h.DATA_VOL_MB_4G / 1000000.0 AS [4G_Data_TB],
    h.DATA_VOL_MB_5G / 1000000.0 AS [5G_Data_TB],

    -- Aggregated KPIs
    ((h.VOICE_ERL_2G + h.VAMOS_ER_2G)/1000.0 + h.VOICE_ERL_3G/1000.0) AS [CS_Traffic_Kerls],
    ((h.DATA_VOL_MB_2G / 1024.0)/1000.0 + h.DATA_VOL_MB_3G / 1000000.0 + h.DATA_VOL_MB_4G / 1000000.0 + h.DATA_VOL_MB_5G / 1000000.0) AS [PS_Traffic_TB]
FROM dbo.Network_traffic_History h
CROSS JOIN maxd
WHERE CAST(h.DATE_ID AS DATE) IN (
    maxd.max_date,
    DATEADD(DAY, -1, maxd.max_date),
    DATEADD(DAY, -7, maxd.max_date),
    DATEADD(DAY, -8, maxd.max_date)
)
ORDER BY CAST(h.DATE_ID AS DATE), TRY_CONVERT(int, TRY_CONVERT(float, h.HOUR_ID))
"""
    df2 = _read_sql(fallback_query)
    if not df2.empty:
        return df2, "dbo.Network_traffic_History"

    # Diagnostics: confirm whether the source table has any rows/dates
    diag = _read_sql(
        """
SELECT
    COUNT(*) AS cnt,
    MIN(CAST(DATE_ID AS DATE)) AS min_date,
    MAX(CAST(DATE_ID AS DATE)) AS max_date
FROM dbo.Network_traffic_History
"""
    )
    try:
        rec = diag.iloc[0].to_dict() if not diag.empty else {}
    except Exception:
        rec = {}
    print("Diagnostics dbo.Network_traffic_History:", rec)

    # If History table is empty, fallback to dbo.Network_traffic (used by older scripts)
    if rec.get("cnt", 0) in (0, None):
        fallback_table_query = """
WITH maxd AS (
    SELECT MAX(CAST(DATE_ID AS DATE)) AS max_date
    FROM dbo.Network_traffic
)
SELECT
    CONVERT(varchar(10), h.DATE_ID, 101) AS DATE_ID,
    RIGHT('00' + CAST(TRY_CONVERT(int, TRY_CONVERT(float, h.HOUR_ID)) AS varchar(2)), 2) + ':00' AS HOUR_ID,

    -- Original columns (same names expected by KPI calcs)
    h.VOICE_ERL_2G,
    h.VAMOS_ER_2G,
    h.DATA_VOL_MB_2G,
    h.VOICE_ERL_3G,
    h.DATA_VOL_MB_3G,
    h.DATA_VOL_MB_4G,
    h.DATA_VOL_MB_5G,

    -- Calculated KPIs
    (h.VOICE_ERL_2G + h.VAMOS_ER_2G) / 1000.0 AS [2G_Voice_Kerls],
    h.DATA_VOL_MB_2G / 1024.0 AS [2G_Data_GB],
    h.VOICE_ERL_3G / 1000.0 AS [3G_Voice_Kerls],
    h.DATA_VOL_MB_3G / 1000000.0 AS [3G_Data_TB],
    h.DATA_VOL_MB_4G / 1000000.0 AS [4G_Data_TB],
    h.DATA_VOL_MB_5G / 1000000.0 AS [5G_Data_TB],

    -- Aggregated KPIs
    ((h.VOICE_ERL_2G + h.VAMOS_ER_2G)/1000.0 + h.VOICE_ERL_3G/1000.0) AS [CS_Traffic_Kerls],
    ((h.DATA_VOL_MB_2G / 1024.0)/1000.0 + h.DATA_VOL_MB_3G / 1000000.0 + h.DATA_VOL_MB_4G / 1000000.0 + h.DATA_VOL_MB_5G / 1000000.0) AS [PS_Traffic_TB]
FROM dbo.Network_traffic h
CROSS JOIN maxd
WHERE CAST(h.DATE_ID AS DATE) IN (
    maxd.max_date,
    DATEADD(DAY, -1, maxd.max_date),
    DATEADD(DAY, -7, maxd.max_date),
    DATEADD(DAY, -8, maxd.max_date)
)
ORDER BY CAST(h.DATE_ID AS DATE), TRY_CONVERT(int, TRY_CONVERT(float, h.HOUR_ID))
"""
        df3 = _read_sql(fallback_table_query)
        if df3.empty:
            diag2 = _read_sql(
                """
SELECT
    COUNT(*) AS cnt,
    MIN(CAST(DATE_ID AS DATE)) AS min_date,
    MAX(CAST(DATE_ID AS DATE)) AS max_date
FROM dbo.Network_traffic
"""
            )
            try:
                rec2 = diag2.iloc[0].to_dict() if not diag2.empty else {}
            except Exception:
                rec2 = {}
            print("Diagnostics dbo.Network_traffic:", rec2)
        return df3, "dbo.Network_traffic"

    return df2, "dbo.Network_traffic_History"


def _find_hour_header(ws, search_rows=80, search_cols=80):
    for r in range(1, min(search_rows, ws.max_row) + 1):
        for c in range(1, min(search_cols, ws.max_column) + 1):
            v = _normalize_text(ws.cell(row=r, column=c).value)
            if v == "00:00":
                return r, c
    raise ValueError("Could not find hour header '00:00' in sheet 'Trends'.")


def _build_hour_to_col(ws, header_row: int, start_col: int, max_scan=40):
    hour_to_col = {}
    for c in range(start_col, min(start_col + max_scan, ws.max_column) + 1):
        v = _normalize_text(ws.cell(row=header_row, column=c).value)
        if not v:
            break
        if not HOUR_RE.match(v):
            break
        hour_to_col[v] = c
    if not hour_to_col:
        raise ValueError("Hour header row found, but no hour columns detected.")
    return hour_to_col


def _guess_kpi_and_date_cols(ws, header_row: int, hour_start_col: int, expected_kpis: list[str]):
    # Try explicit headers first
    kpi_col = None
    date_col = None

    for c in range(1, hour_start_col):
        v = _normalize_text(ws.cell(row=header_row, column=c).value).lower()
        if v in ("kpi name", "kpi", "kpiname"):
            kpi_col = c
        if v in ("date", "date_id"):
            date_col = c

    scan_rows = min(ws.max_row, header_row + 300)

    if kpi_col is None:
        best = (0, None)
        expected_set = {k.strip() for k in expected_kpis}
        for c in range(1, hour_start_col):
            cnt = 0
            for r in range(1, scan_rows + 1):
                v = _normalize_text(ws.cell(row=r, column=c).value)
                if v in expected_set:
                    cnt += 1
            if cnt > best[0]:
                best = (cnt, c)
        kpi_col = best[1]

    if date_col is None:
        best = (0, None)
        for c in range(1, hour_start_col):
            cnt = 0
            for r in range(1, scan_rows + 1):
                if _as_date(ws.cell(row=r, column=c).value) is not None:
                    cnt += 1
            if cnt > best[0]:
                best = (cnt, c)
        date_col = best[1]

    # Heuristic: date column is often immediately next to KPI column.
    if kpi_col is not None and date_col is not None and abs(date_col - kpi_col) > 3:
        for candidate in (kpi_col + 1, kpi_col + 2, kpi_col - 1):
            if 1 <= candidate < hour_start_col:
                # if this candidate has many parseable dates, prefer it
                cnt = 0
                for r in range(header_row + 1, min(ws.max_row, header_row + 300) + 1):
                    if _as_date(ws.cell(row=r, column=candidate).value) is not None:
                        cnt += 1
                if cnt >= 5:
                    date_col = candidate
                    break

    if kpi_col is None or date_col is None:
        raise ValueError("Could not auto-detect KPI and Date columns in 'Trends'.")

    return kpi_col, date_col


def _build_row_locator(ws, header_row: int, kpi_col: int, date_col: int):
    locator: dict[tuple[str, date], int] = {}
    current_kpi = None
    seen_kpis: set[str] = set()

    for r in range(header_row + 1, ws.max_row + 1):
        kpi_v = _normalize_text(ws.cell(row=r, column=kpi_col).value)
        if kpi_v:
            current_kpi = kpi_v
            seen_kpis.add(_normalize_kpi_name(current_kpi))

        d = _as_date(ws.cell(row=r, column=date_col).value)
        if current_kpi and d:
            locator[(_normalize_kpi_name(current_kpi), d)] = r

    return locator, seen_kpis


def _find_kpi_start_rows(ws, header_row: int, kpi_col: int, expected_kpis: list[str]):
    expected_norm = {_normalize_kpi_name(k): k for k in expected_kpis}
    found: dict[str, int] = {}

    for r in range(header_row + 1, ws.max_row + 1):
        raw = ws.cell(row=r, column=kpi_col).value
        if raw is None:
            continue
        norm = _normalize_kpi_name(raw)
        if norm in expected_norm and norm not in found:
            found[norm] = r

    return found


def paste_into_trends(
    template_path: str,
    output_path: str,
    df: pd.DataFrame,
    sheet_name: str = "Trends",
):
    kpi_cols = [
        "2G_Voice_Kerls",
        "2G_Data_GB",
        "3G_Voice_Kerls",
        "3G_Data_TB",
        "4G_Data_TB",
        "5G_Data_TB",
        "CS_Traffic_Kerls",
        "PS_Traffic_TB",
    ]
    kpi_norm = {k: _normalize_kpi_name(k) for k in kpi_cols}

    missing = [c for c in ["DATE_ID", "HOUR_ID"] + kpi_cols if c not in df.columns]
    if missing:
        raise ValueError(f"Query result missing columns: {missing}")

    df2 = df.copy()
    df2["DATE_ID"] = pd.to_datetime(df2["DATE_ID"], errors="coerce").dt.date
    df2["HOUR_ID"] = df2["HOUR_ID"].astype(str).str.zfill(5)
    df2 = apply_intraday_cumulative(df2, kpi_cols)

    base_date = max([d for d in df2["DATE_ID"].tolist() if d is not None], default=None)
    if base_date is None:
        raise ValueError("No valid DATE_ID values returned by query.")
    expected_dates = [
        base_date - timedelta(days=7),  # same day last week (oldest row first)
        base_date - timedelta(days=1),  # yesterday
        base_date,  # today (or latest available date)
    ]
    date_to_offset = {d: i for i, d in enumerate(expected_dates)}

    wb = load_workbook(template_path, keep_vba=template_path.lower().endswith(".xlsm"))
    ws = wb[sheet_name]

    header_row, hour_start_col = _find_hour_header(ws)
    hour_to_col = _build_hour_to_col(ws, header_row, hour_start_col)
    kpi_col, date_col = _guess_kpi_and_date_cols(ws, header_row, hour_start_col, kpi_cols)
    locator, seen_kpis = _build_row_locator(ws, header_row, kpi_col, date_col)
    kpi_start_rows = _find_kpi_start_rows(ws, header_row, kpi_col, kpi_cols)

    # Write values horizontally, exactly under hour columns
    cells_written = 0
    dates_written = 0

    # Always set the 3 active date rows for each KPI block (column D), so row matching is stable.
    for kpi in kpi_cols:
        k_norm = kpi_norm[kpi]
        start_row = kpi_start_rows.get(k_norm)
        if not start_row:
            continue
        for i, d in enumerate(expected_dates):
            ws.cell(row=start_row + i, column=date_col).value = d
            dates_written += 1
        # Clear stale old 4th row ("yesterday last week") from templates/output history.
        ws.cell(row=start_row + 3, column=date_col).value = None
        for _c in hour_to_col.values():
            ws.cell(row=start_row + 3, column=_c).value = None

    for _, row in df2.iterrows():
        d = row["DATE_ID"]
        h = _normalize_text(row["HOUR_ID"])
        if d is None or not h or h not in hour_to_col:
            continue

        offset = date_to_offset.get(d)
        if offset is None:
            continue

        for kpi in kpi_cols:
            k_norm = kpi_norm[kpi]
            start_row = kpi_start_rows.get(k_norm)
            if not start_row:
                continue
            r_idx = start_row + offset

            v = row[kpi]
            if pd.isna(v):
                v = None
            else:
                v = float(v)

            ws.cell(row=r_idx, column=hour_to_col[h]).value = v
            cells_written += 1

    wb.save(output_path)
    if cells_written == 0:
        # lightweight diagnostics to help align template without modifying it
        print(
            "Trends mapping diagnostics:",
            {
                "header_row": header_row,
                "hour_start_col": hour_start_col,
                "kpi_col": kpi_col,
                "date_col": date_col,
                "hours_detected": len(hour_to_col),
                "locator_rows": len(locator),
                "expected_kpis_norm": [kpi_norm[k] for k in kpi_cols],
                "seen_kpis_norm": sorted(seen_kpis)[:30],
                "kpis_found_in_sheet": len(kpi_start_rows),
                "base_date": str(base_date),
            },
        )
    return {
        "rows_in_df": int(len(df2)),
        "cells_written": int(cells_written),
        "dates_written": int(dates_written),
        "sheet": sheet_name,
    }


def main():
    p = argparse.ArgumentParser(description="Run traffic query and paste into Excel template sheet 'Trends'.")
    p.add_argument("--template", required=True, help="Path to Excel template (.xlsx/.xlsm).")
    p.add_argument("--out", required=True, help="Output workbook path to save.")
    p.add_argument("--sql-conn", default=DEFAULT_SQL_CONN, help="ODBC SQL Server connection string.")
    p.add_argument("--sheet", default="Trends", help="Sheet name (default: Trends).")
    args = p.parse_args()

    df = fetch_history(args.sql_conn)
    paste_into_trends(args.template, args.out, df, sheet_name=args.sheet)
    print(f"Saved: {args.out}")


if __name__ == "__main__":
    main()

