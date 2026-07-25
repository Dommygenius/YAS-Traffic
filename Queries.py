

QUERY = """
SELECT
        A.DATE_ID,
        A.HOUR_ID,
        A.[2G_VOICE_ERL],
        B.[2G_VAMOS_ER],
        C.[2G DATA VOL_MB],
        D.[3G_VOICE_ERl],
        D.[3G_DATA_VOL_MB],
        E.[4G_DATA_VOL_MB],
        F.[5G_DATA_VOL_MB]

FROM (

SELECT
      DATE_ID,
      HOUR_ID,
      SUM(CELTCHF_TFTRALACC + CELTCHH_THTRALACC)/360 AS [2G_VOICE_ERL]
FROM dc.DC_E_BSS_CELL_CS_raw
WHERE DATEADD(HOUR, HOUR_ID, CAST(DATE_ID AS DATETIME))
      BETWEEN DATEADD(DAY,-10,GETDATE()) AND GETDATE()
GROUP BY DATE_ID, HOUR_ID

) AS A

LEFT JOIN
(
SELECT
    DATE_ID,
    HOUR_ID,
    SUM(CELTCHFV_TFTRALACCV + CELTCHHV_THTRALACCV)/360 AS [2G_VAMOS_ER]
FROM dc.DC_E_BSS_CELL3_RAW
WHERE DATEADD(HOUR, HOUR_ID, CAST(DATE_ID AS DATETIME))
      BETWEEN DATEADD(DAY,-10,GETDATE()) AND GETDATE()
GROUP BY DATE_ID, HOUR_ID
) AS B
ON A.DATE_ID = B.DATE_ID
AND A.HOUR_ID = B.HOUR_ID

LEFT JOIN
(
SELECT
    DATE_ID,
    HOUR_ID,
    SUM(DATA_MB) AS [2G DATA VOL_MB]
FROM (
    SELECT
        DATE_ID,
        HOUR_ID,
        BSC,
        SUM(
            CELLGPRS4_DLMSEGDATA + CELLGPRS4_ULMSEGDATA +
            CELLGPRS4_DLMSGDATA  + CELLGPRS4_ULMSGDATA
        )/(8*1024) AS DATA_MB
    FROM dc.DC_E_BSS_CELL_PS_RAW
    WHERE DATEADD(HOUR, HOUR_ID, CAST(DATE_ID AS DATETIME))
          BETWEEN DATEADD(DAY,-10,GETDATE()) AND GETDATE()
    GROUP BY DATE_ID, HOUR_ID, BSC, CELL_NAME
) A
GROUP BY DATE_ID, HOUR_ID
) AS C
ON A.DATE_ID = C.DATE_ID
AND A.HOUR_ID = C.HOUR_ID

LEFT JOIN
(
SELECT
    DATE_ID,
    HOUR_ID,
    SUM(CS_VOICE_ERL) AS [3G_VOICE_ERl],
    SUM(UL_VOLUME_MBytes + DL_VOLUME_MBytes) AS [3G_DATA_VOL_MB]
FROM (
    SELECT
        DATE_ID,
        HOUR_ID,
        RNC,
        UTRANCELL,
        SUM(pmDlTrafficVolumePsIntHs + pmUlTrafficVolumePsIntEul)/(8*1024) AS DL_VOLUME_MBytes,
        SUM(pmUlTrafficVolumePsIntEul)/(8*1024) AS UL_VOLUME_MBytes,
        SUM(
            pmSumBestCs12Establish +
            pmSumBestAmr12200RabEstablish +
            pmSumBestAmrWbRabEstablish
        )/720 AS CS_VOICE_ERL
    FROM dc.DC_E_RAN_UCELL_raw
    WHERE DATEADD(HOUR, HOUR_ID, CAST(DATE_ID AS DATETIME))
          BETWEEN DATEADD(DAY,-10,GETDATE()) AND GETDATE()
    GROUP BY DATE_ID, HOUR_ID, RNC, UTRANCELL
) A
GROUP BY DATE_ID, HOUR_ID
) AS D
ON A.DATE_ID = D.DATE_ID
AND A.HOUR_ID = D.HOUR_ID

LEFT JOIN
(
SELECT
    DATE_ID,
    HOUR_ID,
    SUM(
        pmPdcpVolUlDrb + pmPdcpVolUlSrb +
        pmPdcpVolDlDrb + pmPdcpVolDlSrb
    )/(8*1024) AS [4G_DATA_VOL_MB]
FROM dc.DC_E_ERBS_EUTRANCELLFDD_RAW
WHERE DATEADD(HOUR, HOUR_ID, CAST(DATE_ID AS DATETIME))
      BETWEEN DATEADD(DAY,-10,GETDATE()) AND GETDATE()
GROUP BY DATE_ID, HOUR_ID
) AS E
ON A.DATE_ID = E.DATE_ID
AND A.HOUR_ID = E.HOUR_ID

LEFT JOIN
(
SELECT
    DATE_ID,
    HOUR_ID,
    SUM(
        PmMacVolUl + pmMacVolDl +
        pmMacVolDlDrbLastSlot +
        pmMacVolDlDrbSingleBurst
    )/(1024*1024) AS [5G_DATA_VOL_MB]
FROM dc.DC_E_NR_NRCELLDU_raw
WHERE DATEADD(HOUR, HOUR_ID, CAST(DATE_ID AS DATETIME))
      BETWEEN DATEADD(DAY,-10,GETDATE()) AND GETDATE()
GROUP BY DATE_ID, HOUR_ID
) AS F
ON A.DATE_ID = F.DATE_ID
AND A.HOUR_ID = F.HOUR_ID
"""

AVAIL_QUERY = """
SELECT 
    t1.DATE_ID,
    t1.Hour_id,
    t1.TAVAACC,
    t1.NUMTCHOFFSDCCH,
    t1.NUMTCHOFFPS,
    t1.TAVASCAN,
    t1.TNUCHCNT,
    t1.TDWNACC,
    t1.TDWNSCAN,
    t2.pmCellDowntimeAuto_3G,
    t2.pmCellDowntimeMan,
    t2.NOOFUTRANCELL,
    t3.pmcelldowntimeAuto_4G,
    t3.Eucells,
    t4.pmcelldowntimeAuto_5G AS pmCellDowntimeAuto_5G,
    t4.NOOFNRCELLDU AS NR_Cell_DU

FROM
    (SELECT 
        DATE_ID,
        hour_id,
        100*((TAVAACC/TAVASCAN))/(TNUCHCNT) AS KQI01,
        100*(1-(TDWNACC)/(TDWNSCAN)) AS AVAIL,
        SUM(CLTCH_TAVAACC) AS TAVAACC,
        AVG(CLTCH_TAVASCAN) AS TAVASCAN,
        SUM(CLTCH_TNUCHCNT) AS TNUCHCNT,
        SUM(DOWNTIME_TDWNACC) AS TDWNACC,
        SUM(DOWNTIME_TDWNSCAN) AS TDWNSCAN,
        SUM(CLTCH_NUMTCHOFFSDCCH) AS NUMTCHOFFSDCCH,
        SUM(CLTCH_NUMTCHOFFPS) AS NUMTCHOFFPS
    FROM 
        dc.DC_E_BSS_CELL_CS_raw
    WHERE DATEADD(HOUR, HOUR_ID, CAST(DATE_ID AS DATETIME))
          BETWEEN DATEADD(DAY,-10,GETDATE()) AND GETDATE()
    GROUP BY 
        DATE_ID, hour_id) AS t1

LEFT JOIN
    (SELECT 
        DATE_ID,
        hour_id,
        (1-(SUM(pmCellDowntimeAuto)/((COUNT(utrancell)/4.0)*(86400.0)))) * 100 AS G_3_Avail,
        SUM(pmCellDowntimeAuto) AS pmCellDowntimeAuto_3G,
        SUM(pmCellDowntimeMan) AS pmCellDowntimeMan,
        COUNT(utrancell)/4.0 AS NOOFUTRANCELL
    FROM 
        dc.DC_E_RAN_UCELL_raw
    WHERE DATEADD(HOUR, HOUR_ID, CAST(DATE_ID AS DATETIME))
          BETWEEN DATEADD(DAY,-10,GETDATE()) AND GETDATE()
    GROUP BY 
        DATE_ID, hour_id) AS t2
ON t1.DATE_ID = t2.DATE_ID AND t1.hour_ID = t2.hour_ID

LEFT JOIN
    (SELECT 
        DATE_ID,
        hour_id,
        100*(1-(SUM(pmcelldowntimeAuto)/((COUNT(eutrancellfdd)/4.0)*(86400.0)))) AS G_4_AVAIL,
        COUNT(eutrancellfdd)/4.0 AS Eucells,
        SUM(pmcelldowntimeAuto) AS pmcelldowntimeAuto_4G,
        SUM(pmcelldowntimeMan) AS pmcelldowntimeMan
    FROM 
        dc.DC_E_ERBS_EUTRANCELLFDD_raw
    WHERE DATEADD(HOUR, HOUR_ID, CAST(DATE_ID AS DATETIME))
          BETWEEN DATEADD(DAY,-10,GETDATE()) AND GETDATE()
    GROUP BY 
        DATE_ID, hour_id) AS t3
ON t1.DATE_ID = t3.DATE_ID AND t1.hour_ID = t3.hour_ID

LEFT JOIN
    (SELECT
        date_id,
        hour_id,
        SUM(pmcelldowntimeAuto) AS pmcelldowntimeAuto_5G,
        COUNT(NRCellDU)/4.0 AS NOOFNRCELLDU
    FROM dc.DC_E_NR_NRCELLDU_raw
    WHERE DATEADD(HOUR, HOUR_ID, CAST(DATE_ID AS DATETIME))
          BETWEEN DATEADD(DAY,-10,GETDATE()) AND GETDATE()
    GROUP BY date_id, hour_id) AS t4
ON t1.DATE_ID = t4.DATE_ID AND t1.hour_ID = t4.hour_ID
"""

# Daily roll-up (one row per DATE_ID). Cell counts use /96 (day granularity). Inserts only new DATE_IDs in app.py.
# OSS window: last 30 calendar days through yesterday (today is never included). At each 03:00 run, yesterday is
# the newest day; older days backfill if missing. Excludes today so partial-day data is not loaded.
AVAIL_DAILY_QUERY = """
SELECT
    t1.DATE_ID,
    t1.TAVAACC,
    t1.NUMTCHOFFSDCCH,
    t1.NUMTCHOFFPS,
    t1.TAVASCAN,
    t1.TNUCHCNT,
    t1.TDWNACC,
    t1.TDWNSCAN,
    t2.pmCellDowntimeAuto_W,
    t2.pmCellDowntimeMan,
    t2.NOOFUTRANCELL,
    t3.Eucells,
    t3.pmcelldowntimeAuto_LTE,
    t4.pmcelldowntimeAuto_NR,
    t4.NOOFNRCELLDU
FROM
    (SELECT
        DATE_ID,
        100 * ((TAVAACC / TAVASCAN)) / (TNUCHCNT) AS KQI01,
        100 * (1 - (TDWNACC) / (TDWNSCAN)) AS AVAIL,
        SUM(CLTCH_TAVAACC) AS TAVAACC,
        AVG(CLTCH_TAVASCAN) AS TAVASCAN,
        SUM(CLTCH_TNUCHCNT) AS TNUCHCNT,
        SUM(DOWNTIME_TDWNACC) AS TDWNACC,
        SUM(DOWNTIME_TDWNSCAN) AS TDWNSCAN,
        SUM(CLTCH_NUMTCHOFFSDCCH) AS NUMTCHOFFSDCCH,
        SUM(CLTCH_NUMTCHOFFPS) AS NUMTCHOFFPS
    FROM
        dc.DC_E_BSS_CELL_CS_raw
    WHERE
        CAST(DATE_ID AS DATE) >= CAST(DATEADD(DAY, -30, GETDATE()) AS DATE)
        AND CAST(DATE_ID AS DATE) <= CAST(DATEADD(DAY, -1, GETDATE()) AS DATE)
    GROUP BY
        DATE_ID) AS t1
LEFT JOIN
    (SELECT
        DATE_ID,
        (1 - SUM(pmCellDowntimeAuto) / (((NOOFUTRANCELL)) * (86400))) * 100 AS G_3_Avail,
        SUM(pmCellDowntimeAuto) AS pmCellDowntimeAuto_W,
        SUM(pmCellDowntimeMan) AS pmCellDowntimeMan,
        COUNT(utrancell) / 96 AS NOOFUTRANCELL
    FROM
        dc.DC_E_RAN_UCELL_raw
    WHERE
        CAST(DATE_ID AS DATE) >= CAST(DATEADD(DAY, -30, GETDATE()) AS DATE)
        AND CAST(DATE_ID AS DATE) <= CAST(DATEADD(DAY, -1, GETDATE()) AS DATE)
    GROUP BY
        DATE_ID) AS t2 ON t1.DATE_ID = t2.DATE_ID
LEFT JOIN
    (SELECT
        DATE_ID,
        100 * (1 - ((SUM(pmcelldowntimeAuto) / ((86400 * (Eucells)))))) AS G_4_AVAIL,
        COUNT(eutrancellfdd) / 96 AS Eucells,
        SUM(pmcelldowntimeAuto) AS pmcelldowntimeAuto_LTE,
        SUM(pmcelldowntimeMan) AS pmcelldowntimeMan
    FROM
        dc.DC_E_ERBS_EUTRANCELLFDD_raw
    WHERE
        CAST(DATE_ID AS DATE) >= CAST(DATEADD(DAY, -30, GETDATE()) AS DATE)
        AND CAST(DATE_ID AS DATE) <= CAST(DATEADD(DAY, -1, GETDATE()) AS DATE)
    GROUP BY
        DATE_ID) AS t3 ON t1.DATE_ID = t3.DATE_ID
LEFT JOIN
    (SELECT
        DATE_ID,
        SUM(pmcelldowntimeAuto) AS pmcelldowntimeAuto_NR,
        COUNT(NRCellDU) / 96 AS NOOFNRCELLDU
    FROM
        dc.DC_E_NR_NRCELLDU_raw
    WHERE
        CAST(DATE_ID AS DATE) >= CAST(DATEADD(DAY, -30, GETDATE()) AS DATE)
        AND CAST(DATE_ID AS DATE) <= CAST(DATEADD(DAY, -1, GETDATE()) AS DATE)
    GROUP BY
        DATE_ID) AS t4 ON t1.DATE_ID = t4.DATE_ID
"""

# Daily zonal availability (day tables). 03:00 ETL: last 180 days through yesterday on OSS; inserts new (DATE_ID, Zone) only.
ZONAL_AVAIL_DAILY_QUERY = """
WITH Zonal_2G AS (
    SELECT DATE_ID,
           CASE
                WHEN SUBSTRING(cell_name, 1, 3) IN ('DAR') THEN 'Dar Es Salaam'
                WHEN SUBSTRING(cell_name, 1, 3) IN ('TNG','MOR','MTR','LND','BGO') THEN 'Coastal'
                WHEN SUBSTRING(cell_name, 1, 3) IN ('ARU','MSH','SGD','DOD','MYR') THEN 'North'
                WHEN SUBSTRING(cell_name, 1, 3) IN ('IRI','SNG','MBY','RUK') THEN 'South'
                WHEN SUBSTRING(cell_name, 1, 3) IN ('ZNZ') THEN 'Zanzibar'
                WHEN SUBSTRING(cell_name, 1, 3) IN ('BKB','MWZ','KIG','MSM','TAB','SHY') THEN 'Lake'
                ELSE 'OTHER ZONE'
           END AS Zone_Name,
           100 * (1 - (SUM(DOWNTIME_TDWNACC) / NULLIF(SUM(DOWNTIME_TDWNSCAN), 0))) AS [2G_Avail]
    FROM dc.DC_E_BSS_CELL_CS_day
    WHERE CAST(DATE_ID AS DATE) >= CAST(DATEADD(DAY, -180, GETDATE()) AS DATE)
      AND CAST(DATE_ID AS DATE) <= CAST(DATEADD(DAY, -1, GETDATE()) AS DATE)
    GROUP BY DATE_ID, Zone_Name
),
Zonal_3G AS (
    SELECT DATE_ID,
           CASE
                WHEN SUBSTRING(utrancell, 1, 3) IN ('DAR') THEN 'Dar Es Salaam'
                WHEN SUBSTRING(utrancell, 1, 3) IN ('TNG','MOR','MTR','LND','BGO') THEN 'Coastal'
                WHEN SUBSTRING(utrancell, 1, 3) IN ('ARU','MSH','SGD','DOD','MYR') THEN 'North'
                WHEN SUBSTRING(utrancell, 1, 3) IN ('IRI','SNG','MBY','RUK') THEN 'South'
                WHEN SUBSTRING(utrancell, 1, 3) IN ('ZNZ') THEN 'Zanzibar'
                WHEN SUBSTRING(utrancell, 1, 3) IN ('BKB','MWZ','KIG','MSM','TAB','SHY') THEN 'Lake'
                ELSE 'OTHER ZONE'
           END AS Zone_Name,
           100 * (1 - (SUM(pmCellDowntimeAuto + pmCellDowntimeMan) / (86400.0 * NULLIF(COUNT(utrancell), 0)))) AS [3G_Avail]
    FROM dc.DC_E_RAN_UCELL_day
    WHERE CAST(DATE_ID AS DATE) >= CAST(DATEADD(DAY, -180, GETDATE()) AS DATE)
      AND CAST(DATE_ID AS DATE) <= CAST(DATEADD(DAY, -1, GETDATE()) AS DATE)
    GROUP BY DATE_ID, Zone_Name
),
Zonal_4G AS (
    SELECT DATE_ID,
           CASE
                WHEN SUBSTRING(eutrancellfdd, 1, 3) IN ('DAR') THEN 'Dar Es Salaam'
                WHEN SUBSTRING(eutrancellfdd, 1, 3) IN ('TNG','MOR','MTR','LND','BGO') THEN 'Coastal'
                WHEN SUBSTRING(eutrancellfdd, 1, 3) IN ('ARU','MSH','SGD','DOD','MYR') THEN 'North'
                WHEN SUBSTRING(eutrancellfdd, 1, 3) IN ('IRI','SNG','MBY','RUK') THEN 'South'
                WHEN SUBSTRING(eutrancellfdd, 1, 3) IN ('ZNZ') THEN 'Zanzibar'
                WHEN SUBSTRING(eutrancellfdd, 1, 3) IN ('BKB','MWZ','KIG','MSM','TAB','SHY') THEN 'Lake'
                ELSE 'OTHER ZONE'
           END AS Zone_Name,
           100 * (1 - (SUM(pmcelldowntimeAuto) / (NULLIF(COUNT(eutrancellfdd), 0) * 86400.0))) AS [4G_Avail]
    FROM dc.DC_E_ERBS_EUTRANCELLFDD_day
    WHERE CAST(DATE_ID AS DATE) >= CAST(DATEADD(DAY, -180, GETDATE()) AS DATE)
      AND CAST(DATE_ID AS DATE) <= CAST(DATEADD(DAY, -1, GETDATE()) AS DATE)
    GROUP BY DATE_ID, Zone_Name
)
SELECT
    COALESCE(g2.DATE_ID, g3.DATE_ID, g4.DATE_ID) AS DATE_ID,
    COALESCE(g2.Zone_Name, g3.Zone_Name, g4.Zone_Name) AS Zone,
    g2.[2G_Avail],
    g3.[3G_Avail],
    g4.[4G_Avail]
FROM Zonal_2G g2
FULL OUTER JOIN Zonal_3G g3
    ON g2.DATE_ID = g3.DATE_ID AND g2.Zone_Name = g3.Zone_Name
FULL OUTER JOIN Zonal_4G g4
    ON COALESCE(g2.DATE_ID, g3.DATE_ID) = g4.DATE_ID
    AND COALESCE(g2.Zone_Name, g3.Zone_Name) = g4.Zone_Name
WHERE COALESCE(g2.Zone_Name, g3.Zone_Name, g4.Zone_Name) NOT LIKE 'OTHER ZONE'
"""

# Hourly zonal availability (raw tables). Rolling 7 days on OSS; app inserts only new (DATE_ID, HOUR_ID, Zone).
ZONAL_AVAIL_HRLY_QUERY = """
WITH Zonal_2G AS (
    SELECT DATE_ID,
           HOUR_ID,
           CASE
                WHEN SUBSTRING(cell_name, 1, 3) IN ('DAR') THEN 'Dar Es Salaam'
                WHEN SUBSTRING(cell_name, 1, 3) IN ('TNG','MOR','MTR','LND','BGO') THEN 'Coastal'
                WHEN SUBSTRING(cell_name, 1, 3) IN ('ARU','MSH','SGD','DOD','MYR') THEN 'North'
                WHEN SUBSTRING(cell_name, 1, 3) IN ('IRI','SNG','MBY','RUK') THEN 'South'
                WHEN SUBSTRING(cell_name, 1, 3) IN ('ZNZ') THEN 'Zanzibar'
                WHEN SUBSTRING(cell_name, 1, 3) IN ('BKB','MWZ','KIG','MSM','TAB','SHY') THEN 'Lake'
                ELSE 'OTHER ZONE'
           END AS Zone_Name,
           100 * (1 - (SUM(DOWNTIME_TDWNACC) / NULLIF(SUM(DOWNTIME_TDWNSCAN), 0))) AS [2G_Avail]
    FROM dc.DC_E_BSS_CELL_CS_raw
    WHERE CAST(DATE_ID AS DATE) >= CAST(DATEADD(DAY, -7, GETDATE()) AS DATE)
    GROUP BY DATE_ID, HOUR_ID, Zone_Name
),
Zonal_3G AS (
    SELECT DATE_ID,
           HOUR_ID,
           CASE
                WHEN SUBSTRING(utrancell, 1, 3) IN ('DAR') THEN 'Dar Es Salaam'
                WHEN SUBSTRING(utrancell, 1, 3) IN ('TNG','MOR','MTR','LND','BGO') THEN 'Coastal'
                WHEN SUBSTRING(utrancell, 1, 3) IN ('ARU','MSH','SGD','DOD','MYR') THEN 'North'
                WHEN SUBSTRING(utrancell, 1, 3) IN ('IRI','SNG','MBY','RUK') THEN 'South'
                WHEN SUBSTRING(utrancell, 1, 3) IN ('ZNZ') THEN 'Zanzibar'
                WHEN SUBSTRING(utrancell, 1, 3) IN ('BKB','MWZ','KIG','MSM','TAB','SHY') THEN 'Lake'
                ELSE 'OTHER ZONE'
           END AS Zone_Name,
           100 * (1 - (SUM(pmCellDowntimeAuto + pmCellDowntimeMan) / (3600.0 * NULLIF(COUNT(utrancell), 0)))) AS [3G_Avail]
    FROM dc.DC_E_RAN_UCELL_raw
    WHERE CAST(DATE_ID AS DATE) >= CAST(DATEADD(DAY, -7, GETDATE()) AS DATE)
    GROUP BY DATE_ID, HOUR_ID, Zone_Name
),
Zonal_4G AS (
    SELECT DATE_ID,
           HOUR_ID,
           CASE
                WHEN SUBSTRING(eutrancellfdd, 1, 3) IN ('DAR') THEN 'Dar Es Salaam'
                WHEN SUBSTRING(eutrancellfdd, 1, 3) IN ('TNG','MOR','MTR','LND','BGO') THEN 'Coastal'
                WHEN SUBSTRING(eutrancellfdd, 1, 3) IN ('ARU','MSH','SGD','DOD','MYR') THEN 'North'
                WHEN SUBSTRING(eutrancellfdd, 1, 3) IN ('IRI','SNG','MBY','RUK') THEN 'South'
                WHEN SUBSTRING(eutrancellfdd, 1, 3) IN ('ZNZ') THEN 'Zanzibar'
                WHEN SUBSTRING(eutrancellfdd, 1, 3) IN ('BKB','MWZ','KIG','MSM','TAB','SHY') THEN 'Lake'
                ELSE 'OTHER ZONE'
           END AS Zone_Name,
           100 * (1 - (SUM(pmCellDowntimeAuto) / (NULLIF(COUNT(eutrancellfdd), 0) * 3600.0))) AS [4G_Avail]
    FROM dc.DC_E_ERBS_EUTRANCELLFDD_raw
    WHERE CAST(DATE_ID AS DATE) >= CAST(DATEADD(DAY, -7, GETDATE()) AS DATE)
    GROUP BY DATE_ID, HOUR_ID, Zone_Name
)
SELECT
    COALESCE(g2.DATE_ID, g3.DATE_ID, g4.DATE_ID) AS DATE_ID,
    COALESCE(g2.HOUR_ID, g3.HOUR_ID, g4.HOUR_ID) AS HOUR_ID,
    COALESCE(g2.Zone_Name, g3.Zone_Name, g4.Zone_Name) AS Zone,
    g2.[2G_Avail],
    g3.[3G_Avail],
    g4.[4G_Avail]
FROM Zonal_2G g2
FULL OUTER JOIN Zonal_3G g3
    ON g2.DATE_ID = g3.DATE_ID AND g2.HOUR_ID = g3.HOUR_ID AND g2.Zone_Name = g3.Zone_Name
FULL OUTER JOIN Zonal_4G g4
    ON COALESCE(g2.DATE_ID, g3.DATE_ID) = g4.DATE_ID
    AND COALESCE(g2.HOUR_ID, g3.HOUR_ID) = g4.HOUR_ID
    AND COALESCE(g2.Zone_Name, g3.Zone_Name) = g4.Zone_Name
WHERE COALESCE(g2.Zone_Name, g3.Zone_Name, g4.Zone_Name) NOT LIKE 'OTHER ZONE'
"""

IUB_QUERY = """
SELECT
    DATE_ID,
    HOUR_ID,
    RNC,
    REG,
    RBS,
    AVG(Iub_rejection_DL) AS Iub_rejection_DL,
    AVG(Iub_rejection_UL) AS Iub_rejection_UL,
    AVG(Frames_Too_Late) AS Frames_Too_Late,
    SUM(Dch_FramesTooEarly) AS Dch_FramesTooEarly,
    SUM(Dch_FramesTooLate) AS Dch_FramesTooLate,
    SUM(Dch_FramesReceived) AS pmDchFramesReceived,
    SUM(Dch_FramesLate) AS pmDchFramesLate,
    SUM(NoUlIubLimitEul) AS pmNoUlIubLimitEul,
    SUM(Dch_FramesCrcMismatch) AS pmDchFramesCrcMismatch,
    SUM(Dch_FramesOutOfSequenceDl) AS pmDchFramesOutOfSequenceDl,
    SUM(Hs_DataFramesLost) AS pmHsDataFramesLostSpi03,
    SUM(Hs_DataFramesReceived) AS pmHsDataFramesReceivedSpi03
FROM (
    SELECT
        DATE_ID,
        HOUR_ID,
        min_id,
        RNC,
        REG,
        RBS,
        Iub_rejection_DL,
        Iub_rejection_UL,
        Iub_Rejections_TOT,
        Frames_Too_Late,
        Dch_FramesTooEarly,
        Dch_FramesTooLate,
        Dch_FramesReceived,
        Dch_FramesLate,
        NoUlIubLimitEul,
        Dch_FramesCrcMismatch,
        Dch_FramesOutOfSequenceDl,
        Hs_DataFramesLost,
        Hs_DataFramesReceived,
        RANK() OVER (
            PARTITION BY DATE_ID, HOUR_ID, RBS
            ORDER BY Iub_Rejections_TOT DESC
        ) AS rnk
    FROM (
        SELECT
            DATE_ID,
            HOUR_ID,
            min_id,
            RNC,
            SUBSTRING(RBS, 1, 3) AS REG,
            RBS,
            AVG(pmCapAllocIubHsLimitingRatioSpi03) AS Iub_rejection_DL,
            AVG(pmEdchIubLimitingRatio) AS Iub_rejection_UL,
            SUM(pmCapAllocIubHsLimitingRatioSpi03 + pmEdchIubLimitingRatio) AS Iub_Rejections_TOT,
            100 * SUM(pmDchFramesTooLate) / (SUM(pmDchFramesReceived) * 1000) AS Frames_Too_Late,
            SUM(pmDchFramesTooEarly) AS Dch_FramesTooEarly,
            SUM(pmDchFramesTooLate) AS Dch_FramesTooLate,
            SUM(pmDchFramesReceived) AS Dch_FramesReceived,
            SUM(pmDchFramesLate) AS Dch_FramesLate,
            SUM(pmNoUlIubLimitEul) AS NoUlIubLimitEul,
            SUM(pmDchFramesCrcMismatch) AS Dch_FramesCrcMismatch,
            SUM(pmDchFramesOutOfSequenceDl) AS Dch_FramesOutOfSequenceDl,
            SUM(pmHsDataFramesLostSpi03) AS Hs_DataFramesLost,
            SUM(pmHsDataFramesReceivedSpi03) AS Hs_DataFramesReceived
        FROM dc.DC_E_RBS_IUBDATASTREAMS_raw
        WHERE DATE_ID = TODAY()
          AND HOUR_ID < HOUR(NOW())
        GROUP BY DATE_ID, HOUR_ID, min_id, RNC, SUBSTRING(RBS, 1, 3), RBS
    ) AS g
) AS a
WHERE rnk = 1
GROUP BY DATE_ID, HOUR_ID, RNC, REG, RBS
"""

IUB_DLY_QUERY = """
SELECT
    DATE_ID,
    RNC,
    REG,
    RBS,
    AVG(Iub_rejection_DL) AS Iub_rejection_DL,
    AVG(Iub_rejection_UL) AS Iub_rejection_UL,
    SUM(Dch_FramesTooEarly) AS Dch_FramesTooEarly,
    SUM(Dch_FramesTooLate) AS Dch_FramesTooLate,
    SUM(Dch_FramesReceived) AS pmDchFramesReceived,
    SUM(Dch_FramesLate) AS pmDchFramesLate,
    SUM(NoUlIubLimitEul) AS pmNoUlIubLimitEul,
    SUM(Dch_FramesCrcMismatch) AS pmDchFramesCrcMismatch,
    SUM(Dch_FramesOutOfSequenceDl) AS pmDchFramesOutOfSequenceDl,
    SUM(Hs_DataFramesLost) AS pmHsDataFramesLostSpi03,
    SUM(Hs_DataFramesReceived) AS pmHsDataFramesReceivedSpi03
FROM (
    SELECT
        DATE_ID,
        RNC,
        REG,
        RBS,
        Iub_rejection_DL,
        Iub_rejection_UL,
        Iub_Rejections_TOT,
        Dch_FramesTooEarly,
        Dch_FramesTooLate,
        Dch_FramesReceived,
        Dch_FramesLate,
        NoUlIubLimitEul,
        Dch_FramesCrcMismatch,
        Dch_FramesOutOfSequenceDl,
        Hs_DataFramesLost,
        Hs_DataFramesReceived,
        RANK() OVER (
            PARTITION BY DATE_ID, RBS
            ORDER BY Iub_Rejections_TOT DESC
        ) AS rnk
    FROM (
        SELECT
            DATE_ID,
            RNC,
            SUBSTRING(RBS, 1, 3) AS REG,
            RBS,
            AVG(pmCapAllocIubHsLimitingRatioSpi03) AS Iub_rejection_DL,
            AVG(pmEdchIubLimitingRatio) AS Iub_rejection_UL,
            SUM(pmCapAllocIubHsLimitingRatioSpi03 + pmEdchIubLimitingRatio) AS Iub_Rejections_TOT,
            SUM(pmDchFramesTooEarly) AS Dch_FramesTooEarly,
            SUM(pmDchFramesTooLate) AS Dch_FramesTooLate,
            SUM(pmDchFramesReceived) AS Dch_FramesReceived,
            SUM(pmDchFramesLate) AS Dch_FramesLate,
            SUM(pmNoUlIubLimitEul) AS NoUlIubLimitEul,
            SUM(pmDchFramesCrcMismatch) AS Dch_FramesCrcMismatch,
            SUM(pmDchFramesOutOfSequenceDl) AS Dch_FramesOutOfSequenceDl,
            SUM(pmHsDataFramesLostSpi03) AS Hs_DataFramesLost,
            SUM(pmHsDataFramesReceivedSpi03) AS Hs_DataFramesReceived
        FROM dc.DC_E_RBS_IUBDATASTREAMS_raw
        WHERE DATE_ID = TODAY() - 1
        GROUP BY DATE_ID, RNC, SUBSTRING(RBS, 1, 3), RBS
    ) AS g
) AS a
WHERE rnk = 1
GROUP BY DATE_ID, RNC, REG, RBS
"""

SITE_AVAIL_QUERY = """
SELECT
    t1.DATE_ID,
    t1.rbs AS RBS,
    t1.Avail_2G,
    t2.Avail_3G,
    t3.Avail_4G,
    t4.Avail_5G
FROM
    (SELECT
        DATE_ID,
        SUBSTRING(cell_name,1,6) AS rbs,
        100*((TAVAACC/TAVASCAN))/(TNUCHCNT) AS KQI01,
        100*(1-(TDWNACC)/(TDWNSCAN)) AS Avail_2G,
        SUM(CLTCH_TAVAACC) AS TAVAACC,
        AVG(CLTCH_TAVASCAN) AS TAVASCAN,
        SUM(CLTCH_TNUCHCNT) AS TNUCHCNT,
        SUM(DOWNTIME_TDWNACC) AS TDWNACC,
        SUM(DOWNTIME_TDWNSCAN) AS TDWNSCAN,
        SUM(CLTCH_NUMTCHOFFSDCCH) AS NUMTCHOFFSDCCH,
        SUM(CLTCH_NUMTCHOFFPS) AS NUMTCHOFFPS
    FROM dc.DC_E_BSS_CELL_CS_day
    WHERE DATE_ID >= TODAY()-1
    GROUP BY DATE_ID, SUBSTRING(cell_name,1,6)
    ) AS t1
LEFT JOIN
    (SELECT
        DATE_ID,
        SUBSTRING(utrancell,1,6) AS rbs,
        (1-(SUM(pmCellDowntimeAuto)/(COUNT(utrancell)*86400.0))) * 100 AS Avail_3G
    FROM dc.DC_E_RAN_UCELL_day
    WHERE DATE_ID >= TODAY()-1
    GROUP BY DATE_ID, SUBSTRING(utrancell,1,6)
    ) AS t2
    ON t1.DATE_ID = t2.DATE_ID AND t1.rbs = t2.rbs
LEFT JOIN
    (SELECT
        DATE_ID,
        SUBSTRING(eutrancellfdd,1,6) AS rbs,
        100*(1-(SUM(pmcelldowntimeAuto)/(86400.0*COUNT(eutrancellfdd)))) AS Avail_4G
    FROM dc.DC_E_ERBS_EUTRANCELLFDD_DAY
    WHERE DATE_ID >= TODAY()-1
    GROUP BY DATE_ID, SUBSTRING(eutrancellfdd,1,6)
    ) AS t3
    ON t1.DATE_ID = t3.DATE_ID AND t1.rbs = t3.rbs
LEFT JOIN
    (SELECT
        DATE_ID,
        SUBSTRING(NRCellDU,1,6) AS rbs,
        100*(1-(SUM(pmcelldowntimeAuto)/(86400.0*COUNT(NRCellDU)))) AS Avail_5G
    FROM dc.DC_E_NR_NRCELLDU_day
    WHERE DATE_ID >= TODAY()-1
    GROUP BY DATE_ID, SUBSTRING(NRCellDU,1,6)
    ) AS t4
    ON t1.DATE_ID = t4.DATE_ID AND t1.rbs = t4.rbs
"""

# Hourly per-site per-tech availability + RNA -> app.py reshapes to dbo.Site_Availability_Hourly (long format).
SITE_AVAIL_HOURLY_QUERY = """
SELECT
    t1.DATE_ID,
    t1.HOUR_ID,
    t1.rbs AS rbs,
    -- Numerators must allow 0 (no downtime => 100% avail). Only guard denominators against divide-by-zero.
    100.0 * (1.0 - (t1.TDWNACC / NULLIF(t1.TDWNSCAN, 0))) AS Avail_2G,
    100.0 * (1.0 - (t2.pmCellDowntimeAuto / NULLIF(3600.0 * t2.NOOFUTRANCELL, 0))) AS Avail_3G,
    100.0 * (1.0 - (t3.pmcelldowntimeAuto / NULLIF(3600.0 * t3.Eucells, 0))) AS Avail_4G,
    100.0 * (1.0 - (t4.pmcelldowntimeAuto / NULLIF(3600.0 * t4.NOOFNRCELLDU, 0))) AS Avail_5G,
    100.0 * (1.0 - (
        (t1.TDWNACC + t2.pmCellDowntimeAuto + t3.pmcelldowntimeAuto)
        / NULLIF(t1.TDWNSCAN + 3600.0 * (t2.NOOFUTRANCELL + t3.Eucells), 0)
    )) AS RNA
FROM
    (SELECT
        DATE_ID,
        HOUR_ID,
        SUBSTRING(cell_name, 1, 6) AS rbs,
        SUM(DOWNTIME_TDWNACC) AS TDWNACC,
        SUM(DOWNTIME_TDWNSCAN) AS TDWNSCAN
    FROM dc.DC_E_BSS_CELL_CS_raw
    WHERE DATE_ID = TODAY()
    GROUP BY DATE_ID, HOUR_ID, SUBSTRING(cell_name, 1, 6)
    ) AS t1
LEFT JOIN
    (SELECT
        DATE_ID,
        HOUR_ID,
        SUBSTRING(utrancell, 1, 6) AS rbs,
        SUM(pmCellDowntimeAuto) AS pmCellDowntimeAuto,
        SUM(pmCellDowntimeMan) AS pmCellDowntimeMan,
        COUNT(utrancell) / 4.0 AS NOOFUTRANCELL
    FROM dc.DC_E_RAN_UCELL_raw
    WHERE DATE_ID = TODAY()
    GROUP BY DATE_ID, HOUR_ID, SUBSTRING(utrancell, 1, 6)
    ) AS t2
    ON t1.DATE_ID = t2.DATE_ID AND t1.HOUR_ID = t2.HOUR_ID AND t1.rbs = t2.rbs
LEFT JOIN
    (SELECT
        DATE_ID,
        HOUR_ID,
        SUBSTRING(eutrancellfdd, 1, 6) AS rbs,
        COUNT(eutrancellfdd) / 4.0 AS Eucells,
        SUM(pmcelldowntimeAuto) AS pmcelldowntimeAuto,
        SUM(pmcelldowntimeMan) AS pmcelldowntimeMan
    FROM dc.DC_E_ERBS_EUTRANCELLFDD_raw
    WHERE DATE_ID = TODAY()
    GROUP BY DATE_ID, HOUR_ID, SUBSTRING(eutrancellfdd, 1, 6)
    ) AS t3
    ON t1.DATE_ID = t3.DATE_ID AND t1.HOUR_ID = t3.HOUR_ID AND t1.rbs = t3.rbs
LEFT JOIN
    (SELECT
        DATE_ID,
        HOUR_ID,
        SUBSTRING(NRCellDU, 1, 6) AS rbs,
        SUM(pmcelldowntimeAuto) AS pmcelldowntimeAuto,
        SUM(pmcelldowntimeMan) AS pmcelldowntimeMan,
        COUNT(NRCellDU) / 4.0 AS NOOFNRCELLDU
    FROM dc.DC_E_NR_NRCELLDU_raw
    WHERE DATE_ID = TODAY()
    GROUP BY DATE_ID, HOUR_ID, SUBSTRING(NRCellDU, 1, 6)
    ) AS t4
    ON t1.DATE_ID = t4.DATE_ID AND t1.HOUR_ID = t4.HOUR_ID AND t1.rbs = t4.rbs
"""

AVAILABILITY_ACCUMULATIVE = """
SELECT
    t1.DATE_ID,
    100 * (1 - (t1.TDWNACC / NULLIF(t1.TDWNSCAN, 0))) AS [2G_Avail],
    100 * (1 - (t2.pmCellDowntimeAuto / NULLIF((3600.0 * t2.NOOFUTRANCELL), 0))) AS [3G_Avail],
    100 * (1 - (t3.pmcelldowntimeAuto / NULLIF((3600.0 * t3.Eucells), 0))) AS [4G_Avail],
    100 * (1 - (t4.pmcelldowntimeAuto / NULLIF((3600.0 * t4.NOOFNRCELLDU), 0))) AS [5G_Avail],
    100 * (
        1 - (
            (t1.TDWNACC + t2.pmCellDowntimeAuto + t3.pmcelldowntimeAuto + t4.pmcelldowntimeAuto)
            / NULLIF((t1.TDWNSCAN + 3600.0 * (t2.NOOFUTRANCELL + t3.Eucells + t4.NOOFNRCELLDU)), 0)
        )
    ) AS RNA
FROM
    (SELECT
        DATE_ID,
        SUM(DOWNTIME_TDWNACC) AS TDWNACC,
        SUM(DOWNTIME_TDWNSCAN) AS TDWNSCAN
    FROM dc.DC_E_BSS_CELL_CS_raw
    WHERE DATE_ID = TODAY()
    GROUP BY DATE_ID) AS t1
LEFT JOIN
    (SELECT
        DATE_ID,
        SUM(pmCellDowntimeAuto) AS pmCellDowntimeAuto,
        SUM(pmCellDowntimeMan) AS pmCellDowntimeMan,
        COUNT(utrancell) / 4.0 AS NOOFUTRANCELL
    FROM dc.DC_E_RAN_UCELL_raw
    WHERE DATE_ID = TODAY()
    GROUP BY DATE_ID) AS t2 ON t1.DATE_ID = t2.DATE_ID
LEFT JOIN
    (SELECT
        DATE_ID,
        COUNT(eutrancellfdd) / 4.0 AS Eucells,
        SUM(pmcelldowntimeAuto) AS pmcelldowntimeAuto,
        SUM(pmcelldowntimeMan) AS pmcelldowntimeMan
    FROM dc.DC_E_ERBS_EUTRANCELLFDD_raw
    WHERE DATE_ID = TODAY()
    GROUP BY DATE_ID) AS t3 ON t1.DATE_ID = t3.DATE_ID
LEFT JOIN
    (SELECT
        DATE_ID,
        SUM(pmcelldowntimeAuto) AS pmcelldowntimeAuto,
        SUM(pmcelldowntimeMan) AS pmcelldowntimeMan,
        COUNT(NRCellDU) / 4.0 AS NOOFNRCELLDU
    FROM dc.DC_E_NR_NRCELLDU_raw
    WHERE DATE_ID = TODAY()
    GROUP BY DATE_ID) AS t4 ON t1.DATE_ID = t4.DATE_ID
"""