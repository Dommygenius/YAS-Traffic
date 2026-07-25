import os
import pandas as pd
import pyodbc
from datetime import datetime

# ---------- CONFIG ----------
SQL_CONN = (
    "DRIVER={ODBC Driver 17 for SQL Server};"
    "SERVER=TIGO;"
    "DATABASE=GSM_KPI;"
    "UID=pmuser;"
    "PWD=pmuser1;"
)

EXCEL_DIR = r"D:\Changes\WR-auto\Reports"
TABLE_NAME = "dbo.Network_traffic_History"

# ---------- FUNCTIONS ----------

def find_latest_excel():
    """Find the latest Excel file in EXCEL_DIR"""
    files = [f for f in os.listdir(EXCEL_DIR) if f.endswith('.xlsx')]
    if not files:
        return None
    files.sort(key=lambda x: os.path.getmtime(os.path.join(EXCEL_DIR, x)), reverse=True)
    return os.path.join(EXCEL_DIR, files[0])


def read_excel(file_path):
    """Read Excel into DataFrame"""
    df = pd.read_excel(file_path)
    return df


def map_columns(df):
    """
    Automatically map Excel columns to SQL Server columns based on patterns.
    This allows 'intelligent' matching without manual renaming.
    """
    mapping = {}
    for col in df.columns:
        col_clean = col.replace(" ", "_").upper()
        if "2G" in col_clean and "VOICE" in col_clean:
            mapping[col] = "VOICE_ERL_2G"
        elif "2G" in col_clean and "VAMOS" in col_clean:
            mapping[col] = "VAMOS_ER_2G"
        elif "2G" in col_clean and "VOL" in col_clean:
            mapping[col] = "DATA_VOL_MB_2G"
        elif "3G" in col_clean and "VOICE" in col_clean:
            mapping[col] = "VOICE_ERL_3G"
        elif "3G" in col_clean and "VOL" in col_clean:
            mapping[col] = "DATA_VOL_MB_3G"
        elif "4G" in col_clean and "VOL" in col_clean:
            mapping[col] = "DATA_VOL_MB_4G"
        elif "5G" in col_clean and "VOL" in col_clean:
            mapping[col] = "DATA_VOL_MB_5G"
        elif "DATE" in col_clean:
            mapping[col] = "DATE_ID"
        elif "HOUR" in col_clean:
            mapping[col] = "HOUR_ID"
    return df.rename(columns=mapping)


def sanitize_dataframe(df):
    """Convert data to correct types for SQL insert"""
    for col in df.columns:
        if "DATE" in col.upper():
            df[col] = pd.to_datetime(df[col], errors='coerce')
        elif "HOUR" in col.upper():
            df[col] = pd.to_numeric(df[col], errors='coerce', downcast='integer')
        else:
            df[col] = pd.to_numeric(df[col], errors='coerce')
    df = df.dropna(subset=["DATE_ID", "HOUR_ID"])  # Remove rows with missing key fields
    return df


def insert_into_sql(df):
    """Insert DataFrame into SQL Server"""
    if df.empty:
        print("No valid data to insert.")
        return
    try:
        conn = pyodbc.connect(SQL_CONN)
        cursor = conn.cursor()
        cursor.fast_executemany = True

        # Prepare insert query
        columns = df.columns.tolist()
        placeholders = ",".join(["?"] * len(columns))
        insert_sql = f"INSERT INTO {TABLE_NAME} ({', '.join(columns)}) VALUES ({placeholders})"

        # Convert DataFrame to list of tuples
        data = [tuple(x) for x in df.to_numpy()]

        # Execute
        cursor.executemany(insert_sql, data)
        conn.commit()
        cursor.close()
        conn.close()
        print(f"Successfully inserted {len(df)} rows into {TABLE_NAME}")
    except Exception as e:
        print("Insert failed:", e)


# ---------- MAIN ----------
def main():
    print("===== Automatic Excel to SQL Import Started =====")
    excel_file = find_latest_excel()
    if not excel_file:
        print("No Excel file found in directory:", EXCEL_DIR)
        return
    print("Processing file:", excel_file)

    df = read_excel(excel_file)
    df = map_columns(df)
    df = sanitize_dataframe(df)
    insert_into_sql(df)
    print("===== Import Finished =====")


if __name__ == "__main__":
    main()
