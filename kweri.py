# kweri.py

NETWORK_TRAFFIC_HISTORY = """
SELECT
    CONVERT(varchar(10), DATE_ID, 101) AS DATE_ID,
    RIGHT('00' + CAST(TRY_CONVERT(int, TRY_CONVERT(float, HOUR_ID)) AS varchar(2)), 2) + ':00' AS HOUR_ID,

    -- Original columns
    VOICE_ERL_2G,
    VAMOS_ER_2G,
    DATA_VOL_MB_2G,
    VOICE_ERL_3G,
    DATA_VOL_MB_3G,
    DATA_VOL_MB_4G,
    DATA_VOL_MB_5G,

    -- Calculated KPIs
    (VOICE_ERL_2G + VAMOS_ER_2G) / 1000.0 AS [2G_Voice_Kerls],
    DATA_VOL_MB_2G / 1024.0 AS [2G_Data_GB],
    VOICE_ERL_3G / 1000.0 AS [3G_Voice_Kerls],
    DATA_VOL_MB_3G / 1000000.0 AS [3G_Data_TB],
    DATA_VOL_MB_4G / 1000000.0 AS [4G_Data_TB],
    DATA_VOL_MB_5G / 1000000.0 AS [5G_Data_TB],

    -- Aggregated KPIs
    ((VOICE_ERL_2G + VAMOS_ER_2G)/1000.0 + VOICE_ERL_3G/1000.0) AS [CS_Traffic_Kerls],
    ((DATA_VOL_MB_2G / 1024.0)/1000.0 + DATA_VOL_MB_3G / 1000000.0 + DATA_VOL_MB_4G / 1000000.0 + DATA_VOL_MB_5G / 1000000.0) AS [PS_Traffic_TB]
FROM dbo.Network_traffic_History
WHERE CAST(DATE_ID AS DATE) IN (
    CAST(GETDATE() AS DATE),             -- Today
    CAST(DATEADD(DAY, -1, GETDATE()) AS DATE),  -- Yesterday
    CAST(DATEADD(DAY, -7, GETDATE()) AS DATE),  -- Today last week
    CAST(DATEADD(DAY, -8, GETDATE()) AS DATE)   -- Same day last week
)
ORDER BY CAST(DATE_ID AS DATE), TRY_CONVERT(int, TRY_CONVERT(float, HOUR_ID))
"""


NETWORK_AVAILABILITY_HISTORY = """
SELECT
    CONVERT(varchar(10), CAST(DATE_ID AS DATE), 101) AS DATE_ID,
    RIGHT('00' + CAST(Hour_id AS varchar(2)), 2) + ':00' AS HOUR_ID,

    -- 1. Overall RNA (%)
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
    ), 0)) AS Overall_RNA,

    -- 2. Overall Availability (%)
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

    -- 3. 2G Availability (%)
    100 * (1 - (ISNULL(CAST(TDWNACC AS FLOAT),0) / NULLIF(CAST(TDWNSCAN AS FLOAT),0))) AS [2G_Avail],

    -- 4. 3G Availability (%)
    100 * (1 - (ISNULL(CAST(pmCellDowntimeAuto_3G AS FLOAT),0) / NULLIF(3600 * ISNULL(CAST(NOOFUTRANCELL AS FLOAT),0),0))) AS [3G_Avail],

    -- 5. 4G Availability (%)
    100 * (1 - (ISNULL(CAST(pmcelldowntimeAuto_4G AS FLOAT),0) / NULLIF(3600 * ISNULL(CAST(Eucells AS FLOAT),0),0))) AS [4G_Avail],

    -- 6. 5G Availability (%)
    100 * (1 - (ISNULL(CAST(pmCellDowntimeAuto_5G AS FLOAT),0) / NULLIF(3600 * ISNULL(CAST(NR_Cell_DU AS FLOAT),0),0))) AS [5G_Avail]

FROM [GSM_KPI].[Axian_CTIO].[Network_Availability_Hrly]
WHERE CAST(DATE_ID AS DATE) IN (
    CAST(GETDATE() AS DATE),
    CAST(DATEADD(DAY, -1, GETDATE()) AS DATE),
    CAST(DATEADD(DAY, -8, GETDATE()) AS DATE)
)
ORDER BY CAST(DATE_ID AS DATE), CAST(Hour_id AS INT)
"""
