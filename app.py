import os
import pyodbc
import pandas as pd
import numpy as np
from datetime import datetime, date, timedelta
from decimal import Decimal
import sys
import time
import warnings
from Queries import (
    QUERY,
    AVAIL_QUERY,
    AVAIL_DAILY_QUERY,
    AVAILABILITY_ACCUMULATIVE,
    ZONAL_AVAIL_DAILY_QUERY,
    ZONAL_AVAIL_HRLY_QUERY,
    IUB_QUERY,
    IUB_DLY_QUERY,
    SITE_AVAIL_QUERY,
    SITE_AVAIL_HOURLY_QUERY,
)

AVAIL_TABLE = "[Axian_CTIO].[Network_Availability_Hrly]"
AVAIL_DAILY_TABLE = "dbo.Network_Availability"
ZONAL_AVAIL_DAILY_TABLE = "dbo.zonal_avail_daily"
ZONAL_AVAIL_HRLY_TABLE = "dbo.zonal_avail_Hrly"
IUB_TABLE = "dbo.IUB_HRLY"
IUB_DLY_TABLE = "dbo.IUB_DLY"
SITE_AVAIL_TABLE = "dbo.SITE_AVAIL_per_Tech"
SITE_AVAIL_HOURLY_TABLE = "dbo.Site_Availability_Hourly"
AVAIL_ACC_TABLE = "dbo.Availability_Acc"

# Silence pandas warning when using pyodbc DBAPI connection with read_sql.
warnings.filterwarnings(
    "ignore",
    message="pandas only supports SQLAlchemy connectable",
    category=UserWarning,
)

# === Ericsson OSS Sybase connection ===
ERICSSON_CONN = (
    "DSN=reader2;"
    "host=10.10.27.114:2642;"
    "dobroad=none;"
    "uid=dcbo;"
    "pwd=Ersdsson00!;"
    "Database=dwhdb"
)

# === SQL Server connection ===
SQL_CONN = (
    "DRIVER={ODBC Driver 17 for SQL Server};"
    "SERVER=TIGO;"
    "DATABASE=GSM_KPI;"
    "UID=pmuser;"
    "PWD=Pmuser@123;"
)

def fetch_oss_data(query, retries=3, delay=5):
    """Fetch data from Ericsson OSS with retry for transient errors"""
    for attempt in range(1, retries + 1):
        try:
            conn = pyodbc.connect(ERICSSON_CONN)
            cursor = conn.cursor()
            cursor.execute(query)
            columns = [c[0] for c in cursor.description]
            rows = cursor.fetchall()
            conn.close()
            return pd.DataFrame.from_records(rows, columns=columns)
        except Exception as e:
            print(f"[Attempt {attempt}] OSS fetch failed: {e}")
            if attempt < retries:
                print(f"Retrying in {delay}s...")
                time.sleep(delay)
            else:
                raise

def sanitize_dataframe(df):
    """Convert numeric columns to float to prevent decimal precision issues"""
    for col in df.columns:
        if pd.api.types.is_numeric_dtype(df[col]):
            df[col] = pd.to_numeric(df[col], errors='coerce').astype(float)
    return df

def execute_sql(sql, conn, commit=True):
    """Execute SQL with exception handling"""
    try:
        cur = conn.cursor()
        cur.execute(sql)
        if commit:
            conn.commit()
        cur.close()
    except Exception as e:
        print(f"SQL execution error: {e}")
        raise


def _parse_schema_table(table_sql: str):
    t = table_sql.strip()
    if t.startswith("[") and "].[" in t and t.endswith("]"):
        schema, table = t.strip("[]").split("].[")
        return schema, table
    if "." in t and "[" not in t:
        schema, table = t.split(".", 1)
        return schema, table
    raise ValueError(f"Unsupported table name format: {table_sql}")


def get_table_columns(sql_conn, table_sql: str):
    schema, table = _parse_schema_table(table_sql)
    cur = sql_conn.cursor()
    cur.execute(
        """
SELECT COLUMN_NAME
FROM INFORMATION_SCHEMA.COLUMNS
WHERE TABLE_SCHEMA = ? AND TABLE_NAME = ?
ORDER BY ORDINAL_POSITION
""",
        (schema, table),
    )
    cols = [r[0] for r in cur.fetchall()]
    cur.close()
    return cols


def align_dataframe_to_columns(df: pd.DataFrame, columns: list[str]):
    df2 = df.copy()
    for c in columns:
        if c not in df2.columns:
            df2[c] = None
    # drop extras + order
    return df2[[c for c in columns if c in df2.columns]]


def _sql_param_value(v):
    """Convert pandas/NumPy/Decimal values to types ODBC can bind (fixes HY104 Invalid precision)."""
    if v is None:
        return None
    if v is pd.NaT:
        return None
    try:
        if pd.isna(v) and not isinstance(v, (bytes, str)):
            return None
    except (ValueError, TypeError):
        pass
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating, float)):
        f = float(v)
        if np.isnan(f) or np.isinf(f):
            return None
        return f
    if isinstance(v, np.datetime64):
        return pd.Timestamp(v).date()
    if isinstance(v, pd.Timestamp):
        return v.date()
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date) and not isinstance(v, datetime):
        return v
    if isinstance(v, str) and v.strip() == "":
        return None
    return v


def iub_rows_for_insert(df: pd.DataFrame, cols: list[str]) -> list[tuple]:
    """Build insert parameter rows with plain Python types for dbo.IUB_HRLY."""
    out: list[tuple] = []
    for rec in df[cols].itertuples(index=False, name=None):
        out.append(tuple(_sql_param_value(x) for x in rec))
    return out


def _resolve_zonal_hrly_hour_column(table_cols: list[str]) -> str | None:
    """Hour bucket column on dbo.zonal_avail_Hrly (OSS returns HOUR_ID)."""
    umap = {c.upper(): c for c in table_cols}
    for cand in ("HOUR_ID", "HOURID", "HR_ID", "HOUR_NUM", "HOUR_OF_DAY", "HOUR"):
        if cand in umap:
            return umap[cand]
    return None


def _rename_oss_hour_column_to_match(df: pd.DataFrame, hour_db: str) -> pd.DataFrame:
    """Rename OSS hour column to the exact name used in SQL Server."""
    for src in df.columns:
        su = src.upper().replace(" ", "_")
        if su in ("HOUR_ID", "HOURID") or su == "HOUR":
            if src != hour_db:
                return df.rename(columns={src: hour_db})
            return df
    return df


def _coerce_zonal_avail_metrics_for_sql(
    df: pd.DataFrame, table_cols: list[str], hour_col: str | None = None
) -> pd.DataFrame:
    """
    OSS floats can be extreme when denominators are near zero; tight SQL numeric columns overflow.
    dbo.zonal_avail_* uses decimal(6,4): max |value| is 99.9999 (two digits before the point).
    Clip *Avail* to that range and round to 4 dp. (Values of 100% need a wider column, e.g. decimal(7,4).)
    Optionally normalize hour to whole numbers.
    """
    # Matches SQL Server decimal(6, 4): p=6, s=4 => 2 integer digits => [-99.9999, 99.9999]
    lo, hi = -99.9999, 99.9999
    out = df.copy()
    for c in table_cols:
        if c not in out.columns:
            continue
        cu = c.upper()
        if hour_col and (
            c == hour_col or cu in ("HOUR_ID", "HOURID", "HOUR")
        ):
            s = pd.to_numeric(out[c], errors="coerce").replace([np.inf, -np.inf], np.nan)
            out[c] = s.round(0)
            continue
        if "AVAIL" in cu:
            s = pd.to_numeric(out[c], errors="coerce").replace([np.inf, -np.inf], np.nan)
            out[c] = s.clip(lower=lo, upper=hi).round(4)
    return out


def _filter_zonal_hrly_two_hour_lag(
    df: pd.DataFrame, date_col: str, hour_col: str, lag_hours: int = 2
) -> pd.DataFrame:
    """
    For local *today* only, drop rows whose HOUR_ID is newer than (current hour - lag_hours),
    so OSS counters are more likely complete (e.g. at 20:00 keep hours <= 18, skip 19 and 20).
    Older calendar dates are unchanged.
    """
    if df.empty:
        return df
    now = datetime.now()
    today = now.date()
    max_hour_keep = now.hour - lag_hours
    d = pd.to_datetime(df[date_col], errors="coerce").dt.date
    h = pd.to_numeric(df[hour_col], errors="coerce")
    is_today = d == today
    too_fresh = is_today & h.notna() & (h > max_hour_keep)
    n_drop = int(too_fresh.sum())
    if n_drop:
        print(
            f"zonal_avail_Hrly: omitting {n_drop} row(s) for {today} with {hour_col} > {max_hour_keep} "
            f"({lag_hours}h lag; local hour {now.hour})."
        )
    return df.loc[~too_fresh].copy()


def get_existing_keys(sql_conn, table_sql: str, key_cols: list[str], where_sql: str = "", params: tuple = ()) -> pd.DataFrame:
    col_list = ",".join(f"[{c}]" for c in key_cols)
    q = f"SELECT {col_list} FROM {table_sql}"
    if where_sql:
        q += f" WHERE {where_sql}"
    return pd.read_sql(q, sql_conn, params=params)


def _site_hourly_is_wide_table(table_cols: list[str]) -> bool:
    """True if table stores 2G..5G in separate columns (e.g. 2G_Avail), not Technology + Avail_Value."""
    u = {c.upper() for c in table_cols}
    return "2G_AVAIL" in u or "3G_AVAIL" in u


def _col_pick(col_u: dict[str, str], *candidates: str) -> str | None:
    for n in candidates:
        if n.upper() in col_u:
            return col_u[n.upper()]
    return None


def _resolve_site_hourly_key_columns_wide(table_cols: list[str]) -> list[str]:
    umap = {c.upper(): c for c in table_cols}
    d = _col_pick(umap, "DATE_ID")
    h = _col_pick(umap, "Hour_id", "HOUR_ID", "Hour_ID", "hour_id")
    s = _col_pick(umap, "Site_ID", "SITE_ID", "site_id", "RBS")
    if not d or not h or not s:
        raise ValueError(
            f"Site_Availability_Hourly (wide): need DATE_ID, Hour_id, Site_ID. Table has: {table_cols}"
        )
    return [d, h, s]


def site_avail_hourly_oss_to_dataframe_wide(df: pd.DataFrame, sa_cols: list[str]) -> pd.DataFrame:
    """
    Map OSS SITE_AVAIL_HOURLY_QUERY columns (Avail_2G..Avail_5G, rbs, HOUR_ID) to the SQL table layout
    (e.g. 2G_Avail..5G_Avail, Site_ID, Hour_id).
    """
    if df.empty:
        return pd.DataFrame(columns=sa_cols)
    col_u = {c.upper(): c for c in df.columns}
    out: dict[str, pd.Series] = {}
    for c in sa_cols:
        cu = c.upper().replace(" ", "_")
        src = None
        if cu == "DATE_ID":
            src = _col_pick(col_u, "DATE_ID")
        elif cu in ("HOUR_ID", "HOURID") or c == "Hour_id":
            src = _col_pick(col_u, "HOUR_ID", "Hour_id", "hour_id")
        elif "SITE" in cu or cu == "RBS":
            src = _col_pick(col_u, "RBS", "rbs", "Site_ID", "SITE_ID")
        elif cu in ("2G_AVAIL",) or c.startswith("2G_"):
            src = _col_pick(col_u, "Avail_2G", "2G_Avail")
        elif cu in ("3G_AVAIL",) or c.startswith("3G_"):
            src = _col_pick(col_u, "Avail_3G", "3G_Avail")
        elif cu in ("4G_AVAIL",) or c.startswith("4G_"):
            src = _col_pick(col_u, "Avail_4G", "4G_Avail")
        elif cu in ("5G_AVAIL",) or c.startswith("5G_"):
            src = _col_pick(col_u, "Avail_5G", "5G_Avail")
        elif cu == "RNA":
            src = _col_pick(col_u, "RNA")
        else:
            src = _col_pick(col_u, c)
        if src is None:
            raise ValueError(
                f"Site_Availability_Hourly: OSS query has no column mapped to table column [{c}]. "
                f"OSS columns: {list(df.columns)}"
            )
        out[c] = df[src]
    return pd.DataFrame(out)


def _resolve_site_hourly_sql_columns_long(table_cols: list[str]) -> dict[str, str]:
    """
    Long layout: Technology + Avail_Value (+ RNA). Maps roles to actual SQL names.
    """
    umap = {c.upper(): c for c in table_cols}

    def first(*candidates):
        for n in candidates:
            if n.upper() in umap:
                return umap[n.upper()]
        return None

    out = {
        "DATE_ID": first("DATE_ID"),
        "Hour_id": first("Hour_id", "HOUR_ID", "Hour_ID", "hour_id"),
        "Site_ID": first("Site_ID", "SITE_ID", "site_id"),
        "Technology": first("Technology", "TECHNOLOGY", "Tech", "TECH"),
        "Avail_Value": first("Avail_Value", "AVAIL_VALUE", "Avail", "Value"),
        "RNA": first("RNA"),
    }
    missing = [k for k, v in out.items() if v is None]
    if missing:
        raise ValueError(
            f"Site_Availability_Hourly (long): could not map columns {missing}. "
            f"Table has: {table_cols}"
        )
    return out


def site_avail_hourly_wide_to_long(df: pd.DataFrame, sql_columns: dict[str, str]) -> pd.DataFrame:
    """
    OSS returns one row per (DATE_ID, hour, site) with Avail_2G..Avail_5G and RNA.
    Long-layout target table: one row per technology (Avail_Value + RNA).
    sql_columns: from _resolve_site_hourly_sql_columns_long — actual DB names for each role.
    """
    c_date = sql_columns["DATE_ID"]
    c_hour = sql_columns["Hour_id"]
    c_site = sql_columns["Site_ID"]
    c_tech = sql_columns["Technology"]
    c_avail = sql_columns["Avail_Value"]
    c_rna = sql_columns["RNA"]
    empty_cols = [c_date, c_hour, c_site, c_tech, c_avail, c_rna]
    if df.empty:
        return pd.DataFrame(columns=empty_cols)
    col_u = {c.upper(): c for c in df.columns}

    def pick(*candidates):
        for name in candidates:
            if name.upper() in col_u:
                return col_u[name.upper()]
        return None

    src_date = pick("DATE_ID")
    src_hour = pick("HOUR_ID", "Hour_id")
    src_site = pick("RBS", "Site_ID")
    src_rna = pick("RNA")
    if not src_date or not src_hour or not src_site:
        raise ValueError(
            "SITE_AVAIL_HOURLY_QUERY result must include DATE_ID, HOUR_ID (or Hour_id), and rbs (or Site_ID)."
        )
    avail_map = [("2G", "Avail_2G"), ("3G", "Avail_3G"), ("4G", "Avail_4G"), ("5G", "Avail_5G")]
    avail_pick = {tech: pick(an) for tech, an in avail_map}
    rows = []
    for _, r in df.iterrows():
        rna = r[src_rna] if src_rna else None
        for tech, an in avail_map:
            ac = avail_pick.get(tech)
            if ac is None:
                continue
            rows.append(
                {
                    c_date: r[src_date],
                    c_hour: r[src_hour],
                    c_site: r[src_site],
                    c_tech: tech,
                    c_avail: r[ac],
                    c_rna: rna,
                }
            )
    return pd.DataFrame(rows)


def filter_new_rows(df: pd.DataFrame, existing_keys_df: pd.DataFrame, key_cols: list[str]) -> pd.DataFrame:
    if df.empty:
        return df
    if existing_keys_df.empty:
        return df
    left = df[key_cols].copy()
    right = existing_keys_df[key_cols].copy()
    # Normalize key values to avoid false "new row" matches due formatting/type differences.
    for c in key_cols:
        cl = c.lower()
        if "date" in cl:
            left[c] = pd.to_datetime(left[c], errors="coerce").dt.strftime("%Y-%m-%d")
            right[c] = pd.to_datetime(right[c], errors="coerce").dt.strftime("%Y-%m-%d")
        elif "hour" in cl:
            left[c] = pd.to_numeric(left[c], errors="coerce").astype("Int64").astype(str)
            right[c] = pd.to_numeric(right[c], errors="coerce").astype("Int64").astype(str)
        else:
            left[c] = left[c].astype(str).str.strip()
            right[c] = right[c].astype(str).str.strip()
    merged = left.merge(right.drop_duplicates(), on=key_cols, how="left", indicator=True)
    return df[merged["_merge"] == "left_only"].copy()

def main():
    try:
        print("===== Ericsson KPI Import Started =====")
        today = datetime.now().strftime("%Y-%m-%d")
        query = QUERY.replace("{DATE}", today)

        # Step 1: Fetch OSS data
        print("Querying Ericsson OSS...")
        df = fetch_oss_data(query)
        if df.empty:
            print("No data returned from OSS. Exiting.")
            return

        # Step 2: Sanitize numeric columns to float
        df = sanitize_dataframe(df)

        # Step 3: Connect to SQL Server
        sql_conn = pyodbc.connect(SQL_CONN)

        # Step 4: Incremental mode (history) - keep existing rows
        print("Incremental load for Network_traffic (insert new only)...")
        key_cols_traffic = ["DATE_ID", "HOUR_ID"]
        existing_traffic = get_existing_keys(
            sql_conn,
            "dbo.Network_traffic",
            key_cols_traffic,
            "DATE_ID >= ?",
            ((datetime.now().date() - timedelta(days=10)),),
        )
        df_new_traffic = filter_new_rows(df, existing_traffic, key_cols_traffic)
        if df_new_traffic.empty:
            print("No new rows for Network_traffic.")
            sql_conn.close()
        else:
            print(f"New Network_traffic rows to insert: {len(df_new_traffic)} (skipped {len(df) - len(df_new_traffic)})")

        # Step 5: Insert data into SQL Server
            placeholders = ",".join(["?"] * len(df.columns))
            insert_sql = f"INSERT INTO dbo.Network_traffic VALUES ({placeholders})"
            cur = sql_conn.cursor()
            cur.fast_executemany = True

            # Attempt bulk insert without printing bulk error
            try:
                cur.executemany(insert_sql, df_new_traffic.values.tolist())
                sql_conn.commit()
            except Exception:
                # silently fallback to row-by-row insert if bulk fails
                for row in df_new_traffic.values.tolist():
                    try:
                        cur.execute(insert_sql, row)
                    except Exception as row_e:
                        print(f"Row insert failed: {row_e}, skipping row")
                sql_conn.commit()

            cur.close()
            sql_conn.close()
            print(f"===== SUCCESS: {len(df_new_traffic)} new rows inserted into Network_traffic =====")

        # IUB hourly: INSERT only — never TRUNCATE; keep full history. Skip rows whose key already exists.
        try:
            print("Querying Ericsson OSS (IUB_HRLY)...")
            df_iub = fetch_oss_data(IUB_QUERY)
            if not df_iub.empty:
                df_iub = sanitize_dataframe(df_iub)
                sql_conn = pyodbc.connect(SQL_CONN)
                iub_cols = get_table_columns(sql_conn, IUB_TABLE)
                df_iub = align_dataframe_to_columns(df_iub, iub_cols)
                key_cols_iub = ["DATE_ID", "HOUR_ID", "RBS"]
                existing_iub = get_existing_keys(
                    sql_conn,
                    IUB_TABLE,
                    key_cols_iub,
                    "CAST(DATE_ID AS DATE) >= ?",
                    (datetime.now().date() - timedelta(days=10),),
                )
                df_iub_new = filter_new_rows(df_iub, existing_iub, key_cols_iub)
                if df_iub_new.empty:
                    print("No new rows for IUB_HRLY.")
                    sql_conn.close()
                    print(f"===== IUB load finished: 0 of {len(df_iub)} rows inserted into {IUB_TABLE} =====")
                    raise StopIteration
                print(f"New IUB_HRLY rows to insert: {len(df_iub_new)} (skipped {len(df_iub) - len(df_iub_new)})")
                ph = ",".join(["?"] * len(iub_cols))
                col_list = ",".join(f"[{c}]" for c in iub_cols)
                insert_iub_sql = f"INSERT INTO {IUB_TABLE} ({col_list}) VALUES ({ph})"
                cur = sql_conn.cursor()
                inserted_iub = 0
                try:
                    cur.fast_executemany = True
                    cur.executemany(insert_iub_sql, iub_rows_for_insert(df_iub_new, iub_cols))
                    sql_conn.commit()
                    inserted_iub = len(df_iub_new)
                except Exception as bulk_e:
                    print(f"IUB bulk insert failed ({bulk_e}); retrying row-by-row...")
                    sql_conn.rollback()
                    cur.fast_executemany = False
                    for row in iub_rows_for_insert(df_iub_new, iub_cols):
                        try:
                            cur.execute(insert_iub_sql, row)
                            inserted_iub += 1
                        except Exception as row_e:
                            print(f"IUB row insert failed: {row_e}, skipping row")
                    sql_conn.commit()
                cur.close()
                sql_conn.close()
                print(
                    f"===== IUB load finished: {inserted_iub} of {len(df_iub_new)} new rows inserted into {IUB_TABLE} ====="
                )
            else:
                print("No IUB data returned from OSS; skipping IUB import.")
        except StopIteration:
            pass
        except Exception as e:
            print(f"IUB import skipped or failed: {e}")

        # IUB daily: INSERT only — never TRUNCATE. Insert rows for yesterday not already in dbo.IUB_DLY.
        try:
            yday = datetime.now().date() - timedelta(days=1)
            print("Querying Ericsson OSS (IUB_DLY)...")
            df_iub_dly = fetch_oss_data(IUB_DLY_QUERY)
            if df_iub_dly.empty:
                print("No IUB daily data returned from OSS; skipping IUB_DLY import.")
            else:
                df_iub_dly = sanitize_dataframe(df_iub_dly)
                sql_conn = pyodbc.connect(SQL_CONN)
                dly_cols = get_table_columns(sql_conn, IUB_DLY_TABLE)
                df_iub_dly = align_dataframe_to_columns(df_iub_dly, dly_cols)
                key_cols_dly = [c for c in ("DATE_ID", "RNC", "REG", "RBS") if c in dly_cols]
                if len(key_cols_dly) != 4:
                    sql_conn.close()
                    print("IUB_DLY: need columns DATE_ID, RNC, REG, RBS for incremental load; skipping.")
                else:
                    existing_dly = get_existing_keys(
                        sql_conn,
                        IUB_DLY_TABLE,
                        key_cols_dly,
                        "CAST(DATE_ID AS DATE) = ?",
                        (yday,),
                    )
                    df_iub_dly_new = filter_new_rows(df_iub_dly, existing_dly, key_cols_dly)
                    if df_iub_dly_new.empty:
                        print(
                            f"No new IUB_DLY rows for {yday} (skipped {len(df_iub_dly)}; all keys already in DB)."
                        )
                        sql_conn.close()
                    else:
                        print(
                            f"New IUB_DLY rows to insert: {len(df_iub_dly_new)} "
                            f"(skipped {len(df_iub_dly) - len(df_iub_dly_new)})"
                        )
                        dly_rows = iub_rows_for_insert(df_iub_dly_new, dly_cols)
                        placeholders = ",".join(["?"] * len(dly_cols))
                        col_list = ",".join(f"[{c}]" for c in dly_cols)
                        insert_dly_sql = f"INSERT INTO {IUB_DLY_TABLE} ({col_list}) VALUES ({placeholders})"
                        cur = sql_conn.cursor()
                        cur.fast_executemany = True
                        inserted_dly = 0
                        try:
                            cur.executemany(insert_dly_sql, dly_rows)
                            sql_conn.commit()
                            inserted_dly = len(dly_rows)
                        except Exception:
                            for row in dly_rows:
                                try:
                                    cur.execute(insert_dly_sql, row)
                                    inserted_dly += 1
                                except Exception as row_e:
                                    print(f"IUB_DLY row insert failed: {row_e}, skipping row")
                            sql_conn.commit()
                        cur.close()
                        sql_conn.close()
                        print(
                            f"===== IUB_DLY load finished: {inserted_dly} of {len(df_iub_dly_new)} new rows inserted into {IUB_DLY_TABLE} ====="
                        )
        except Exception as e:
            print(f"IUB_DLY import skipped or failed: {e}")

        # Step 5b: dbo.Network_Availability — OSS returns up to 30 days ending yesterday; insert DATE_IDs not yet in SQL.
        # Runs only during local hour 03:00–03:59 so each morning load adds yesterday (and any gaps) without today’s partial day.
        # Other runs skip this block unless RUN_AVAIL_DAILY=1.
        try:
            force_daily = os.environ.get("RUN_AVAIL_DAILY", "").strip().lower() in ("1", "true", "yes")
            in_daily_window = datetime.now().hour == 3
            if not in_daily_window and not force_daily:
                print(
                    "dbo.Network_Availability (daily): skipped (window is local 03:00–03:59 only; "
                    "set RUN_AVAIL_DAILY=1 to force a run)."
                )
            else:
                if force_daily and not in_daily_window:
                    print("dbo.Network_Availability (daily): RUN_AVAIL_DAILY=1 — forcing run outside 03:00 window.")
                print("Querying Ericsson OSS (dbo.Network_Availability daily)...")
                df_ad = fetch_oss_data(AVAIL_DAILY_QUERY)
                if df_ad.empty:
                    print("No Network_Availability (daily) data returned from OSS; skipping.")
                else:
                    df_ad = sanitize_dataframe(df_ad)
                    sql_conn = pyodbc.connect(SQL_CONN)
                    ad_cols = get_table_columns(sql_conn, AVAIL_DAILY_TABLE)
                    df_ad = align_dataframe_to_columns(df_ad, ad_cols)
                    key_cols_ad = ["DATE_ID"]
                    existing_ad = get_existing_keys(
                        sql_conn,
                        AVAIL_DAILY_TABLE,
                        key_cols_ad,
                        "CAST(DATE_ID AS DATE) >= CAST(DATEADD(DAY, -30, GETDATE()) AS DATE) "
                        "AND CAST(DATE_ID AS DATE) <= CAST(DATEADD(DAY, -1, GETDATE()) AS DATE)",
                    )
                    df_ad_new = filter_new_rows(df_ad, existing_ad, key_cols_ad)
                    if df_ad_new.empty:
                        print("No new rows for dbo.Network_Availability.")
                        sql_conn.close()
                    else:
                        print(
                            f"New dbo.Network_Availability rows to insert: {len(df_ad_new)} "
                            f"(skipped {len(df_ad) - len(df_ad_new)})"
                        )
                        ad_rows = iub_rows_for_insert(df_ad_new, ad_cols)
                        placeholders = ",".join(["?"] * len(ad_cols))
                        col_list = ",".join(f"[{c}]" for c in ad_cols)
                        insert_ad_sql = f"INSERT INTO {AVAIL_DAILY_TABLE} ({col_list}) VALUES ({placeholders})"
                        cur = sql_conn.cursor()
                        cur.fast_executemany = True
                        inserted_ad = 0
                        try:
                            cur.executemany(insert_ad_sql, ad_rows)
                            sql_conn.commit()
                            inserted_ad = len(ad_rows)
                        except Exception as bulk_e:
                            print(f"dbo.Network_Availability bulk insert failed ({bulk_e}); retrying row-by-row...")
                            sql_conn.rollback()
                            cur.fast_executemany = False
                            for row in ad_rows:
                                try:
                                    cur.execute(insert_ad_sql, row)
                                    inserted_ad += 1
                                except Exception as row_e:
                                    print(f"Network_Availability row insert failed: {row_e}, skipping row")
                            sql_conn.commit()
                        cur.close()
                        sql_conn.close()
                        print(
                            f"===== SUCCESS: {inserted_ad} new rows inserted into {AVAIL_DAILY_TABLE} ====="
                        )
        except Exception as e:
            print(f"dbo.Network_Availability import skipped or failed: {e}")

        # Step 5c: dbo.zonal_avail_daily — zonal 2G/3G/4G from OSS day tables; same 03:00 window as Network_Availability daily.
        try:
            force_zonal = os.environ.get("RUN_ZONAL_AVAIL_DAILY", "").strip().lower() in ("1", "true", "yes")
            in_daily_window = datetime.now().hour == 3
            if not in_daily_window and not force_zonal:
                print(
                    "dbo.zonal_avail_daily: skipped (window is local 03:00–03:59 only; "
                    "set RUN_ZONAL_AVAIL_DAILY=1 to force a run)."
                )
            else:
                if force_zonal and not in_daily_window:
                    print("dbo.zonal_avail_daily: RUN_ZONAL_AVAIL_DAILY=1 — forcing run outside 03:00 window.")
                print("Querying Ericsson OSS (dbo.zonal_avail_daily)...")
                df_zd = fetch_oss_data(ZONAL_AVAIL_DAILY_QUERY)
                if df_zd.empty:
                    print("No zonal_avail_daily data returned from OSS; skipping.")
                else:
                    df_zd = sanitize_dataframe(df_zd)
                    sql_conn = pyodbc.connect(SQL_CONN)
                    zd_cols = get_table_columns(sql_conn, ZONAL_AVAIL_DAILY_TABLE)
                    df_zd = align_dataframe_to_columns(df_zd, zd_cols)
                    df_zd = _coerce_zonal_avail_metrics_for_sql(df_zd, zd_cols, None)
                    key_cols_zd = [c for c in ("DATE_ID", "Zone") if c in zd_cols]
                    if len(key_cols_zd) != 2:
                        sql_conn.close()
                        print("zonal_avail_daily: need columns DATE_ID and Zone; skipping.")
                    else:
                        existing_zd = get_existing_keys(
                            sql_conn,
                            ZONAL_AVAIL_DAILY_TABLE,
                            key_cols_zd,
                            "CAST(DATE_ID AS DATE) >= CAST(DATEADD(DAY, -180, GETDATE()) AS DATE) "
                            "AND CAST(DATE_ID AS DATE) <= CAST(DATEADD(DAY, -1, GETDATE()) AS DATE)",
                        )
                        df_zd_new = filter_new_rows(df_zd, existing_zd, key_cols_zd)
                        if df_zd_new.empty:
                            print("No new rows for dbo.zonal_avail_daily.")
                            sql_conn.close()
                        else:
                            print(
                                f"New dbo.zonal_avail_daily rows to insert: {len(df_zd_new)} "
                                f"(skipped {len(df_zd) - len(df_zd_new)})"
                            )
                            zd_rows = iub_rows_for_insert(df_zd_new, zd_cols)
                            placeholders = ",".join(["?"] * len(zd_cols))
                            col_list = ",".join(f"[{c}]" for c in zd_cols)
                            insert_zd_sql = f"INSERT INTO {ZONAL_AVAIL_DAILY_TABLE} ({col_list}) VALUES ({placeholders})"
                            cur = sql_conn.cursor()
                            cur.fast_executemany = True
                            inserted_zd = 0
                            try:
                                cur.executemany(insert_zd_sql, zd_rows)
                                sql_conn.commit()
                                inserted_zd = len(zd_rows)
                            except Exception as bulk_e:
                                print(f"dbo.zonal_avail_daily bulk insert failed ({bulk_e}); retrying row-by-row...")
                                sql_conn.rollback()
                                cur.fast_executemany = False
                                for row in zd_rows:
                                    try:
                                        cur.execute(insert_zd_sql, row)
                                        inserted_zd += 1
                                    except Exception as row_e:
                                        print(f"zonal_avail_daily row insert failed: {row_e}, skipping row")
                                sql_conn.commit()
                            cur.close()
                            sql_conn.close()
                            print(
                                f"===== SUCCESS: {inserted_zd} new rows inserted into {ZONAL_AVAIL_DAILY_TABLE} ====="
                            )
        except Exception as e:
            print(f"dbo.zonal_avail_daily import skipped or failed: {e}")

        # Step 5d: dbo.zonal_avail_Hrly — hourly zonal 2G/3G/4G; incremental (DATE_ID, hour, Zone); runs every ETL like other hourly loads.
        try:
            print("Querying Ericsson OSS (dbo.zonal_avail_Hrly)...")
            df_zh = fetch_oss_data(ZONAL_AVAIL_HRLY_QUERY)
            if df_zh.empty:
                print("No zonal_avail_Hrly data returned from OSS; skipping.")
            else:
                sql_conn = pyodbc.connect(SQL_CONN)
                zh_cols = get_table_columns(sql_conn, ZONAL_AVAIL_HRLY_TABLE)
                date_c = next((c for c in zh_cols if c.upper() == "DATE_ID"), None)
                zone_c = next((c for c in zh_cols if c.upper() == "ZONE"), None)
                hour_db = _resolve_zonal_hrly_hour_column(zh_cols)
                if not date_c or not hour_db or not zone_c:
                    sql_conn.close()
                    print(
                        "zonal_avail_Hrly: need columns DATE_ID, Zone, and an hour key column "
                        "(e.g. HOUR_ID, Hour_id, HOURID, HR_ID). "
                        f"Table columns from DB: {zh_cols}. "
                        "If there is no hour column, add: ALTER TABLE dbo.zonal_avail_Hrly ADD HOUR_ID INT NULL;"
                    )
                else:
                    df_zh = _rename_oss_hour_column_to_match(df_zh, hour_db)
                    df_zh = sanitize_dataframe(df_zh)
                    df_zh = align_dataframe_to_columns(df_zh, zh_cols)
                    df_zh = _coerce_zonal_avail_metrics_for_sql(df_zh, zh_cols, hour_db)
                    df_zh = _filter_zonal_hrly_two_hour_lag(df_zh, date_c, hour_db, lag_hours=2)
                    key_cols_zh = [date_c, hour_db, zone_c]
                    existing_zh = get_existing_keys(
                        sql_conn,
                        ZONAL_AVAIL_HRLY_TABLE,
                        key_cols_zh,
                        f"CAST([{date_c}] AS DATE) >= DATEADD(DAY, -7, CAST(GETDATE() AS DATE))",
                    )
                    df_zh_new = filter_new_rows(df_zh, existing_zh, key_cols_zh)
                    if df_zh_new.empty:
                        print("No new rows for dbo.zonal_avail_Hrly.")
                        sql_conn.close()
                    else:
                        print(
                            f"New dbo.zonal_avail_Hrly rows to insert: {len(df_zh_new)} "
                            f"(skipped {len(df_zh) - len(df_zh_new)})"
                        )
                        zh_rows = iub_rows_for_insert(df_zh_new, zh_cols)
                        placeholders = ",".join(["?"] * len(zh_cols))
                        col_list = ",".join(f"[{c}]" for c in zh_cols)
                        insert_zh_sql = f"INSERT INTO {ZONAL_AVAIL_HRLY_TABLE} ({col_list}) VALUES ({placeholders})"
                        cur = sql_conn.cursor()
                        cur.fast_executemany = True
                        inserted_zh = 0
                        try:
                            cur.executemany(insert_zh_sql, zh_rows)
                            sql_conn.commit()
                            inserted_zh = len(zh_rows)
                        except Exception as bulk_e:
                            print(f"dbo.zonal_avail_Hrly bulk insert failed ({bulk_e}); retrying row-by-row...")
                            sql_conn.rollback()
                            cur.fast_executemany = False
                            row_fail = 0
                            first_row_err = None
                            for row in zh_rows:
                                try:
                                    cur.execute(insert_zh_sql, row)
                                    inserted_zh += 1
                                except Exception as row_e:
                                    row_fail += 1
                                    if first_row_err is None:
                                        first_row_err = row_e
                            if row_fail:
                                extra = f" ({row_fail - 1} additional; same error type)" if row_fail > 1 else ""
                                print(
                                    f"zonal_avail_Hrly: {row_fail} row(s) still failed after coercion{extra}. "
                                    f"First error: {first_row_err}"
                                )
                            sql_conn.commit()
                        cur.close()
                        sql_conn.close()
                        print(
                            f"===== SUCCESS: {inserted_zh} new rows inserted into {ZONAL_AVAIL_HRLY_TABLE} ====="
                        )
        except Exception as e:
            print(f"dbo.zonal_avail_Hrly import skipped or failed: {e}")

        # Step 6: Availability query + import (does not affect traffic load)
        print("Querying Ericsson OSS (Network_Availability_Hrly)...")
        df_avail = fetch_oss_data(AVAIL_QUERY)
        if df_avail.empty:
            print("No availability data returned from OSS. Skipping availability import.")
            return

        # Keep as strings (destination table is nvarchar(max) for all columns)
        df_avail = df_avail.astype(str)

        sql_conn = pyodbc.connect(SQL_CONN)
        avail_cols = get_table_columns(sql_conn, AVAIL_TABLE)
        df_avail = align_dataframe_to_columns(df_avail, avail_cols)

        key_cols_avail = ["DATE_ID", "Hour_id"]
        existing_avail = get_existing_keys(
            sql_conn,
            AVAIL_TABLE,
            key_cols_avail,
            "TRY_CONVERT(date, DATE_ID) >= DATEADD(DAY,-10,CAST(GETDATE() AS date))",
        )
        df_avail_new = filter_new_rows(df_avail, existing_avail, key_cols_avail)
        if df_avail_new.empty:
            print("No new rows for Network_Availability_Hrly.")
            sql_conn.close()
            print("===== SUCCESS: 0 new rows inserted into Network_Availability_Hrly =====")
        else:
            print(f"New Network_Availability_Hrly rows to insert: {len(df_avail_new)} (skipped {len(df_avail) - len(df_avail_new)})")

            placeholders = ",".join(["?"] * len(avail_cols))
            col_list = ",".join(f"[{c}]" for c in avail_cols)
            insert_avail_sql = f"INSERT INTO {AVAIL_TABLE} ({col_list}) VALUES ({placeholders})"
            cur = sql_conn.cursor()
            cur.fast_executemany = True
            try:
                cur.executemany(insert_avail_sql, df_avail_new[avail_cols].values.tolist())
                sql_conn.commit()
            except Exception:
                for row in df_avail_new[avail_cols].values.tolist():
                    try:
                        cur.execute(insert_avail_sql, row)
                    except Exception as row_e:
                        print(f"Row insert failed: {row_e}, skipping row")
                sql_conn.commit()
            cur.close()
            sql_conn.close()

            print(f"===== SUCCESS: {len(df_avail_new)} new rows inserted into Network_Availability_Hrly =====")

        # Step 7: Site availability per technology (incremental insert only)
        print("Querying Ericsson OSS (SITE_AVAIL_per_Tech)...")
        df_site = fetch_oss_data(SITE_AVAIL_QUERY)
        if df_site.empty:
            print("No SITE_AVAIL_per_Tech data returned from OSS. Skipping site availability import.")
        else:
            df_site = sanitize_dataframe(df_site)
            sql_conn = pyodbc.connect(SQL_CONN)
            site_cols = get_table_columns(sql_conn, SITE_AVAIL_TABLE)
            df_site = align_dataframe_to_columns(df_site, site_cols)

            key_cols_site = ["DATE_ID", "RBS"]
            existing_site = get_existing_keys(
                sql_conn,
                SITE_AVAIL_TABLE,
                key_cols_site,
                "DATE_ID >= DATEADD(DAY,-1,CAST(GETDATE() AS date))",
            )
            df_site_new = filter_new_rows(df_site, existing_site, key_cols_site)
            if df_site_new.empty:
                print("No new rows for SITE_AVAIL_per_Tech.")
                sql_conn.close()
                print("===== SUCCESS: 0 new rows inserted into SITE_AVAIL_per_Tech =====")
            else:
                print(
                    f"New SITE_AVAIL_per_Tech rows to insert: {len(df_site_new)} "
                    f"(skipped {len(df_site) - len(df_site_new)})"
                )
                placeholders = ",".join(["?"] * len(site_cols))
                col_list = ",".join(f"[{c}]" for c in site_cols)
                insert_site_sql = f"INSERT INTO {SITE_AVAIL_TABLE} ({col_list}) VALUES ({placeholders})"
                cur = sql_conn.cursor()
                cur.fast_executemany = True
                try:
                    cur.executemany(insert_site_sql, df_site_new[site_cols].values.tolist())
                    sql_conn.commit()
                except Exception:
                    for row in df_site_new[site_cols].values.tolist():
                        try:
                            cur.execute(insert_site_sql, row)
                        except Exception as row_e:
                            print(f"SITE_AVAIL row insert failed: {row_e}, skipping row")
                    sql_conn.commit()
                cur.close()
                sql_conn.close()
                print(
                    f"===== SUCCESS: {len(df_site_new)} new rows inserted into SITE_AVAIL_per_Tech ====="
                )

        # Step 8: Hourly per-site per-tech availability (incremental insert only)
        # Table may be wide (2G_Avail..5G_Avail + RNA) or long (Technology + Avail_Value + RNA).
        print("Querying Ericsson OSS (Site_Availability_Hourly)...")
        df_sh = fetch_oss_data(SITE_AVAIL_HOURLY_QUERY)
        if df_sh.empty:
            print("No Site_Availability_Hourly data returned from OSS. Skipping hourly site availability import.")
        else:
            sql_conn = pyodbc.connect(SQL_CONN)
            sa_cols = get_table_columns(sql_conn, SITE_AVAIL_HOURLY_TABLE)
            df_sh_long = pd.DataFrame()
            key_sa = []
            date_col = "DATE_ID"
            try:
                if _site_hourly_is_wide_table(sa_cols):
                    df_sh_long = site_avail_hourly_oss_to_dataframe_wide(df_sh, sa_cols)
                    key_sa = _resolve_site_hourly_key_columns_wide(sa_cols)
                    date_col = key_sa[0]
                else:
                    sql_colmap = _resolve_site_hourly_sql_columns_long(sa_cols)
                    df_sh_long = site_avail_hourly_wide_to_long(df_sh, sql_colmap)
                    date_col = sql_colmap["DATE_ID"]
                    key_sa = [
                        date_col,
                        sql_colmap["Hour_id"],
                        sql_colmap["Site_ID"],
                        sql_colmap["Technology"],
                    ]
            except ValueError as ve:
                print(f"Site_Availability_Hourly: {ve}")
                sql_conn.close()
            else:
                if df_sh_long.empty:
                    print("No rows after mapping Site_Availability_Hourly; skipping insert.")
                    sql_conn.close()
                else:
                    df_sh_long = sanitize_dataframe(df_sh_long)
                    df_sh_long = align_dataframe_to_columns(df_sh_long, sa_cols)

                    existing_sa = get_existing_keys(
                        sql_conn,
                        SITE_AVAIL_HOURLY_TABLE,
                        key_sa,
                        f"CAST([{date_col}] AS DATE) >= DATEADD(DAY,-10,CAST(GETDATE() AS date))",
                    )
                    df_sa_new = filter_new_rows(df_sh_long, existing_sa, key_sa)
                    if df_sa_new.empty:
                        print("No new rows for Site_Availability_Hourly.")
                        sql_conn.close()
                        print("===== SUCCESS: 0 new rows inserted into Site_Availability_Hourly =====")
                    else:
                        print(
                            f"New Site_Availability_Hourly rows to insert: {len(df_sa_new)} "
                            f"(skipped {len(df_sh_long) - len(df_sa_new)})"
                        )
                        placeholders = ",".join(["?"] * len(sa_cols))
                        col_list = ",".join(f"[{c}]" for c in sa_cols)
                        insert_sa_sql = f"INSERT INTO {SITE_AVAIL_HOURLY_TABLE} ({col_list}) VALUES ({placeholders})"
                        cur = sql_conn.cursor()
                        cur.fast_executemany = True
                        try:
                            cur.executemany(insert_sa_sql, df_sa_new[sa_cols].values.tolist())
                            sql_conn.commit()
                        except Exception:
                            for row in df_sa_new[sa_cols].values.tolist():
                                try:
                                    cur.execute(insert_sa_sql, row)
                                except Exception as row_e:
                                    print(f"Site_Availability_Hourly row insert failed: {row_e}, skipping row")
                            sql_conn.commit()
                        cur.close()
                        sql_conn.close()
                        print(
                            f"===== SUCCESS: {len(df_sa_new)} new rows inserted into Site_Availability_Hourly ====="
                        )

        # Step 9: Availability accumulative (daily) - full refresh each run.
        try:
            print("Querying Ericsson OSS (Availability_Acc)...")
            df_acc = fetch_oss_data(AVAILABILITY_ACCUMULATIVE)
            df_acc = sanitize_dataframe(df_acc)
            sql_conn = pyodbc.connect(SQL_CONN)
            acc_cols = get_table_columns(sql_conn, AVAIL_ACC_TABLE)
            df_acc = align_dataframe_to_columns(df_acc, acc_cols)

            cur = sql_conn.cursor()
            cur.execute(f"DELETE FROM {AVAIL_ACC_TABLE}")
            sql_conn.commit()

            if df_acc.empty:
                cur.close()
                sql_conn.close()
                print("dbo.Availability_Acc refreshed: table cleared, 0 rows inserted.")
            else:
                print(f"Refreshing dbo.Availability_Acc with {len(df_acc)} row(s).")
                acc_rows = iub_rows_for_insert(df_acc, acc_cols)
                placeholders = ",".join(["?"] * len(acc_cols))
                col_list = ",".join(f"[{c}]" for c in acc_cols)
                insert_acc_sql = f"INSERT INTO {AVAIL_ACC_TABLE} ({col_list}) VALUES ({placeholders})"
                cur.fast_executemany = True
                inserted_acc = 0
                try:
                    cur.executemany(insert_acc_sql, acc_rows)
                    sql_conn.commit()
                    inserted_acc = len(acc_rows)
                except Exception as bulk_e:
                    print(f"dbo.Availability_Acc bulk insert failed ({bulk_e}); retrying row-by-row...")
                    sql_conn.rollback()
                    cur.fast_executemany = False
                    for row in acc_rows:
                        try:
                            cur.execute(insert_acc_sql, row)
                            inserted_acc += 1
                        except Exception as row_e:
                            print(f"Availability_Acc row insert failed: {row_e}, skipping row")
                    sql_conn.commit()
                cur.close()
                sql_conn.close()
                print(
                    f"===== SUCCESS: {inserted_acc} rows inserted into {AVAIL_ACC_TABLE} after refresh ====="
                )
        except Exception as e:
            print(f"dbo.Availability_Acc import skipped or failed: {e}")

    except Exception as e:
        print("ETL FAILED:")
        print(e)
        sys.exit(1)

if __name__ == "__main__":
    main()