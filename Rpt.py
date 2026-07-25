import argparse
import os
from datetime import date, datetime, timedelta
import urllib.parse

import export_trends
import pandas as pd
from sqlalchemy import create_engine
from openpyxl import load_workbook

from export_trends import (
    DEFAULT_SQL_CONN,
    apply_intraday_cumulative,
    fetch_history,
    is_cumulative_trend_column,
    paste_into_trends,
)

# Report-wide comparison anchor (today / D-1 / D-7), set from traffic export in main().
_REPORT_BASE_DATE: date | None = None

_PS_UNC_OBJECT_FILTER = (
    "([Object Name] LIKE '%dc1_SAL_UNC01%' OR [Object Name] LIKE '%dc1_TMK_UNC01%'"
    " OR [Object Name] LIKE '%SAL_UNC01%' OR [Object Name] LIKE '%TMK_UNC01%')"
)

_GI_UDG_PEMB_FILTER = (
    "%PEMB_dc1_UDG01/Node Name:GroupType=WholeSystem, OMCAgentId=ACS, ServiceGroup=WholeSystem%"
)
_GI_UDG_UNG_FILTER = (
    "%UNG_dc1_UDG01/Node Name:GroupType=WholeSystem, OMCAgentId=ACS, ServiceGroup=WholeSystem%"
)


def _report_base_date_from_df(df: pd.DataFrame) -> date | None:
    if df is None or df.empty or "DATE_ID" not in df.columns:
        return None
    parsed = pd.to_datetime(df["DATE_ID"], errors="coerce").dt.date
    valid = [d for d in parsed.tolist() if pd.notna(d)]
    return max(valid) if valid else None


def _comparison_dates(base: date) -> list[date]:
    return [base - timedelta(days=7), base - timedelta(days=1), base]


def _sql_compare_dates_in(base: date | None = None) -> str:
    """SQL IN-list for today / yesterday / same day last week."""
    if base is None:
        return """
    CAST(GETDATE() AS DATE),
    CAST(DATEADD(DAY, -1, GETDATE()) AS DATE),
    CAST(DATEADD(DAY, -7, GETDATE()) AS DATE)"""
    d0, d1, d7 = base, base - timedelta(days=1), base - timedelta(days=7)
    return f"""
    CAST('{d0.isoformat()}' AS DATE),
    CAST('{d1.isoformat()}' AS DATE),
    CAST('{d7.isoformat()}' AS DATE)"""


def _build_ps_attach_query(base: date | None = None) -> str:
    compare_dates = _sql_compare_dates_in(base)
    return f"""
SELECT
    CONVERT(varchar(10), CAST(LTE.[Result Time] AS DATE), 101) AS DATE_ID,
    RIGHT('00' + CAST(DATEPART(HOUR, LTE.[Result Time]) AS varchar(2)), 2) + ':00' AS HOUR_ID,
    ROUND(AVG(CASE
        WHEN (TRY_CAST(A.[Gb mode GPRS attach request times] AS FLOAT)
              - TRY_CAST(A.[Gb mode attach reject(roaming not allowed in LA)] AS FLOAT)) > 0
        THEN (TRY_CAST(A.[Gb mode GPRS attach accept times] AS FLOAT) * 100.0) /
            (TRY_CAST(A.[Gb mode GPRS attach request times] AS FLOAT)
             - TRY_CAST(A.[Gb mode attach reject(roaming not allowed in LA)] AS FLOAT))
        ELSE 0 END), 3) AS Gb_Attach_SR,
    ROUND(AVG(CASE
        WHEN (TRY_CAST(D.[Iu mode GPRS attach request times] AS FLOAT)
              - TRY_CAST(D.[Iu mode GPRS attach reject(roaming not allowed in LA)] AS FLOAT)) > 0
        THEN (TRY_CAST(D.[Iu mode GPRS attach success times] AS FLOAT) * 100.0) /
            (TRY_CAST(D.[Iu mode GPRS attach request times] AS FLOAT)
             - TRY_CAST(D.[Iu mode GPRS attach reject(roaming not allowed in LA)] AS FLOAT))
        ELSE 0 END), 3) AS Iu_Attach_SR,
    ROUND(AVG(CASE
        WHEN (TRY_CAST(LTE.[Attach request Times] AS FLOAT)
              - TRY_CAST(LTE.[Attach fail Times(#13 Roaming not allowed)] AS FLOAT)) > 0
        THEN (TRY_CAST(LTE.[Attach success Times] AS FLOAT) * 100.0) /
            (TRY_CAST(LTE.[Attach request Times] AS FLOAT)
             - TRY_CAST(LTE.[Attach fail Times(#13 Roaming not allowed)] AS FLOAT))
        ELSE 0 END), 3) AS S1_Attach_SR,
    ROUND(AVG(100.0 * (
        TRY_CAST(NSA9.[Number of DCNR Access Successes During the Attach Procedure of an NSA UE in S1 Mode] AS FLOAT) +
        TRY_CAST(NSA9.[S1 mode NSA UE attach failure times (#15 No Suit Cells In TA)] AS FLOAT) +
        TRY_CAST(NSA9.[S1 mode NSA UE attach failure times (#17 Network failure)] AS FLOAT) +
        TRY_CAST(NSA9.[S1 mode NSA UE attach failure times (#19 ESM failure)] AS FLOAT) +
        TRY_CAST(NSA9.[S1 mode NSA UE attach failure times (#111 Protocol err, unspec)] AS FLOAT)
    ) / NULLIF(
        TRY_CAST(NSA9.[Number of DCNR Access Requests During the Attach Procedure of an NSA UE in S1 Mode] AS FLOAT) -
        TRY_CAST(NSA9.[S1 mode NSA UE attach failure times (#13 Roaming not allowed)] AS FLOAT), 0)), 3) AS Attach_5G_DCNR_SR,
    ROUND(AVG(CASE
        WHEN TRY_CAST(PDN.[PDN connect request Times] AS FLOAT) > 0
        THEN (TRY_CAST(PDN.[PDN connect success Times] AS FLOAT) * 100.0)
            / TRY_CAST(PDN.[PDN connect request Times] AS FLOAT)
        ELSE 0 END), 3) AS PDN_Connect_SR
FROM [PS_KPIS].[dbo].[117490518] LTE
LEFT JOIN [PS_KPIS].[dbo].[117496914] NSA9
    ON LTE.[Result Time] = NSA9.[Result Time] AND LTE.[Object Name] = NSA9.[Object Name]
LEFT JOIN [PS_KPIS].[dbo].[117490566] PDN
    ON LTE.[Result Time] = PDN.[Result Time] AND LTE.[Object Name] = PDN.[Object Name]
LEFT JOIN [PS_KPIS].[dbo].[117440572] D
    ON LTE.[Result Time] = D.[Result Time] AND LTE.[Object Name] = D.[Object Name]
LEFT JOIN [PS_KPIS].[dbo].[117440551] A
    ON LTE.[Result Time] = A.[Result Time] AND LTE.[Object Name] = A.[Object Name]
WHERE LTE.[Object Name] = 'Reliable'
  AND CAST(LTE.[Result Time] AS DATE) IN ({compare_dates})
GROUP BY
    CAST(LTE.[Result Time] AS DATE),
    DATEPART(HOUR, LTE.[Result Time])
ORDER BY CAST(LTE.[Result Time] AS DATE), DATEPART(HOUR, LTE.[Result Time])
"""


def _build_ps_max_attached_query(base: date | None = None, *, apply_unc_filter: bool = True) -> str:
    compare_dates = _sql_compare_dates_in(base)
    unc = _PS_UNC_OBJECT_FILTER if apply_unc_filter else "1=1"
    return f"""
WITH
Gb_Data AS (
    SELECT
        CAST([Result Time] AS DATE) AS D,
        DATEPART(HOUR, [Result Time]) AS H,
        SUM(TRY_CAST([Gb mode maximum attached users] AS FLOAT)) AS Gb_mode_maximum_attached_users_number
    FROM [PS_KPIS].[dbo].[117440556]
    WHERE {unc}
      AND CAST([Result Time] AS DATE) IN ({compare_dates})
    GROUP BY CAST([Result Time] AS DATE), DATEPART(HOUR, [Result Time])
),
Iu_Data AS (
    SELECT
        CAST([Result Time] AS DATE) AS D,
        DATEPART(HOUR, [Result Time]) AS H,
        SUM(TRY_CAST([Iu mode maximum attached users] AS FLOAT)) AS Iu_mode_maximum_attached_users_number
    FROM [PS_KPIS].[dbo].[117440578]
    WHERE {unc}
      AND CAST([Result Time] AS DATE) IN ({compare_dates})
    GROUP BY CAST([Result Time] AS DATE), DATEPART(HOUR, [Result Time])
),
S1_Data AS (
    SELECT
        CAST([Result Time] AS DATE) AS D,
        DATEPART(HOUR, [Result Time]) AS H,
        SUM(TRY_CAST([Maximum attached users] AS FLOAT)) AS S1_maximum_attached_users_number
    FROM [PS_KPIS].[dbo].[117490527]
    WHERE {unc}
      AND CAST([Result Time] AS DATE) IN ({compare_dates})
    GROUP BY CAST([Result Time] AS DATE), DATEPART(HOUR, [Result Time])
),
NSA_Data AS (
    SELECT
        CAST([Result Time] AS DATE) AS D,
        DATEPART(HOUR, [Result Time]) AS H,
        SUM(TRY_CAST([Number of UEs that support DCNR and subscribe to NR in the HSS] AS FLOAT))
            AS Number_of_UEs_that_support_DCNR_and_subscribe_to_NR_in_the_HSS_number
    FROM [PS_KPIS].[dbo].[117496914]
    WHERE {unc}
      AND CAST([Result Time] AS DATE) IN ({compare_dates})
    GROUP BY CAST([Result Time] AS DATE), DATEPART(HOUR, [Result Time])
),
All_Hours AS (
    SELECT D, H FROM Gb_Data
    UNION
    SELECT D, H FROM Iu_Data
    UNION
    SELECT D, H FROM S1_Data
    UNION
    SELECT D, H FROM NSA_Data
)
SELECT
    CONVERT(varchar(10), AH.D, 101) AS DATE_ID,
    RIGHT('00' + CAST(AH.H AS varchar(2)), 2) + ':00' AS HOUR_ID,
    G.Gb_mode_maximum_attached_users_number,
    I.Iu_mode_maximum_attached_users_number,
    S.S1_maximum_attached_users_number,
    N.Number_of_UEs_that_support_DCNR_and_subscribe_to_NR_in_the_HSS_number
FROM All_Hours AH
LEFT JOIN Gb_Data G ON AH.D = G.D AND AH.H = G.H
LEFT JOIN Iu_Data I ON AH.D = I.D AND AH.H = I.H
LEFT JOIN S1_Data S ON AH.D = S.D AND AH.H = S.H
LEFT JOIN NSA_Data N ON AH.D = N.D AND AH.H = N.H
ORDER BY AH.D, AH.H
"""


NETWORK_AVAILABILITY_HISTORY = """
SELECT
    CONVERT(varchar(10), CAST(DATE_ID AS DATE), 101) AS DATE_ID,
    RIGHT('00' + CAST(Hour_id AS varchar(2)), 2) + ':00' AS HOUR_ID,
    100 * (1 - (
        ISNULL(CAST(TDWNACC AS FLOAT),0)
      + ISNULL(CAST(pmCellDowntimeAuto_3G AS FLOAT),0)
      + ISNULL(CAST(pmcelldowntimeAuto_4G AS FLOAT),0)
      + ISNULL(CAST(pmCellDowntimeAuto_5G AS FLOAT),0)
    ) / NULLIF((
        ISNULL(CAST(TDWNSCAN AS FLOAT),0)
      + 3600 * (
          ISNULL(CAST(NOOFUTRANCELL AS FLOAT),0)
        + ISNULL(CAST(Eucells AS FLOAT),0)
        + ISNULL(CAST(NR_Cell_DU AS FLOAT),0)
      )
    ), 0)) AS Overall_Avail,
    100 * (1 - (ISNULL(CAST(TDWNACC AS FLOAT),0) / NULLIF(CAST(TDWNSCAN AS FLOAT),0))) AS [2G_Avail],
    100 * (1 - (ISNULL(CAST(pmCellDowntimeAuto_3G AS FLOAT),0) / NULLIF(3600 * ISNULL(CAST(NOOFUTRANCELL AS FLOAT),0),0))) AS [3G_Avail],
    100 * (1 - (ISNULL(CAST(pmcelldowntimeAuto_4G AS FLOAT),0) / NULLIF(3600 * ISNULL(CAST(Eucells AS FLOAT),0),0))) AS [4G_Avail],
    100 * (1 - (ISNULL(CAST(pmCellDowntimeAuto_5G AS FLOAT),0) / NULLIF(3600 * ISNULL(CAST(NR_Cell_DU AS FLOAT),0),0))) AS [5G_Avail]
FROM [GSM_KPI].[Axian_CTIO].[Network_Availability_Hrly]
WHERE CAST(DATE_ID AS DATE) IN (
    CAST(GETDATE() AS DATE),
    CAST(DATEADD(DAY, -1, GETDATE()) AS DATE),
    CAST(DATEADD(DAY, -7, GETDATE()) AS DATE),
    CAST(DATEADD(DAY, -8, GETDATE()) AS DATE)
)
ORDER BY CAST(DATE_ID AS DATE), CAST(Hour_id AS INT)
"""

NETWORK_SMS_HISTORY = """
SELECT
    CONVERT(varchar(10), CAST([Result Time] AS DATE), 101) AS DATE_ID,
    RIGHT('00' + CAST(DATEPART(HOUR, [Result Time]) AS varchar(2)), 2) + ':00' AS HOUR_ID,
    AVG(NULLIF(TRY_CAST([Success Rate of SMMO] AS FLOAT), 0)) AS Avg_SMMO
FROM [CS_KPIS].[dbo].[host03_pmresult_1912976124]
WHERE CAST([Result Time] AS DATE) IN (
    CAST(GETDATE() AS DATE),
    CAST(DATEADD(DAY, -1, GETDATE()) AS DATE),
    CAST(DATEADD(DAY, -7, GETDATE()) AS DATE),
    CAST(DATEADD(DAY, -8, GETDATE()) AS DATE)
)
GROUP BY
    CAST([Result Time] AS DATE),
    DATEPART(HOUR, [Result Time])
ORDER BY CAST([Result Time] AS DATE), DATEPART(HOUR, [Result Time])
"""

NETWORK_SMMO_ATTEMPTS_HISTORY = """
WITH HourlyData AS (
    SELECT
        DATEADD(HOUR, DATEDIFF(HOUR, 0, [Result Time]), 0) AS ResultHour,
        SUM(TRY_CAST([SMMO Attempts] AS BIGINT)) AS Total_SMMO_Attempts
    FROM [CS_KPIS].[dbo].[host03_pmresult_1912976124]
    WHERE ISNUMERIC([SMMO Attempts]) = 1
      AND CAST([Result Time] AS DATE) IN (
          CAST(GETDATE() AS DATE),
          CAST(DATEADD(DAY, -1, GETDATE()) AS DATE),
          CAST(DATEADD(DAY, -7, GETDATE()) AS DATE),
          CAST(DATEADD(DAY, -8, GETDATE()) AS DATE)
      )
    GROUP BY DATEADD(HOUR, DATEDIFF(HOUR, 0, [Result Time]), 0)
)
SELECT
    CONVERT(varchar(10), CAST(ResultHour AS DATE), 101) AS DATE_ID,
    RIGHT('00' + CAST(DATEPART(HOUR, ResultHour) AS varchar(2)), 2) + ':00' AS HOUR_ID,
    Total_SMMO_Attempts
FROM HourlyData
ORDER BY ResultHour
"""

NETWORK_INT_LUSR_HISTORY = """
SELECT
    CONVERT(varchar(10), CAST([Result Time] AS DATE), 101) AS DATE_ID,
    RIGHT('00' + CAST(DATEPART(HOUR, [Result Time]) AS varchar(2)), 2) + ':00' AS HOUR_ID,
    AVG(
        100.0 *
        TRY_CAST([Successful Location Updates During International Roaming] AS FLOAT) /
        NULLIF(TRY_CAST([Location Update Requests During International Roaming] AS FLOAT), 0)
    ) AS INT_LUSR
FROM [CS_KPIS].[dbo].[host03_pmresult_1912976114]
WHERE CAST([Result Time] AS DATE) IN (
    CAST(GETDATE() AS DATE),
    CAST(DATEADD(DAY, -1, GETDATE()) AS DATE),
    CAST(DATEADD(DAY, -7, GETDATE()) AS DATE),
    CAST(DATEADD(DAY, -8, GETDATE()) AS DATE)
)
GROUP BY
    CAST([Result Time] AS DATE),
    DATEPART(HOUR, [Result Time])
ORDER BY CAST([Result Time] AS DATE), DATEPART(HOUR, [Result Time])
"""

NETWORK_PSR_HISTORY = """
WITH HourlyData AS (
    SELECT
        DATEADD(HOUR, DATEDIFF(HOUR, 0, TRY_CAST([Result Time] AS DATETIME)), 0) AS ResultHour,
        ISNULL(SUM(
            TRY_CAST([Number of First Pagings to A Interface] AS BIGINT) +
            TRY_CAST([Number of First Pagings to Iu Interface] AS BIGINT) +
            TRY_CAST([Number of First Pagings to SGs Interface] AS BIGINT)
        ), 0) AS PAG_ATT,
        ISNULL(SUM(
            TRY_CAST([Number of First Paging Responses from A Interface] AS BIGINT) +
            TRY_CAST([Number of Repeated Paging Responses from A Interface] AS BIGINT) +
            TRY_CAST([Number of First Paging Responses from Iu Interface] AS BIGINT) +
            TRY_CAST([Number of Repeated Paging Responses from Iu Interface] AS BIGINT) +
            TRY_CAST([Number of First Paging Responses from SGs Interface] AS BIGINT) +
            TRY_CAST([Number of Second Paging Responses from SGs Interface] AS BIGINT) +
            TRY_CAST([Number of Third Paging Responses from SGs Interface] AS BIGINT)
        ), 0) AS PAG_SUCC
    FROM CS_KPIS.dbo.host03_pmresult_1912976119
    WHERE CAST(TRY_CAST([Result Time] AS DATETIME) AS DATE) IN (
        CAST(GETDATE() AS DATE),
        CAST(DATEADD(DAY, -1, GETDATE()) AS DATE),
        CAST(DATEADD(DAY, -7, GETDATE()) AS DATE),
        CAST(DATEADD(DAY, -8, GETDATE()) AS DATE)
    )
    GROUP BY DATEADD(HOUR, DATEDIFF(HOUR, 0, TRY_CAST([Result Time] AS DATETIME)), 0)
)
SELECT
    CONVERT(varchar(10), CAST(ResultHour AS DATE), 101) AS DATE_ID,
    RIGHT('00' + CAST(DATEPART(HOUR, ResultHour) AS varchar(2)), 2) + ':00' AS HOUR_ID,
    CASE
        WHEN PAG_ATT = 0 THEN NULL
        ELSE CAST(100.0 * PAG_SUCC / PAG_ATT AS DECIMAL(6,2))
    END AS PSR
FROM HourlyData
ORDER BY CAST(ResultHour AS DATE), DATEPART(HOUR, ResultHour)
"""

NETWORK_VLR_ATTACHED_HISTORY = """
SELECT
    CONVERT(varchar(10), CAST([Result Time] AS DATE), 101) AS DATE_ID,
    RIGHT('00' + CAST(DATEPART(HOUR, [Result Time]) AS varchar(2)), 2) + ':00' AS HOUR_ID,
    SUM(TRY_CAST([Number of IMSI Attached Subscribers in mAGCF] AS BIGINT)) AS VLR_Attached
FROM [CS_KPIS].[dbo].[host03_pmresult_1912976127]
WHERE CAST([Result Time] AS DATE) IN (
    CAST(GETDATE() AS DATE),
    CAST(DATEADD(DAY, -1, GETDATE()) AS DATE),
    CAST(DATEADD(DAY, -7, GETDATE()) AS DATE),
    CAST(DATEADD(DAY, -8, GETDATE()) AS DATE)
)
GROUP BY
    CAST([Result Time] AS DATE),
    DATEPART(HOUR, [Result Time])
ORDER BY
    CAST([Result Time] AS DATE),
    DATEPART(HOUR, [Result Time])
"""

NETWORK_CHAN_ASSIGN_2G_HISTORY = """
SELECT
    CONVERT(varchar(10), CAST([Result Time] AS DATE), 101) AS DATE_ID,
    RIGHT('00' + CAST(DATEPART(HOUR, [Result Time]) AS varchar(2)), 2) + ':00' AS HOUR_ID,
    CASE
        WHEN SUM(TRY_CAST([Traffic Channel Assignment Requests] AS FLOAT)) = 0
             OR SUM(TRY_CAST([Traffic Channel Assignment Requests] AS FLOAT)) IS NULL
        THEN NULL
        ELSE 100.0 * SUM(TRY_CAST([Successful Traffic Channel Assignments] AS FLOAT)) /
                     SUM(TRY_CAST([Traffic Channel Assignment Requests] AS FLOAT))
    END AS CHAN_ASSIGN_SR_2G
FROM [CS_KPIS].[dbo].[host03_pmresult_1912976120]
WHERE CAST([Result Time] AS DATE) IN (
    CAST(GETDATE() AS DATE),
    CAST(DATEADD(DAY, -1, GETDATE()) AS DATE),
    CAST(DATEADD(DAY, -7, GETDATE()) AS DATE),
    CAST(DATEADD(DAY, -8, GETDATE()) AS DATE)
)
GROUP BY
    CAST([Result Time] AS DATE),
    DATEPART(HOUR, [Result Time])
ORDER BY
    CAST([Result Time] AS DATE),
    DATEPART(HOUR, [Result Time])
"""

NETWORK_CHAN_ASSIGN_3G_HISTORY = """
SELECT
    CONVERT(varchar(10), CAST([Result Time] AS DATE), 101) AS DATE_ID,
    RIGHT('00' + CAST(DATEPART(HOUR, [Result Time]) AS varchar(2)), 2) + ':00' AS HOUR_ID,
    CASE
        WHEN SUM(TRY_CAST([Traffic Channel Assignment Requests] AS FLOAT)) = 0
             OR SUM(TRY_CAST([Traffic Channel Assignment Requests] AS FLOAT)) IS NULL
        THEN NULL
        ELSE 100.0 * SUM(TRY_CAST([Successful Traffic Channel Assignments] AS FLOAT)) /
                     SUM(TRY_CAST([Traffic Channel Assignment Requests] AS FLOAT))
    END AS CHAN_ASSIGN_SR_3G
FROM [CS_KPIS].[dbo].[host03_pmresult_1912976122]
WHERE CAST([Result Time] AS DATE) IN (
    CAST(GETDATE() AS DATE),
    CAST(DATEADD(DAY, -1, GETDATE()) AS DATE),
    CAST(DATEADD(DAY, -7, GETDATE()) AS DATE),
    CAST(DATEADD(DAY, -8, GETDATE()) AS DATE)
)
GROUP BY
    CAST([Result Time] AS DATE),
    DATEPART(HOUR, [Result Time])
ORDER BY
    CAST([Result Time] AS DATE),
    DATEPART(HOUR, [Result Time])
"""

NETWORK_CORE_TRAFFIC_HISTORY = """
SELECT
    CONVERT(varchar(10), CAST([Result Time] AS DATE), 101) AS DATE_ID,
    RIGHT('00' + CAST(DATEPART(HOUR, [Result Time]) AS VARCHAR(2)), 2) + ':00' AS HOUR_ID,
    SUM(TRY_CAST([Seizure Traffic] AS FLOAT)) / 1000.0 AS CORE_TRAFFIC
FROM [CS_KPIS].[dbo].[host03_pmresult_1912976075]
WHERE CAST([Result Time] AS DATE) IN (
    CAST(GETDATE() AS DATE),
    CAST(DATEADD(DAY, -1, GETDATE()) AS DATE),
    CAST(DATEADD(DAY, -7, GETDATE()) AS DATE),
    CAST(DATEADD(DAY, -8, GETDATE()) AS DATE)
)
GROUP BY
    CAST([Result Time] AS DATE),
    DATEPART(HOUR, [Result Time])
ORDER BY
    CAST([Result Time] AS DATE),
    DATEPART(HOUR, [Result Time])
"""

NETWORK_LUSR_HISTORY = """
SET NOCOUNT ON;
DECLARE @FromDate date = DATEADD(day, -30, CAST(GETDATE() AS date));

WITH LusrData AS (
    SELECT
        CAST([Result Time] AS date) AS [Date],
        DATEPART(HOUR, [Result Time]) AS [Hour],
        TRY_CAST([Location Update Requests in the mAGCF] AS float) AS ATT,
        TRY_CAST([Successful Location Updates in the mAGCF] AS float) AS SUCC
    FROM [CS_KPIS].[dbo].[host03_pmresult_1912976114]
    WHERE TRY_CAST([Result Time] AS date) >= @FromDate
)
SELECT
    CONVERT(varchar(10), [Date], 101) AS DATE_ID,
    RIGHT('00' + CAST([Hour] AS varchar(2)), 2) + ':00' AS HOUR_ID,
    CASE
        WHEN SUM(ATT) > 0 THEN (SUM(SUCC) / SUM(ATT)) * 100.0
        ELSE 0
    END AS LUSR
FROM LusrData
GROUP BY [Date], [Hour]
ORDER BY [Date] DESC, [Hour] DESC
"""

# PS Maximum PDP/Bearer KPIs (Gb / Iu / S1 / NSA) by hour.
NETWORK_PS_MAX_PDP_HISTORY = """
WITH
Iu_Data AS (
    SELECT
        CAST([Result Time] AS DATE) AS D,
        DATEPART(HOUR, [Result Time]) AS H,
        SUM(TRY_CAST([Iu mode maximum active PDP context] AS FLOAT)) AS Iu_Max_PDP
    FROM [PS_KPIS].[dbo].[117440606]
    WHERE CAST([Result Time] AS DATE) IN (
        CAST(GETDATE() AS DATE),
        CAST(DATEADD(DAY, -1, GETDATE()) AS DATE),
        CAST(DATEADD(DAY, -7, GETDATE()) AS DATE)
    )
    GROUP BY CAST([Result Time] AS DATE), DATEPART(HOUR, [Result Time])
),
Gb_Data AS (
    SELECT
        CAST([Result Time] AS DATE) AS D,
        DATEPART(HOUR, [Result Time]) AS H,
        SUM(TRY_CAST([Gb mode maximum act PDP context] AS FLOAT)) AS Gb_Max_PDP
    FROM [PS_KPIS].[dbo].[117440595]
    WHERE CAST([Result Time] AS DATE) IN (
        CAST(GETDATE() AS DATE),
        CAST(DATEADD(DAY, -1, GETDATE()) AS DATE),
        CAST(DATEADD(DAY, -7, GETDATE()) AS DATE)
    )
    GROUP BY CAST([Result Time] AS DATE), DATEPART(HOUR, [Result Time])
),
S1_Data AS (
    SELECT
        CAST([Result Time] AS DATE) AS D,
        DATEPART(HOUR, [Result Time]) AS H,
        SUM(
            ISNULL(TRY_CAST([Maximum dedicated bearer number] AS FLOAT), 0) +
            ISNULL(TRY_CAST([Maximum PDN connection number] AS FLOAT), 0)
        ) AS Max_S1_Bearers
    FROM [PS_KPIS].[dbo].[117490568]
    WHERE CAST([Result Time] AS DATE) IN (
        CAST(GETDATE() AS DATE),
        CAST(DATEADD(DAY, -1, GETDATE()) AS DATE),
        CAST(DATEADD(DAY, -7, GETDATE()) AS DATE)
    )
    GROUP BY CAST([Result Time] AS DATE), DATEPART(HOUR, [Result Time])
),
NSA_Data AS (
    SELECT
        CAST([Result Time] AS DATE) AS D,
        DATEPART(HOUR, [Result Time]) AS H,
        SUM(TRY_CAST([Maximum Number of Bearers Activated for NSA UEs in S1 Mode] AS FLOAT)) AS Max_NSA_Bearers
    FROM [PS_KPIS].[dbo].[117496914]
    WHERE CAST([Result Time] AS DATE) IN (
        CAST(GETDATE() AS DATE),
        CAST(DATEADD(DAY, -1, GETDATE()) AS DATE),
        CAST(DATEADD(DAY, -7, GETDATE()) AS DATE)
    )
    GROUP BY CAST([Result Time] AS DATE), DATEPART(HOUR, [Result Time])
)
SELECT
    CONVERT(varchar(10), S.D, 101) AS DATE_ID,
    RIGHT('00' + CAST(S.H AS varchar(2)), 2) + ':00' AS HOUR_ID,
    CAST(ROUND(G.Gb_Max_PDP, 0) AS BIGINT) AS Gb_mode_maximum_act_PDP_context_number,
    CAST(ROUND(I.Iu_Max_PDP, 0) AS BIGINT) AS Iu_mode_maximum_active_PDP_context_number,
    CAST(ROUND(S.Max_S1_Bearers, 0) AS BIGINT) AS S1_Maximum_bearer_number_times,
    CAST(ROUND(N.Max_NSA_Bearers, 0) AS BIGINT) AS Maximum_Number_of_Bearers_Activated_for_NSA_UEs_in_S1_Mode_number
FROM S1_Data S
LEFT JOIN Iu_Data I ON S.D = I.D AND S.H = I.H
LEFT JOIN Gb_Data G ON S.D = G.D AND S.H = G.H
LEFT JOIN NSA_Data N ON S.D = N.D AND S.H = N.H
ORDER BY S.D, S.H
"""

# GI Throughput (hourly). Source: PS_KPIS.1914306760 — total, Mainland, Zanzibar (UDG node split).
_GI_THROUGHPUT_CLEANED_MAINLAND = f"""
    SELECT
        [Result Time] AS rt,
        TRY_CONVERT(decimal(20,6),
            REPLACE(REPLACE(REPLACE([User plane peak Throughput], ',', ''), ' ', ''), CHAR(160), '')
        ) AS peak_kbps
    FROM [PS_KPIS].[dbo].[1914306760]
    WHERE NOT (
        [Object Name] LIKE '{_GI_UDG_PEMB_FILTER}'
        OR [Object Name] LIKE '{_GI_UDG_UNG_FILTER}'
    )
"""

_GI_THROUGHPUT_HOURLY_SELECT = """
;WITH cleaned AS
(
{cleaned_cte}
),
half_hour AS
(
    SELECT
        DATEADD(MINUTE, (DATEDIFF(MINUTE, 0, rt) / 30) * 30, 0) AS hh_dt,
        SUM(peak_kbps) AS sum_peak_kbps
    FROM cleaned
    WHERE peak_kbps IS NOT NULL
    GROUP BY DATEADD(MINUTE, (DATEDIFF(MINUTE, 0, rt) / 30) * 30, 0)
),
hour_avg AS
(
    SELECT
        DATEADD(HOUR, DATEDIFF(HOUR, 0, hh_dt), 0) AS hour_dt,
        AVG(sum_peak_kbps) AS avg_peak_kbps
    FROM half_hour
    GROUP BY DATEADD(HOUR, DATEDIFF(HOUR, 0, hh_dt), 0)
)
SELECT
    CONVERT(varchar(10), CONVERT(date, hour_dt), 101) AS DATE_ID,
    RIGHT('00' + CAST(DATEPART(HOUR, hour_dt) AS varchar(2)), 2) + ':00' AS HOUR_ID,
    CAST(avg_peak_kbps * 8.0 / (1024.0 * 1024.0) AS decimal(18,3)) AS {value_col}
FROM hour_avg
WHERE {date_where}
ORDER BY hour_dt
"""


def _build_gi_throughput_query(
    cleaned_cte: str,
    value_col: str,
    base: date | None = None,
    *,
    wide_fetch: bool = False,
) -> str:
    if wide_fetch:
        if base is not None:
            date_where = (
                f"CONVERT(date, hour_dt) >= DATEADD(day, -30, CAST('{base.isoformat()}' AS DATE)) "
                f"AND CONVERT(date, hour_dt) <= CAST('{base.isoformat()}' AS DATE)"
            )
        else:
            date_where = "CONVERT(date, hour_dt) >= DATEADD(day, -30, CAST(GETDATE() AS date))"
    else:
        date_where = f"CONVERT(date, hour_dt) IN ({_sql_compare_dates_in(base)})"
    return _GI_THROUGHPUT_HOURLY_SELECT.format(
        cleaned_cte=cleaned_cte,
        value_col=value_col,
        date_where=date_where,
    )


_GI_ALL_NODES_CTE = """
    SELECT
        [Result Time] AS rt,
        TRY_CONVERT(decimal(20,6),
            REPLACE(REPLACE(REPLACE([User plane peak Throughput], ',', ''), ' ', ''), CHAR(160), '')
        ) AS peak_kbps
    FROM [PS_KPIS].[dbo].[1914306760]
""".strip()


def _build_zanzibar_gi_throughput_query(base: date | None = None) -> str:
    date_anchor = (
        f"CAST('{base.isoformat()}' AS date)" if base is not None else "CAST(GETDATE() AS date)"
    )
    return f"""
;WITH cleaned AS
(
    SELECT
        [Result Time] AS rt,
        TRY_CONVERT(decimal(20,6),
            REPLACE(
                REPLACE(
                    REPLACE([User plane peak Throughput], ',', ''),
                ' ', ''),
            CHAR(160), '')
        ) AS peak_kbps
    FROM [PS_KPIS].[dbo].[1914306760]
    WHERE
        (
            [Object Name] LIKE '%PEMB_dc1_UDG01/Node Name:GroupType=WholeSystem, OMCAgentId=ACS, ServiceGroup=WholeSystem%'
            OR
            [Object Name] LIKE '%UNG_dc1_UDG01/Node Name:GroupType=WholeSystem, OMCAgentId=ACS, ServiceGroup=WholeSystem%'
        )
),
half_hour AS
(
    SELECT
        DATEADD(MINUTE, (DATEDIFF(MINUTE, 0, rt) / 30) * 30, 0) AS hh_dt,
        SUM(peak_kbps) AS sum_peak_kbps
    FROM cleaned
    WHERE peak_kbps IS NOT NULL
    GROUP BY DATEADD(MINUTE, (DATEDIFF(MINUTE, 0, rt) / 30) * 30, 0)
),
hour_avg AS
(
    SELECT
        DATEADD(HOUR, DATEDIFF(HOUR, 0, hh_dt), 0) AS hour_dt,
        AVG(sum_peak_kbps) AS avg_peak_kbps
    FROM half_hour
    GROUP BY DATEADD(HOUR, DATEDIFF(HOUR, 0, hh_dt), 0)
)
SELECT
    CONVERT(varchar(10), CONVERT(date, hour_dt), 101) AS DATE_ID,
    RIGHT('00' + CAST(DATEPART(HOUR, hour_dt) AS varchar(2)), 2) + ':00' AS HOUR_ID,
    CAST(avg_peak_kbps * 8.0 / (1024.0 * 1024.0) AS decimal(18,3)) AS Zanzibar_Gi_Throughput
FROM hour_avg
WHERE CONVERT(date, hour_dt) >= DATEADD(day, -30, {date_anchor})
ORDER BY hour_dt
"""


_ZANZIBAR_GI_PM_DIAG = """
SELECT
    MAX(CAST([Result Time] AS DATE)) AS max_dt,
    MIN(CAST([Result Time] AS DATE)) AS min_dt,
    COUNT(*) AS row_cnt
FROM [PS_KPIS].[dbo].[1914306760]
WHERE
    [Object Name] LIKE '%PEMB_dc1_UDG01/Node Name:GroupType=WholeSystem, OMCAgentId=ACS, ServiceGroup=WholeSystem%'
    OR [Object Name] LIKE '%UNG_dc1_UDG01/Node Name:GroupType=WholeSystem, OMCAgentId=ACS, ServiceGroup=WholeSystem%'
"""


def _log_zanzibar_gi_diagnostics(df: pd.DataFrame, base: date | None) -> None:
    expected = _comparison_dates(base) if base else []
    print(f"Zanzibar Gi expected comparison dates: {expected}")
    if df.empty:
        print("Zanzibar Gi: SQL returned 0 hourly rows in the last 30 days.")
        return
    parsed = pd.to_datetime(df["DATE_ID"], errors="coerce").dt.date
    dates = sorted({d for d in parsed.tolist() if pd.notna(d)})
    if not dates:
        print("Zanzibar Gi: rows returned but DATE_ID could not be parsed.")
        return
    overlap = [d for d in expected if d in set(dates)]
    print(
        f"Zanzibar Gi SQL rows: {len(df)} | DB dates: {dates[0]} .. {dates[-1]} ({len(dates)} days)"
    )
    if overlap:
        print(f"Zanzibar Gi dates matching report window: {overlap}")
    else:
        print(
            f"Zanzibar Gi: no rows for report dates {expected}. "
            f"Latest Zanzibar UDG PM in SQL is {dates[-1]}."
        )


# VoLTE Session Completion Success Rate (%) by hour.
NETWORK_VOLTE_SESSION_COMPLETION_HISTORY = """
SELECT
    CONVERT(varchar(10), CAST(TRY_CAST([Result Time] AS DATETIME) AS DATE), 101) AS DATE_ID,
    RIGHT('00' + CAST(DATEPART(HOUR, TRY_CAST([Result Time] AS DATETIME)) AS varchar(2)), 2) + ':00' AS HOUR_ID,
    AVG(TRY_CAST([ABCF Session Completion Rate] AS FLOAT)) AS Volte_Session_Completion_Success_Rate
FROM [CS_KPIS].[dbo].[host03_pmresult_1912975859]
WHERE [Result Time] IS NOT NULL
GROUP BY
    CAST(TRY_CAST([Result Time] AS DATETIME) AS DATE),
    DATEPART(HOUR, TRY_CAST([Result Time] AS DATETIME))
ORDER BY
    CAST(TRY_CAST([Result Time] AS DATETIME) AS DATE) DESC,
    DATEPART(HOUR, TRY_CAST([Result Time] AS DATETIME)) DESC
"""

# ABCF registration success rates by hour.
NETWORK_ABCF_REGISTRATION_HISTORY = """
SELECT
    CONVERT(varchar(10), CAST(TRY_CAST(Reg.[Result Time] AS DATETIME) AS DATE), 101) AS DATE_ID,
    RIGHT('00' + CAST(DATEPART(HOUR, TRY_CAST(Reg.[Result Time] AS DATETIME)) AS varchar(2)), 2) + ':00' AS HOUR_ID,
    ROUND(AVG(TRY_CAST(Reg.[Rate of ABCF Successful Re-registrations] AS FLOAT)), 3) AS Rate_of_ABCF_Successful_Re_registrations,
    ROUND(AVG(TRY_CAST(Reg.[Rate of ABCF Successful Initial Registrations] AS FLOAT)), 3) AS Rate_of_ABCF_Successful_Initial_Registrations
FROM [CS_KPIS].[dbo].[host03_pmresult_1912975838] Reg
LEFT JOIN [CS_KPIS].[dbo].[host03_pmresult_1912975859] Sess
    ON Reg.[Result Time] = Sess.[Result Time]
    AND Reg.[Object Name] = Sess.[Object Name]
WHERE Reg.[Result Time] IS NOT NULL
GROUP BY
    CAST(TRY_CAST(Reg.[Result Time] AS DATETIME) AS DATE),
    DATEPART(HOUR, TRY_CAST(Reg.[Result Time] AS DATETIME))
ORDER BY
    CAST(TRY_CAST(Reg.[Result Time] AS DATETIME) AS DATE) DESC,
    DATEPART(HOUR, TRY_CAST(Reg.[Result Time] AS DATETIME)) DESC
"""

# ATS VoLTE Registered Subscribers (network total per snapshot, then hourly average).
NETWORK_ATS_VOLTE_REGISTERED_SUBSCRIBERS_HISTORY = """
WITH NetworkTotalPerSnapshot AS (
    SELECT
        TRY_CAST([Result Time] AS DATETIME) AS Exact_Time,
        SUM(TRY_CAST([Number of ATS VoLTE Registered Subscribers] AS FLOAT)) AS Total_Subscribers
    FROM [CS_KPIS].[dbo].[host03_pmresult_477106084]
    WHERE [Result Time] IS NOT NULL
    GROUP BY [Result Time]
),
HourAvg AS (
    SELECT
        DATEADD(HOUR, DATEDIFF(HOUR, 0, Exact_Time), 0) AS Hour_DT,
        AVG(Total_Subscribers) AS Avg_Total_Subscribers
    FROM NetworkTotalPerSnapshot
    GROUP BY DATEADD(HOUR, DATEDIFF(HOUR, 0, Exact_Time), 0)
)
SELECT
    CONVERT(varchar(10), CAST(Hour_DT AS DATE), 101) AS DATE_ID,
    RIGHT('00' + CAST(DATEPART(HOUR, Hour_DT) AS varchar(2)), 2) + ':00' AS HOUR_ID,
    ROUND(Avg_Total_Subscribers, 3) AS Sum_of_Number_of_ATS_VoLTE_Registered_Subscribers_times
FROM HourAvg
ORDER BY
    Hour_DT ASC
"""

# VoLTE Call Drops (%) by hour.
NETWORK_VOLTE_CALL_DROPS_HISTORY = """
SELECT
    CONVERT(varchar(10), CAST(TRY_CAST([Result Time] AS DATETIME) AS DATE), 101) AS DATE_ID,
    RIGHT('00' + CAST(DATEPART(HOUR, TRY_CAST([Result Time] AS DATETIME)) AS varchar(2)), 2) + ':00' AS HOUR_ID,
    ROUND(
        100 * SUM(
            TRY_CAST([Number of ABCF MT Session Interruptions] AS FLOAT) +
            TRY_CAST([Number of ABCF MO Session Interruptions] AS FLOAT) +
            TRY_CAST([Number of A-BCF MO-Side Session Interruptions Triggered by Wireless Network] AS FLOAT) +
            TRY_CAST([Number of A-BCF MT-Side Session Interruptions Triggered by Wireless Network] AS FLOAT)
        ) / NULLIF(SUM(TRY_CAST([Number of ABCF Answered Sessions] AS FLOAT)), 0),
    3) AS VoLTE_Call_Drops_Percent
FROM [CS_KPIS].[dbo].[host03_pmresult_1912975859]
WHERE [Result Time] IS NOT NULL
GROUP BY
    CAST(TRY_CAST([Result Time] AS DATETIME) AS DATE),
    DATEPART(HOUR, TRY_CAST([Result Time] AS DATETIME))
ORDER BY
    CAST(TRY_CAST([Result Time] AS DATETIME) AS DATE) DESC,
    DATEPART(HOUR, TRY_CAST([Result Time] AS DATETIME)) DESC
"""

# Total Traffic of ABCF Connected Sessions by hour.
NETWORK_ABCF_TOTAL_TRAFFIC_HISTORY = """
SELECT
    CONVERT(varchar(10), CAST(dt.DateTime AS DATE), 101) AS DATE_ID,
    RIGHT('00' + CAST(DATEPART(HOUR, dt.DateTime) AS varchar(2)), 2) + ':00' AS HOUR_ID,
    SUM(TRY_CONVERT(FLOAT, dt.[Total Traffic of ABCF Connected Sessions])) AS Total_Traffic
FROM (
    SELECT
        TRY_CONVERT(DATETIME, [Result Time]) AS DateTime,
        [Total Traffic of ABCF Connected Sessions]
    FROM [CS_KPIS].[dbo].[host03_pmresult_1912975859]
) dt
GROUP BY
    CAST(dt.DateTime AS DATE),
    DATEPART(HOUR, dt.DateTime)
ORDER BY
    CAST(dt.DateTime AS DATE) ASC,
    DATEPART(HOUR, dt.DateTime) ASC
"""


def _fetch_by_query(sql_conn: str, query_sql: str) -> pd.DataFrame:
    params = urllib.parse.quote_plus(sql_conn)
    engine = create_engine(f"mssql+pyodbc:///?odbc_connect={params}", fast_executemany=True)
    with engine.connect() as conn:
        return pd.read_sql(query_sql, conn)


def _paste_availability_d43(workbook_path: str, sheet_name: str, df: pd.DataFrame):
    wb = load_workbook(workbook_path, keep_vba=workbook_path.lower().endswith(".xlsm"))
    ws = wb[sheet_name]

    # hour headers on row 2, cols E:AB (00:00..23:00)
    hour_to_col = {}
    for c in range(5, ws.max_column + 1):
        v = str(ws.cell(row=2, column=c).value or "").strip()
        if not v:
            break
        hour_to_col[v] = c

    df2 = df.copy()
    df2["DATE_ID"] = pd.to_datetime(df2["DATE_ID"], errors="coerce").dt.date
    base = max([d for d in df2["DATE_ID"].tolist() if pd.notna(d)], default=None)
    if base is None:
        wb.save(workbook_path)
        return 0
    expected = [base - pd.Timedelta(days=7), base - pd.Timedelta(days=1), base]
    expected = [d.date() if hasattr(d, "date") else d for d in expected]
    date_idx = {d: i for i, d in enumerate(expected)}

    kpis = ["Overall_Avail", "2G_Avail", "3G_Avail", "4G_Avail", "5G_Avail"]
    start_row = 43
    stride = 5
    date_col = 4
    kpi_col = 3

    # scaffold labels + dates
    for i, k in enumerate(kpis):
        r0 = start_row + i * stride
        ws.cell(row=r0, column=kpi_col).value = k
        for j, d in enumerate(expected):
            ws.cell(row=r0 + j, column=date_col).value = d
        ws.cell(row=r0 + 3, column=date_col).value = None
        for _c in hour_to_col.values():
            ws.cell(row=r0 + 3, column=_c).value = None

    written = 0
    for _, row in df2.iterrows():
        d = row["DATE_ID"]
        h = str(row["HOUR_ID"]).zfill(5)
        if d not in date_idx or h not in hour_to_col:
            continue
        off = date_idx[d]
        for i, k in enumerate(kpis):
            v = row[k]
            ws.cell(row=start_row + i * stride + off, column=hour_to_col[h]).value = None if pd.isna(v) else float(v)
            written += 1

    wb.save(workbook_path)
    return written


def _paste_sms_d103(workbook_path: str, sheet_name: str, df: pd.DataFrame):
    wb = load_workbook(workbook_path, keep_vba=workbook_path.lower().endswith(".xlsm"))
    ws = wb[sheet_name]

    # hour headers on row 2, cols E:...
    hour_to_col = {}
    for c in range(5, ws.max_column + 1):
        v = str(ws.cell(row=2, column=c).value or "").strip()
        if not v:
            break
        hour_to_col[v] = c

    df2 = df.copy()
    df2["DATE_ID"] = pd.to_datetime(df2["DATE_ID"], errors="coerce").dt.date
    df2 = apply_intraday_cumulative(df2, ["Avg_SMMO"])
    base = max([d for d in df2["DATE_ID"].tolist() if pd.notna(d)], default=None)
    if base is None:
        wb.save(workbook_path)
        return 0

    expected = [base - pd.Timedelta(days=7), base - pd.Timedelta(days=1), base]
    expected = [d.date() if hasattr(d, "date") else d for d in expected]
    date_idx = {d: i for i, d in enumerate(expected)}

    # SMS block starts at D103
    start_row = 103
    date_col = 4
    kpi_col = 3
    kpi_label = "Avg_SMMO"

    ws.cell(row=start_row, column=kpi_col).value = kpi_label
    for j, d in enumerate(expected):
        ws.cell(row=start_row + j, column=date_col).value = d
    ws.cell(row=start_row + 3, column=date_col).value = None
    for _c in hour_to_col.values():
        ws.cell(row=start_row + 3, column=_c).value = None

    written = 0
    for _, row in df2.iterrows():
        d = row["DATE_ID"]
        h = str(row["HOUR_ID"]).zfill(5)
        if d not in date_idx or h not in hour_to_col:
            continue
        off = date_idx[d]
        v = row["Avg_SMMO"]
        ws.cell(row=start_row + off, column=hour_to_col[h]).value = None if pd.isna(v) else float(v)
        written += 1

    wb.save(workbook_path)
    return written


def _paste_smmo_attempts_d108(workbook_path: str, sheet_name: str, df: pd.DataFrame):
    wb = load_workbook(workbook_path, keep_vba=workbook_path.lower().endswith(".xlsm"))
    ws = wb[sheet_name]

    hour_to_col = {}
    for c in range(5, ws.max_column + 1):
        v = str(ws.cell(row=2, column=c).value or "").strip()
        if not v:
            break
        hour_to_col[v] = c

    df2 = df.copy()
    df2["DATE_ID"] = pd.to_datetime(df2["DATE_ID"], errors="coerce").dt.date
    df2 = apply_intraday_cumulative(df2, ["Total_SMMO_Attempts"])
    base = max([d for d in df2["DATE_ID"].tolist() if pd.notna(d)], default=None)
    if base is None:
        wb.save(workbook_path)
        return 0

    expected = [base - pd.Timedelta(days=7), base - pd.Timedelta(days=1), base]
    expected = [d.date() if hasattr(d, "date") else d for d in expected]
    date_idx = {d: i for i, d in enumerate(expected)}

    start_row = 108  # D108
    date_col = 4
    kpi_col = 3
    ws.cell(row=start_row, column=kpi_col).value = "SMMO_Attempts"
    for j, d in enumerate(expected):
        ws.cell(row=start_row + j, column=date_col).value = d
    ws.cell(row=start_row + 3, column=date_col).value = None
    for _c in hour_to_col.values():
        ws.cell(row=start_row + 3, column=_c).value = None

    written = 0
    for _, row in df2.iterrows():
        d = row["DATE_ID"]
        h = str(row["HOUR_ID"]).zfill(5)
        if d not in date_idx or h not in hour_to_col:
            continue
        off = date_idx[d]
        v = row["Total_SMMO_Attempts"]
        ws.cell(row=start_row + off, column=hour_to_col[h]).value = None if pd.isna(v) else float(v)
        written += 1

    wb.save(workbook_path)
    return written


def _paste_int_lusr_d93(workbook_path: str, sheet_name: str, df: pd.DataFrame):
    wb = load_workbook(workbook_path, keep_vba=workbook_path.lower().endswith(".xlsm"))
    ws = wb[sheet_name]

    # hour headers on row 2, cols E:...
    hour_to_col = {}
    for c in range(5, ws.max_column + 1):
        v = str(ws.cell(row=2, column=c).value or "").strip()
        if not v:
            break
        hour_to_col[v] = c

    df2 = df.copy()
    df2["DATE_ID"] = pd.to_datetime(df2["DATE_ID"], errors="coerce").dt.date
    base = max([d for d in df2["DATE_ID"].tolist() if pd.notna(d)], default=None)
    if base is None:
        wb.save(workbook_path)
        return 0

    expected = [base - pd.Timedelta(days=7), base - pd.Timedelta(days=1), base]
    expected = [d.date() if hasattr(d, "date") else d for d in expected]
    date_idx = {d: i for i, d in enumerate(expected)}

    # INT_LUSR block starts at D93
    start_row = 93
    date_col = 4
    kpi_col = 3
    ws.cell(row=start_row, column=kpi_col).value = "INT_LUSR"
    for j, d in enumerate(expected):
        ws.cell(row=start_row + j, column=date_col).value = d
    ws.cell(row=start_row + 3, column=date_col).value = None
    for _c in hour_to_col.values():
        ws.cell(row=start_row + 3, column=_c).value = None

    written = 0
    for _, row in df2.iterrows():
        d = row["DATE_ID"]
        h = str(row["HOUR_ID"]).zfill(5)
        if d not in date_idx or h not in hour_to_col:
            continue
        off = date_idx[d]
        v = row["INT_LUSR"]
        ws.cell(row=start_row + off, column=hour_to_col[h]).value = None if pd.isna(v) else float(v)
        written += 1

    wb.save(workbook_path)
    return written


def _paste_psr_d83(workbook_path: str, sheet_name: str, df: pd.DataFrame):
    wb = load_workbook(workbook_path, keep_vba=workbook_path.lower().endswith(".xlsm"))
    ws = wb[sheet_name]

    hour_to_col = {}
    for c in range(5, ws.max_column + 1):
        v = str(ws.cell(row=2, column=c).value or "").strip()
        if not v:
            break
        hour_to_col[v] = c

    df2 = df.copy()
    df2["DATE_ID"] = pd.to_datetime(df2["DATE_ID"], errors="coerce").dt.date
    base = max([d for d in df2["DATE_ID"].tolist() if pd.notna(d)], default=None)
    if base is None:
        wb.save(workbook_path)
        return 0

    expected = [base - pd.Timedelta(days=7), base - pd.Timedelta(days=1), base]
    expected = [d.date() if hasattr(d, "date") else d for d in expected]
    date_idx = {d: i for i, d in enumerate(expected)}

    start_row = 83  # D83
    date_col = 4
    kpi_col = 3
    ws.cell(row=start_row, column=kpi_col).value = "PSR"
    for j, d in enumerate(expected):
        ws.cell(row=start_row + j, column=date_col).value = d
    ws.cell(row=start_row + 3, column=date_col).value = None
    for _c in hour_to_col.values():
        ws.cell(row=start_row + 3, column=_c).value = None

    written = 0
    for _, row in df2.iterrows():
        d = row["DATE_ID"]
        h = str(row["HOUR_ID"]).zfill(5)
        if d not in date_idx or h not in hour_to_col:
            continue
        off = date_idx[d]
        v = row["PSR"]
        ws.cell(row=start_row + off, column=hour_to_col[h]).value = None if pd.isna(v) else float(v)
        written += 1

    wb.save(workbook_path)
    return written


def _paste_vlr_attached_d88(workbook_path: str, sheet_name: str, df: pd.DataFrame):
    wb = load_workbook(workbook_path, keep_vba=workbook_path.lower().endswith(".xlsm"))
    ws = wb[sheet_name]

    hour_to_col = {}
    for c in range(5, ws.max_column + 1):
        v = str(ws.cell(row=2, column=c).value or "").strip()
        if not v:
            break
        hour_to_col[v] = c

    df2 = df.copy()
    df2["DATE_ID"] = pd.to_datetime(df2["DATE_ID"], errors="coerce").dt.date
    base = max([d for d in df2["DATE_ID"].tolist() if pd.notna(d)], default=None)
    if base is None:
        wb.save(workbook_path)
        return 0

    expected = [base - pd.Timedelta(days=7), base - pd.Timedelta(days=1), base]
    expected = [d.date() if hasattr(d, "date") else d for d in expected]
    date_idx = {d: i for i, d in enumerate(expected)}

    start_row = 88  # D88
    date_col = 4
    kpi_col = 3
    ws.cell(row=start_row, column=kpi_col).value = "VLR_Attached"
    for j, d in enumerate(expected):
        ws.cell(row=start_row + j, column=date_col).value = d
    ws.cell(row=start_row + 3, column=date_col).value = None
    for _c in hour_to_col.values():
        ws.cell(row=start_row + 3, column=_c).value = None

    written = 0
    for _, row in df2.iterrows():
        d = row["DATE_ID"]
        h = str(row["HOUR_ID"]).zfill(5)
        if d not in date_idx or h not in hour_to_col:
            continue
        off = date_idx[d]
        v = row["VLR_Attached"]
        ws.cell(row=start_row + off, column=hour_to_col[h]).value = None if pd.isna(v) else float(v)
        written += 1

    wb.save(workbook_path)
    return written


def _paste_chan_assign_2g_d78(workbook_path: str, sheet_name: str, df: pd.DataFrame):
    wb = load_workbook(workbook_path, keep_vba=workbook_path.lower().endswith(".xlsm"))
    ws = wb[sheet_name]

    hour_to_col = {}
    for c in range(5, ws.max_column + 1):
        v = str(ws.cell(row=2, column=c).value or "").strip()
        if not v:
            break
        hour_to_col[v] = c

    df2 = df.copy()
    df2["DATE_ID"] = pd.to_datetime(df2["DATE_ID"], errors="coerce").dt.date
    base = max([d for d in df2["DATE_ID"].tolist() if pd.notna(d)], default=None)
    if base is None:
        wb.save(workbook_path)
        return 0

    expected = [base - pd.Timedelta(days=7), base - pd.Timedelta(days=1), base]
    expected = [d.date() if hasattr(d, "date") else d for d in expected]
    date_idx = {d: i for i, d in enumerate(expected)}

    start_row = 78  # D78
    date_col = 4
    kpi_col = 3
    ws.cell(row=start_row, column=kpi_col).value = "CHAN_ASSIGN_SR_2G"
    for j, d in enumerate(expected):
        ws.cell(row=start_row + j, column=date_col).value = d
    ws.cell(row=start_row + 3, column=date_col).value = None
    for _c in hour_to_col.values():
        ws.cell(row=start_row + 3, column=_c).value = None

    written = 0
    for _, row in df2.iterrows():
        d = row["DATE_ID"]
        h = str(row["HOUR_ID"]).zfill(5)
        if d not in date_idx or h not in hour_to_col:
            continue
        off = date_idx[d]
        v = row["CHAN_ASSIGN_SR_2G"]
        ws.cell(row=start_row + off, column=hour_to_col[h]).value = None if pd.isna(v) else float(v)
        written += 1

    wb.save(workbook_path)
    return written


def _paste_chan_assign_3g_d73(workbook_path: str, sheet_name: str, df: pd.DataFrame):
    wb = load_workbook(workbook_path, keep_vba=workbook_path.lower().endswith(".xlsm"))
    ws = wb[sheet_name]

    hour_to_col = {}
    for c in range(5, ws.max_column + 1):
        v = str(ws.cell(row=2, column=c).value or "").strip()
        if not v:
            break
        hour_to_col[v] = c

    df2 = df.copy()
    df2["DATE_ID"] = pd.to_datetime(df2["DATE_ID"], errors="coerce").dt.date
    base = max([d for d in df2["DATE_ID"].tolist() if pd.notna(d)], default=None)
    if base is None:
        wb.save(workbook_path)
        return 0

    expected = [base - pd.Timedelta(days=7), base - pd.Timedelta(days=1), base]
    expected = [d.date() if hasattr(d, "date") else d for d in expected]
    date_idx = {d: i for i, d in enumerate(expected)}

    start_row = 73  # D73
    date_col = 4
    kpi_col = 3
    ws.cell(row=start_row, column=kpi_col).value = "CHAN_ASSIGN_SR_3G"
    for j, d in enumerate(expected):
        ws.cell(row=start_row + j, column=date_col).value = d
    ws.cell(row=start_row + 3, column=date_col).value = None
    for _c in hour_to_col.values():
        ws.cell(row=start_row + 3, column=_c).value = None

    written = 0
    for _, row in df2.iterrows():
        d = row["DATE_ID"]
        h = str(row["HOUR_ID"]).zfill(5)
        if d not in date_idx or h not in hour_to_col:
            continue
        off = date_idx[d]
        v = row["CHAN_ASSIGN_SR_3G"]
        ws.cell(row=start_row + off, column=hour_to_col[h]).value = None if pd.isna(v) else float(v)
        written += 1

    wb.save(workbook_path)
    return written


def _paste_core_traffic_d68(workbook_path: str, sheet_name: str, df: pd.DataFrame):
    wb = load_workbook(workbook_path, keep_vba=workbook_path.lower().endswith(".xlsm"))
    ws = wb[sheet_name]

    hour_to_col = {}
    for c in range(5, ws.max_column + 1):
        v = str(ws.cell(row=2, column=c).value or "").strip()
        if not v:
            break
        hour_to_col[v] = c

    df2 = df.copy()
    df2["DATE_ID"] = pd.to_datetime(df2["DATE_ID"], errors="coerce").dt.date
    df2 = apply_intraday_cumulative(df2, ["CORE_TRAFFIC"])
    base = max([d for d in df2["DATE_ID"].tolist() if pd.notna(d)], default=None)
    if base is None:
        wb.save(workbook_path)
        return 0

    expected = [base - pd.Timedelta(days=7), base - pd.Timedelta(days=1), base]
    expected = [d.date() if hasattr(d, "date") else d for d in expected]
    date_idx = {d: i for i, d in enumerate(expected)}

    start_row = 68  # D68
    date_col = 4
    kpi_col = 3
    ws.cell(row=start_row, column=kpi_col).value = "CORE_TRAFFIC"
    for j, d in enumerate(expected):
        ws.cell(row=start_row + j, column=date_col).value = d
    ws.cell(row=start_row + 3, column=date_col).value = None
    for _c in hour_to_col.values():
        ws.cell(row=start_row + 3, column=_c).value = None

    written = 0
    for _, row in df2.iterrows():
        d = row["DATE_ID"]
        h = str(row["HOUR_ID"]).zfill(5)
        if d not in date_idx or h not in hour_to_col:
            continue
        off = date_idx[d]
        v = row["CORE_TRAFFIC"]
        ws.cell(row=start_row + off, column=hour_to_col[h]).value = None if pd.isna(v) else float(v)
        written += 1

    wb.save(workbook_path)
    return written


def _paste_lusr_d98(workbook_path: str, sheet_name: str, df: pd.DataFrame):
    wb = load_workbook(workbook_path, keep_vba=workbook_path.lower().endswith(".xlsm"))
    ws = wb[sheet_name]

    hour_to_col = {}
    for c in range(5, ws.max_column + 1):
        v = str(ws.cell(row=2, column=c).value or "").strip()
        if not v:
            break
        hour_to_col[v] = c

    df2 = df.copy()
    df2["DATE_ID"] = pd.to_datetime(df2["DATE_ID"], errors="coerce").dt.date
    base = max([d for d in df2["DATE_ID"].tolist() if pd.notna(d)], default=None)
    if base is None:
        wb.save(workbook_path)
        return 0

    expected = [base - pd.Timedelta(days=7), base - pd.Timedelta(days=1), base]
    expected = [d.date() if hasattr(d, "date") else d for d in expected]
    date_idx = {d: i for i, d in enumerate(expected)}

    start_row = 98  # D98
    date_col = 4
    kpi_col = 3
    ws.cell(row=start_row, column=kpi_col).value = "LUSR"
    for j, d in enumerate(expected):
        ws.cell(row=start_row + j, column=date_col).value = d
    ws.cell(row=start_row + 3, column=date_col).value = None
    for _c in hour_to_col.values():
        ws.cell(row=start_row + 3, column=_c).value = None

    written = 0
    for _, row in df2.iterrows():
        d = row["DATE_ID"]
        h = str(row["HOUR_ID"]).zfill(5)
        if d not in date_idx or h not in hour_to_col:
            continue
        off = date_idx[d]
        v = row["LUSR"]
        ws.cell(row=start_row + off, column=hour_to_col[h]).value = None if pd.isna(v) else float(v)
        written += 1

    wb.save(workbook_path)
    return written


def _paste_ps_attach_trend_block(
    workbook_path: str,
    sheet_name: str,
    df: pd.DataFrame,
    value_col: str,
    start_row: int,
    kpi_label: str,
    *,
    clear_fourth_date_row: bool = True,
    base_date: date | None = None,
) -> int:
    """
    Paste one PS attach KPI column into Trends: dates in D (D-7, D-1, today), hourly values from row 2 headers.
    GB/S1/5G/PDN: rows start_row..start_row+2 + optional cleared row start_row+3.
    IU: rows start_row..start_row+2 only (D118:D120).
    """
    global _REPORT_BASE_DATE

    wb = load_workbook(workbook_path, keep_vba=workbook_path.lower().endswith(".xlsm"))
    ws = wb[sheet_name]

    hour_to_col = {}
    for c in range(5, ws.max_column + 1):
        v = str(ws.cell(row=2, column=c).value or "").strip()
        if not v:
            break
        hour_to_col[v] = c

    if value_col not in df.columns:
        wb.save(workbook_path)
        return 0

    if not df.empty:
        df2 = df.copy()
        df2["DATE_ID"] = pd.to_datetime(df2["DATE_ID"], errors="coerce").dt.date
        df2["HOUR_ID"] = df2["HOUR_ID"].astype(str).str.strip().str.zfill(5)
        if is_cumulative_trend_column(value_col):
            df2 = apply_intraday_cumulative(df2, [value_col])
    else:
        df2 = df.copy()

    base = base_date or _REPORT_BASE_DATE
    if base is None and not df2.empty and "DATE_ID" in df2.columns:
        base = max([d for d in df2["DATE_ID"].tolist() if pd.notna(d)], default=None)
    if base is None:
        wb.save(workbook_path)
        return 0

    expected = _comparison_dates(base)
    date_idx = {d: i for i, d in enumerate(expected)}

    date_col = 4
    kpi_col = 3
    ws.cell(row=start_row, column=kpi_col).value = kpi_label
    for j, d in enumerate(expected):
        ws.cell(row=start_row + j, column=date_col).value = d
    for j in range(3):
        for _c in hour_to_col.values():
            ws.cell(row=start_row + j, column=_c).value = None
    if clear_fourth_date_row:
        ws.cell(row=start_row + 3, column=date_col).value = None
        for _c in hour_to_col.values():
            ws.cell(row=start_row + 3, column=_c).value = None

    if not df2.empty and "DATE_ID" in df2.columns:
        df2 = df2[df2["DATE_ID"].isin(expected)]

    written = 0
    for _, row in df2.iterrows():
        d = row["DATE_ID"]
        h = str(row["HOUR_ID"]).strip().zfill(5)
        if d not in date_idx or h not in hour_to_col:
            continue
        off = date_idx[d]
        v = row[value_col]
        ws.cell(row=start_row + off, column=hour_to_col[h]).value = None if pd.isna(v) else float(v)
        written += 1

    wb.save(workbook_path)
    return written


def _default_template_path() -> str:
    # Prefer your fixed folder, then fall back to local folder.
    preferred = r"E:\Projects Running\Traffic\YAS TZ Core Network_Multi-KPI Comparative Analysis (HourlyDoDWoW).xlsx"
    if os.path.exists(preferred):
        return preferred
    local = os.path.join(os.path.dirname(__file__), "TRAFFIC-COMPARISON.xlsx")
    return local


def _default_output_path(template_path: str) -> str:
    preferred_dir = r"E:\Projects Running\Traffic\Reports"
    out_dir = preferred_dir if os.path.isdir(preferred_dir) else os.path.dirname(__file__)
    os.makedirs(out_dir, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    template_name = os.path.splitext(os.path.basename(template_path))[0]
    return os.path.join(out_dir, f"{template_name}_{ts}.xlsx")


def _clear_traffic_fourth_date_row(output_path: str, sheet_name: str):
    """Clear the 4th comparison date row (yesterday last week) for Traffic KPIs."""
    traffic_kpis = {
        "2g_voice_kerls",
        "2g_data_gb",
        "3g_voice_kerls",
        "3g_data_tb",
        "4g_data_tb",
        "5g_data_tb",
        "cs_traffic_kerls",
        "ps_traffic_tb",
    }
    wb = load_workbook(output_path, keep_vba=output_path.lower().endswith(".xlsm"))
    ws = wb[sheet_name]

    # Traffic template stores dates in column D and hours starting at column E.
    date_col = 4
    hour_cols = []
    for c in range(5, ws.max_column + 1):
        v = ws.cell(row=2, column=c).value
        if v is None:
            continue
        s = str(v).strip()
        if s:
            hour_cols.append(c)

    # Find KPI block start rows from column C labels.
    for r in range(1, ws.max_row + 1):
        k = ws.cell(row=r, column=3).value
        if k is None:
            continue
        if str(k).strip().lower() in traffic_kpis:
            # row +3 is the 4th date row (yesterday last week) for these blocks
            ws.cell(row=r + 3, column=date_col).value = None
            for hc in hour_cols:
                ws.cell(row=r + 3, column=hc).value = None

    wb.save(output_path)


def main():
    p = argparse.ArgumentParser(
        description="Run traffic export, then paste availability KPIs in same Trends sheet."
    )
    p.add_argument("--template", default=_default_template_path(), help="Path to Excel template (.xlsx/.xlsm).")
    p.add_argument("--out", default=None, help="Output workbook path to save.")
    p.add_argument("--sql-conn", default=DEFAULT_SQL_CONN, help="ODBC SQL Server connection string.")
    p.add_argument("--sheet", default="Trends", help="Sheet name (default: Trends).")
    args = p.parse_args()
    if not args.out:
        args.out = _default_output_path(args.template)

    if not os.path.exists(args.template):
        raise FileNotFoundError(f"Template not found: {args.template}")

    print("===== Traffic Trends Export Started =====")
    print(f"Using exporter: {export_trends.__file__}")
    print(f"Template: {args.template}")
    print(f"Output:   {args.out}")
    print(f"Sheet:    {args.sheet}")

    df, source = fetch_history(args.sql_conn)
    print(f"DB rows fetched: {len(df)} (source: {source})")
    if df.empty:
        print("No rows returned by query. Nothing to paste.")
        return

    stats = paste_into_trends(args.template, args.out, df, sheet_name=args.sheet)
    print(f"Cells written into '{stats['sheet']}': {stats['cells_written']}")
    print("===== SUCCESS: Export Completed =====")

    global _REPORT_BASE_DATE
    _REPORT_BASE_DATE = _report_base_date_from_df(df)
    if _REPORT_BASE_DATE:
        print(f"Report comparison base date: {_REPORT_BASE_DATE}")

    # Hard safety: remove the 4th date row from Traffic KPIs (yesterday last week).
    _clear_traffic_fourth_date_row(args.out, args.sheet)

    print("===== Availability Trends Export Started =====")
    print(f"Using exporter: {export_trends.__file__}")
    print(f"Workbook: {args.out}")
    print(f"Sheet:    {args.sheet}")

    df_a = _fetch_by_query(args.sql_conn, NETWORK_AVAILABILITY_HISTORY)
    print(f"DB rows fetched: {len(df_a)} (source: Axian_CTIO.Network_Availability_Hrly)")
    if df_a.empty:
        print("No rows returned by availability query. Nothing to paste.")
        return

    cells = _paste_availability_d43(args.out, args.sheet, df_a)
    print(f"Cells written into '{args.sheet}': {cells}")
    print("===== SUCCESS: Availability Export Completed =====")

    print("===== SMS Trends Export Started =====")
    print(f"Using exporter: {export_trends.__file__}")
    print(f"Workbook: {args.out}")
    print(f"Sheet:    {args.sheet}")

    df_s = _fetch_by_query(args.sql_conn, NETWORK_SMS_HISTORY)
    print(f"DB rows fetched: {len(df_s)} (source: CS_KPIS.host03_pmresult_1912976124)")
    if df_s.empty:
        print("No rows returned by SMS query. Nothing to paste.")
        return

    sms_cells = _paste_sms_d103(args.out, args.sheet, df_s)
    print(f"Cells written into '{args.sheet}': {sms_cells}")
    print("===== SUCCESS: SMS Export Completed =====")

    print("===== SMMO Attempts Trends Export Started =====")
    print(f"Using exporter: {export_trends.__file__}")
    print(f"Workbook: {args.out}")
    print(f"Sheet:    {args.sheet}")

    df_smmo_att = _fetch_by_query(args.sql_conn, NETWORK_SMMO_ATTEMPTS_HISTORY)
    print(f"DB rows fetched: {len(df_smmo_att)} (source: CS_KPIS.host03_pmresult_1912976124)")
    if df_smmo_att.empty:
        print("No rows returned by SMMO Attempts query. Nothing to paste.")
    else:
        smmo_att_cells = _paste_smmo_attempts_d108(args.out, args.sheet, df_smmo_att)
        print(f"Cells written into '{args.sheet}': {smmo_att_cells}")
        print("===== SUCCESS: SMMO Attempts Export Completed =====")

    print("===== PSR Trends Export Started =====")
    print(f"Using exporter: {export_trends.__file__}")
    print(f"Workbook: {args.out}")
    print(f"Sheet:    {args.sheet}")

    df_psr = _fetch_by_query(args.sql_conn, NETWORK_PSR_HISTORY)
    print(f"DB rows fetched: {len(df_psr)} (source: CS_KPIS.host03_pmresult_1912976119)")
    if df_psr.empty:
        print("No rows returned by PSR query. Nothing to paste.")
        return

    psr_cells = _paste_psr_d83(args.out, args.sheet, df_psr)
    print(f"Cells written into '{args.sheet}': {psr_cells}")
    print("===== SUCCESS: PSR Export Completed =====")

    print("===== Core Traffic Trends Export Started =====")
    print(f"Using exporter: {export_trends.__file__}")
    print(f"Workbook: {args.out}")
    print(f"Sheet:    {args.sheet}")

    df_ct = _fetch_by_query(args.sql_conn, NETWORK_CORE_TRAFFIC_HISTORY)
    print(f"DB rows fetched: {len(df_ct)} (source: CS_KPIS.host03_pmresult_1912976075)")
    if df_ct.empty:
        print("No rows returned by Core Traffic query. Nothing to paste.")
    else:
        ct_cells = _paste_core_traffic_d68(args.out, args.sheet, df_ct)
        print(f"Cells written into '{args.sheet}': {ct_cells}")
        print("===== SUCCESS: Core Traffic Export Completed =====")

    print("===== 3G Channel Assign Trends Export Started =====")
    print(f"Using exporter: {export_trends.__file__}")
    print(f"Workbook: {args.out}")
    print(f"Sheet:    {args.sheet}")

    df_ca3g = _fetch_by_query(args.sql_conn, NETWORK_CHAN_ASSIGN_3G_HISTORY)
    print(f"DB rows fetched: {len(df_ca3g)} (source: CS_KPIS.host03_pmresult_1912976122)")
    if df_ca3g.empty:
        print("No rows returned by 3G Channel Assign query. Nothing to paste.")
    else:
        ca3g_cells = _paste_chan_assign_3g_d73(args.out, args.sheet, df_ca3g)
        print(f"Cells written into '{args.sheet}': {ca3g_cells}")
        print("===== SUCCESS: 3G Channel Assign Export Completed =====")

    print("===== 2G Channel Assign Trends Export Started =====")
    print(f"Using exporter: {export_trends.__file__}")
    print(f"Workbook: {args.out}")
    print(f"Sheet:    {args.sheet}")

    df_ca2g = _fetch_by_query(args.sql_conn, NETWORK_CHAN_ASSIGN_2G_HISTORY)
    print(f"DB rows fetched: {len(df_ca2g)} (source: CS_KPIS.host03_pmresult_1912976120)")
    if df_ca2g.empty:
        print("No rows returned by 2G Channel Assign query. Nothing to paste.")
    else:
        ca2g_cells = _paste_chan_assign_2g_d78(args.out, args.sheet, df_ca2g)
        print(f"Cells written into '{args.sheet}': {ca2g_cells}")
        print("===== SUCCESS: 2G Channel Assign Export Completed =====")

    print("===== VLR Attached Trends Export Started =====")
    print(f"Using exporter: {export_trends.__file__}")
    print(f"Workbook: {args.out}")
    print(f"Sheet:    {args.sheet}")

    df_vlr = _fetch_by_query(args.sql_conn, NETWORK_VLR_ATTACHED_HISTORY)
    print(f"DB rows fetched: {len(df_vlr)} (source: CS_KPIS.host03_pmresult_1912976127)")
    if df_vlr.empty:
        print("No rows returned by VLR Attached query. Nothing to paste.")
    else:
        vlr_cells = _paste_vlr_attached_d88(args.out, args.sheet, df_vlr)
        print(f"Cells written into '{args.sheet}': {vlr_cells}")
        print("===== SUCCESS: VLR Attached Export Completed =====")

    print("===== INT_LUSR Trends Export Started =====")
    print(f"Using exporter: {export_trends.__file__}")
    print(f"Workbook: {args.out}")
    print(f"Sheet:    {args.sheet}")

    df_int = _fetch_by_query(args.sql_conn, NETWORK_INT_LUSR_HISTORY)
    print(f"DB rows fetched: {len(df_int)} (source: CS_KPIS.host03_pmresult_1912976114)")
    if df_int.empty:
        print("No rows returned by INT_LUSR query. Nothing to paste.")
    else:
        int_cells = _paste_int_lusr_d93(args.out, args.sheet, df_int)
        print(f"Cells written into '{args.sheet}': {int_cells}")
        print("===== SUCCESS: INT_LUSR Export Completed =====")

    print("===== LUSR Trends Export Started =====")
    print(f"Using exporter: {export_trends.__file__}")
    print(f"Workbook: {args.out}")
    print(f"Sheet:    {args.sheet}")

    df_l = _fetch_by_query(args.sql_conn, NETWORK_LUSR_HISTORY)
    print(f"DB rows fetched: {len(df_l)} (source: CS_KPIS.host03_pmresult_1912976114)")
    if df_l.empty:
        print("No rows returned by LUSR query. Nothing to paste.")
        return

    lusr_cells = _paste_lusr_d98(args.out, args.sheet, df_l)
    print(f"Cells written into '{args.sheet}': {lusr_cells}")
    print("===== SUCCESS: LUSR Export Completed =====")

    print("===== PS (Gb / Iu / S1 / 5G / PDN) Attach Trends Export Started =====")
    print(f"Workbook: {args.out}")
    print(f"Sheet:    {args.sheet}")

    df_ps = _fetch_by_query(args.sql_conn, _build_ps_attach_query(_REPORT_BASE_DATE))
    print(f"DB rows fetched: {len(df_ps)} (source: PS_KPIS attach combined)")
    if df_ps.empty:
        print("No rows returned by PS attach query.")
    if not df_ps.empty or _REPORT_BASE_DATE:
        # D113–D116 Gb, D118–D120 Iu (3 rows), D123–D126 S1, D128–D131 5G, D133–D136 PDN
        ps_gb = _paste_ps_attach_trend_block(
            args.out, args.sheet, df_ps, "Gb_Attach_SR", 113, "Gb_Attach_SR", clear_fourth_date_row=True
        )
        ps_iu = _paste_ps_attach_trend_block(
            args.out, args.sheet, df_ps, "Iu_Attach_SR", 118, "Iu_Attach_SR", clear_fourth_date_row=False
        )
        ps_s1 = _paste_ps_attach_trend_block(
            args.out, args.sheet, df_ps, "S1_Attach_SR", 123, "S1_Attach_SR", clear_fourth_date_row=True
        )
        ps_5g = _paste_ps_attach_trend_block(
            args.out, args.sheet, df_ps, "Attach_5G_DCNR_SR", 128, "5G_DCNR_Attach_SR", clear_fourth_date_row=True
        )
        ps_pdn = _paste_ps_attach_trend_block(
            args.out, args.sheet, df_ps, "PDN_Connect_SR", 133, "PDN_Connect_SR", clear_fourth_date_row=True
        )
        ps_total = ps_gb + ps_iu + ps_s1 + ps_5g + ps_pdn
        print(f"Cells written into '{args.sheet}' (PS attach KPIs): {ps_total}")
        print("===== SUCCESS: PS Attach Export Completed =====")
    else:
        print("Skipping PS attach paste: no data and no report base date.")

    print("===== PS Maximum Attached Trends Export Started =====")
    print(f"Workbook: {args.out}")
    print(f"Sheet:    {args.sheet}")

    df_ps_max = _fetch_by_query(args.sql_conn, _build_ps_max_attached_query(_REPORT_BASE_DATE))
    if df_ps_max.empty:
        print("PS max-attached UNC-filtered query returned 0 rows; retrying without object filter.")
        df_ps_max = _fetch_by_query(
            args.sql_conn, _build_ps_max_attached_query(_REPORT_BASE_DATE, apply_unc_filter=False)
        )
    print(f"DB rows fetched: {len(df_ps_max)} (source: PS_KPIS max attached combined)")
    if df_ps_max.empty:
        print("No rows returned by PS max-attached query.")
    if not df_ps_max.empty or _REPORT_BASE_DATE:
        # D138–D141 Gb, D143–D146 Iu, D148–D150 S1 (3 rows), D153–D156 5G
        max_gb = _paste_ps_attach_trend_block(
            args.out,
            args.sheet,
            df_ps_max,
            "Gb_mode_maximum_attached_users_number",
            138,
            "Gb_mode_maximum_attached_users_number",
            clear_fourth_date_row=True,
        )
        max_iu = _paste_ps_attach_trend_block(
            args.out,
            args.sheet,
            df_ps_max,
            "Iu_mode_maximum_attached_users_number",
            143,
            "Iu_mode_maximum_attached_users_number",
            clear_fourth_date_row=True,
        )
        max_s1 = _paste_ps_attach_trend_block(
            args.out,
            args.sheet,
            df_ps_max,
            "S1_maximum_attached_users_number",
            148,
            "S1_maximum_attached_users_number",
            clear_fourth_date_row=False,
        )
        max_5g = _paste_ps_attach_trend_block(
            args.out,
            args.sheet,
            df_ps_max,
            "Number_of_UEs_that_support_DCNR_and_subscribe_to_NR_in_the_HSS_number",
            153,
            "Number_of_UEs_that_support_DCNR_and_subscribe_to_NR_in_the_HSS_number",
            clear_fourth_date_row=True,
        )
        max_total = max_gb + max_iu + max_s1 + max_5g
        print(f"Cells written into '{args.sheet}' (PS max attached KPIs): {max_total}")
        print("===== SUCCESS: PS Maximum Attached Export Completed =====")
    else:
        print("Skipping PS max-attached paste: no data and no report base date.")

    print("===== PS Maximum PDP/Bearer Trends Export Started =====")
    print(f"Workbook: {args.out}")
    print(f"Sheet:    {args.sheet}")

    df_ps_pdp = _fetch_by_query(args.sql_conn, NETWORK_PS_MAX_PDP_HISTORY)
    print(f"DB rows fetched: {len(df_ps_pdp)} (source: PS_KPIS max PDP/bearer combined)")
    if df_ps_pdp.empty:
        print("No rows returned by PS max PDP/bearer query. Nothing to paste.")
    else:
        # D158–D161 Gb, D163–D166 Iu, D168–D171 S1, D173.. NSA bearers
        pdp_gb = _paste_ps_attach_trend_block(
            args.out,
            args.sheet,
            df_ps_pdp,
            "Gb_mode_maximum_act_PDP_context_number",
            158,
            "Gb mode maximum act PDP context (number)",
            clear_fourth_date_row=True,
        )
        pdp_iu = _paste_ps_attach_trend_block(
            args.out,
            args.sheet,
            df_ps_pdp,
            "Iu_mode_maximum_active_PDP_context_number",
            163,
            "Iu mode maximum active PDP context (number)",
            clear_fourth_date_row=True,
        )
        pdp_s1 = _paste_ps_attach_trend_block(
            args.out,
            args.sheet,
            df_ps_pdp,
            "S1_Maximum_bearer_number_times",
            168,
            "S1 Maximum bearer number (times)",
            clear_fourth_date_row=True,
        )
        pdp_nsa = _paste_ps_attach_trend_block(
            args.out,
            args.sheet,
            df_ps_pdp,
            "Maximum_Number_of_Bearers_Activated_for_NSA_UEs_in_S1_Mode_number",
            173,
            "Maximum Number of Bearers Activated for NSA UEs in S1 Mode (number)",
            clear_fourth_date_row=True,
        )
        pdp_total = pdp_gb + pdp_iu + pdp_s1 + pdp_nsa
        print(f"Cells written into '{args.sheet}' (PS max PDP/bearer KPIs): {pdp_total}")
        print("===== SUCCESS: PS Maximum PDP/Bearer Export Completed =====")

    print("===== Gi Throughput Trends Export Started =====")
    print(f"Workbook: {args.out}")
    print(f"Sheet:    {args.sheet}")

    df_gi = _fetch_by_query(
        args.sql_conn,
        _build_gi_throughput_query(_GI_ALL_NODES_CTE, "Gi_Throughput", _REPORT_BASE_DATE),
    )
    print(f"DB rows fetched: {len(df_gi)} (source: PS_KPIS.1914306760)")
    if df_gi.empty:
        print("No rows returned by Gi Throughput query. Nothing to paste.")
    else:
        # D178–D181
        gi_cells = _paste_ps_attach_trend_block(
            args.out,
            args.sheet,
            df_gi,
            "Gi_Throughput",
            178,
            "Gi Throughput",
            clear_fourth_date_row=True,
        )
        print(f"Cells written into '{args.sheet}' (Gi Throughput): {gi_cells}")
        print("===== SUCCESS: Gi Throughput Export Completed =====")

    print("===== Mainland Gi Throughput Trends Export Started =====")
    print(f"Workbook: {args.out}")
    print(f"Sheet:    {args.sheet}")

    df_mainland_gi = _fetch_by_query(
        args.sql_conn,
        _build_gi_throughput_query(
            _GI_THROUGHPUT_CLEANED_MAINLAND.strip(),
            "Mainland_Gi_Throughput",
            _REPORT_BASE_DATE,
        ),
    )
    print(f"DB rows fetched: {len(df_mainland_gi)} (source: PS_KPIS.1914306760, Mainland)")
    if df_mainland_gi.empty:
        print("No rows returned by Mainland Gi Throughput query. Nothing to paste.")
    else:
        # D213–D216
        mainland_gi_cells = _paste_ps_attach_trend_block(
            args.out,
            args.sheet,
            df_mainland_gi,
            "Mainland_Gi_Throughput",
            213,
            "Mainland Gi Throughput",
            clear_fourth_date_row=True,
        )
        print(f"Cells written into '{args.sheet}' (Mainland Gi Throughput): {mainland_gi_cells}")
        print("===== SUCCESS: Mainland Gi Throughput Export Completed =====")

    print("===== Zanzibar Gi Throughput Trends Export Started =====")
    print(f"Workbook: {args.out}")
    print(f"Sheet:    {args.sheet}")

    df_zanzibar_gi = _fetch_by_query(
        args.sql_conn,
        _build_zanzibar_gi_throughput_query(_REPORT_BASE_DATE),
    )
    print(f"DB rows fetched: {len(df_zanzibar_gi)} (source: PS_KPIS.1914306760, Zanzibar)")
    _log_zanzibar_gi_diagnostics(df_zanzibar_gi, _REPORT_BASE_DATE)
    if df_zanzibar_gi.empty:
        print("No rows returned by Zanzibar Gi Throughput query.")
    if not df_zanzibar_gi.empty or _REPORT_BASE_DATE:
        # D218–D221
        zanzibar_gi_cells = _paste_ps_attach_trend_block(
            args.out,
            args.sheet,
            df_zanzibar_gi,
            "Zanzibar_Gi_Throughput",
            218,
            "Zanzibar Gi Throughput",
            clear_fourth_date_row=True,
        )
        print(f"Cells written into '{args.sheet}' (Zanzibar Gi Throughput): {zanzibar_gi_cells}")
        if zanzibar_gi_cells == 0:
            try:
                diag = _fetch_by_query(args.sql_conn, _ZANZIBAR_GI_PM_DIAG)
                if not diag.empty:
                    rec = diag.iloc[0]
                    print(
                        "Zanzibar Gi PM diagnostic (raw table 1914306760): "
                        f"rows={rec.get('row_cnt')}, min={rec.get('min_dt')}, max={rec.get('max_dt')}"
                    )
            except Exception as exc:
                print(f"Zanzibar Gi PM diagnostic query failed: {exc}")
            print(
                "Zanzibar Gi chart empty because PEMB/UNG UDG has no throughput "
                "for the report comparison dates (today / yesterday / D-7)."
            )
        print("===== SUCCESS: Zanzibar Gi Throughput Export Completed =====")
    else:
        print("Skipping Zanzibar Gi paste: no data and no report base date.")

    print("===== VoLTE Session Completion Trends Export Started =====")
    print(f"Workbook: {args.out}")
    print(f"Sheet:    {args.sheet}")

    df_volte = _fetch_by_query(args.sql_conn, NETWORK_VOLTE_SESSION_COMPLETION_HISTORY)
    print(f"DB rows fetched: {len(df_volte)} (source: CS_KPIS.host03_pmresult_1912975859)")
    if df_volte.empty:
        print("No rows returned by VoLTE Session Completion query. Nothing to paste.")
    else:
        # D183–D186
        volte_cells = _paste_ps_attach_trend_block(
            args.out,
            args.sheet,
            df_volte,
            "Volte_Session_Completion_Success_Rate",
            183,
            "VoLTE Session Completion Success rate (%)",
            clear_fourth_date_row=True,
        )
        print(f"Cells written into '{args.sheet}' (VoLTE Session Completion): {volte_cells}")
        print("===== SUCCESS: VoLTE Session Completion Export Completed =====")

    print("===== ABCF Registration Trends Export Started =====")
    print(f"Workbook: {args.out}")
    print(f"Sheet:    {args.sheet}")

    df_abcf = _fetch_by_query(args.sql_conn, NETWORK_ABCF_REGISTRATION_HISTORY)
    print(f"DB rows fetched: {len(df_abcf)} (source: CS_KPIS.host03_pmresult_1912975838)")
    if df_abcf.empty:
        print("No rows returned by ABCF Registration query. Nothing to paste.")
    else:
        # D188–D191
        abcf_rereg_cells = _paste_ps_attach_trend_block(
            args.out,
            args.sheet,
            df_abcf,
            "Rate_of_ABCF_Successful_Re_registrations",
            188,
            "Rate of ABCF Successful Re-registrations (%)",
            clear_fourth_date_row=True,
        )
        # D193–D196
        abcf_init_cells = _paste_ps_attach_trend_block(
            args.out,
            args.sheet,
            df_abcf,
            "Rate_of_ABCF_Successful_Initial_Registrations",
            193,
            "Rate of ABCF Successful Initial Registrations (%)",
            clear_fourth_date_row=True,
        )
        print(
            f"Cells written into '{args.sheet}' (ABCF Registration KPIs): "
            f"{abcf_rereg_cells + abcf_init_cells}"
        )
        print("===== SUCCESS: ABCF Registration Export Completed =====")

    print("===== ATS VoLTE Registered Subscribers Trends Export Started =====")
    print(f"Workbook: {args.out}")
    print(f"Sheet:    {args.sheet}")

    df_ats = _fetch_by_query(args.sql_conn, NETWORK_ATS_VOLTE_REGISTERED_SUBSCRIBERS_HISTORY)
    print(f"DB rows fetched: {len(df_ats)} (source: CS_KPIS.host03_pmresult_477106084)")
    if df_ats.empty:
        print("No rows returned by ATS VoLTE Registered Subscribers query. Nothing to paste.")
    else:
        # D198–D201
        ats_cells = _paste_ps_attach_trend_block(
            args.out,
            args.sheet,
            df_ats,
            "Sum_of_Number_of_ATS_VoLTE_Registered_Subscribers_times",
            198,
            "Sum of Number of ATS VoLTE Registered Subscribers (times)",
            clear_fourth_date_row=True,
        )
        print(f"Cells written into '{args.sheet}' (ATS VoLTE Registered Subscribers): {ats_cells}")
        print("===== SUCCESS: ATS VoLTE Registered Subscribers Export Completed =====")

    print("===== VoLTE Call Drops Trends Export Started =====")
    print(f"Workbook: {args.out}")
    print(f"Sheet:    {args.sheet}")

    df_vcd = _fetch_by_query(args.sql_conn, NETWORK_VOLTE_CALL_DROPS_HISTORY)
    print(f"DB rows fetched: {len(df_vcd)} (source: CS_KPIS.host03_pmresult_1912975859)")
    if df_vcd.empty:
        print("No rows returned by VoLTE Call Drops query. Nothing to paste.")
    else:
        # D203–D206
        vcd_cells = _paste_ps_attach_trend_block(
            args.out,
            args.sheet,
            df_vcd,
            "VoLTE_Call_Drops_Percent",
            203,
            "VoLTE Call Drops (%)",
            clear_fourth_date_row=True,
        )
        print(f"Cells written into '{args.sheet}' (VoLTE Call Drops): {vcd_cells}")
        print("===== SUCCESS: VoLTE Call Drops Export Completed =====")

    print("===== ABCF Total Traffic Trends Export Started =====")
    print(f"Workbook: {args.out}")
    print(f"Sheet:    {args.sheet}")

    df_tt = _fetch_by_query(args.sql_conn, NETWORK_ABCF_TOTAL_TRAFFIC_HISTORY)
    print(f"DB rows fetched: {len(df_tt)} (source: CS_KPIS.host03_pmresult_1912975859)")
    if df_tt.empty:
        print("No rows returned by ABCF Total Traffic query. Nothing to paste.")
    else:
        # D208–D211
        tt_cells = _paste_ps_attach_trend_block(
            args.out,
            args.sheet,
            df_tt,
            "Total_Traffic",
            208,
            "Total Traffic",
            clear_fourth_date_row=True,
        )
        print(f"Cells written into '{args.sheet}' (ABCF Total Traffic): {tt_cells}")
        print("===== SUCCESS: ABCF Total Traffic Export Completed =====")


if __name__ == "__main__":
    main()