# EV Charging Data Dictionary

This document is injected into every LLM prompt so the SQL agent understands column meanings, metric formulas, join rules, and guardrails.

---

EV Charging Buckets Table Data Dictionary

SQL Agent Reference for Daily Charger-Level Metrics

# 1. Purpose

This document explains the buckets table so an LLM-based EV SQL agent can correctly interpret columns, build SQL, and calculate common EV charging metrics. The buckets table is the daily charger-level source.

# 2. Table Grain and Join Keys

# 3. Buckets Column Dictionary

# 4. Core Derived Metrics for SQL Agent

Use these formulas when users ask for sessions, failed sessions, utilization, charging length, retry sessions, and first time success charge.

# 5. Standard SQL Aggregation Template

SELECT
  network,
  date,
  SUM(ccs_successful_count + cha_successful_count + nacs_successful_count) AS sessions,
  SUM(ccs_failed_count + cha_failed_count + nacs_failed_count) AS failed_sessions,
  SUM(
      ccs_successful_count + ccs_failed_count
    + cha_successful_count + cha_failed_count
    + nacs_successful_count + nacs_failed_count
  ) AS total_sessions,
  SUM(retry_success_ccs_count + retry_success_cha_count + retry_success_nacs_count) AS retry_sessions,
  SUM(
      ccs_success_charge + ccs_failed_charge
    + cha_success_charge + cha_failed_charge
    + nacs_success_charge + nacs_failed_charge
  ) AS charge_total_seconds,
  SUM(ccs_success_charge + cha_success_charge + nacs_success_charge) / 60.0 AS charge_total_success_minutes,
  SUM(open_secs) AS open_seconds,
  SUM(
      ccs_success_charge + ccs_failed_charge
    + cha_success_charge + cha_failed_charge
    + nacs_success_charge + nacs_failed_charge
  ) / NULLIF(SUM(open_secs), 0) AS utilization,
  (SUM(ccs_success_charge + cha_success_charge + nacs_success_charge) / 60.0)
    / NULLIF(SUM(ccs_successful_count + cha_successful_count + nacs_successful_count), 0) AS charging_len_minutes,
  SUM(
      ccs_successful_count + ccs_failed_count
    + cha_successful_count + cha_failed_count
    + nacs_successful_count + nacs_failed_count
  ) - SUM(retry_success_ccs_count + retry_success_cha_count + retry_success_nacs_count) AS first_time_success_charge
FROM buckets
GROUP BY network, date;

# 6. Reliability / CHX Logic Translated to Buckets

CHX is a weighted health score from 0 to 100. It combines success rates, retry behavior, detected downtime, and inferred downtime. The logic below maps the unit_aggs CHX calculation to buckets columns.

## CHX Weights

Retry component: 0.1 on (1 - retry_pct).

CCS + NACS success component: 0.3 when CHA activity exists.

CHA success component: 0.1 when CHA activity exists.

If no CHA activity exists, set CCS + NACS success weight to 0.4 and CHA weight to 0.

Detected downtime component: 0.25 on (1 - detected_downtime_plug1 / open_secs).

Inferred downtime component: 0.25 on (1 - inferred_downtime_plug1 / open_secs).

## CHX Early Exit Rules

If open_secs = 0, CHX = 0.

If no session activity and detected downtime share across plug 1 plus plug 2 is greater than 0.1, CHX = 0.

If no session activity and inferred downtime share across plug 1 plus plug 2 is greater than 0.1, CHX = 0.

If there are no successful sessions but there are failed sessions, CHX = 0.

## CHX Formula

CHX = (
    ((1 - retry_pct) * 0.1)
  + (ccs_nacs_success_pct * ccs_success_weight)
  + (cha_success_pct * cha_success_weight)
  + ((1 - detected_downtime_plug1 / open_secs) * 0.25)
  + ((1 - inferred_downtime_plug1 / open_secs) * 0.25)
) * 100

# 7. SQL Agent Rules and Guardrails

Use ccs_successful_count, cha_successful_count, and nacs_successful_count when the user asks for session counts.

Use ccs_success_charge, cha_success_charge, and nacs_success_charge when the user asks for charging time or occupied seconds.

Use NULLIF in denominators to avoid divide-by-zero errors.

charge_total and open_secs are in seconds. Convert to minutes or hours only when requested or needed for average duration.

Utilization from buckets should be calculated as total occupied charging seconds divided by open seconds. Multiply by 100 when the user asks for utilization percent.

Do not sum percentages. Recompute percentages from summed numerators and denominators.

For station-level analysis, join buckets to the metadata/location table using charger_id and network, then aggregate carefully to avoid double counting.

Session duration bin columns are counts, not seconds.

Morning, midday, and evening totals are time-of-day occupied seconds based on local charger timezone.



| Item | Definition |
| --- | --- |
| Grain | One row per charger_id, network, and date. |
| Main keys | charger_id, network, date. |
| Aggregation level | Daily charger-level aggregation. |



| Group | Column | Type | SQL agent meaning |
| --- | --- | --- | --- |
| Metadata | network | varchar | Public charging network brand or provider for the charger. |
| Metadata | charger_id | varchar | Network-assigned unique charger/unit identifier. |
| Metadata | date | date | Calendar date for the daily aggregation record. |
| Metadata | status | varchar | Daily status or data quality flag for the charger/date. |
| Session counts | ccs_successful_count | int | Count of successful CCS charging sessions. |
| Session counts | cha_successful_count | int | Count of successful CHAdeMO charging sessions. |
| Session counts | nacs_successful_count | int | Count of successful NACS charging sessions. |
| Session counts | ccs_failed_count | int | Count of failed CCS charging sessions or failed charging attempts. |
| Session counts | cha_failed_count | int | Count of failed CHAdeMO charging sessions or failed charging attempts. |
| Session counts | nacs_failed_count | int | Count of failed NACS charging sessions or failed charging attempts. |
| Session counts | ccs_replug_count | int | Count of successful CCS sessions that involved a replug event. |
| Session counts | retry_success_ccs_count | int | Count of successful CCS sessions that required retry behavior before successful initiation. |
| Session counts | retry_success_cha_count | int | Count of successful CHAdeMO sessions that required retry behavior before successful initiation. |
| Session counts | retry_success_nacs_count | int | Count of successful NACS sessions that required retry behavior before successful initiation. |
| Charging duration totals in seconds | ccs_success_charge | int | Total CCS seconds occupied by successful charging sessions. Used in charge_total_success and charging length calculations. |
| Charging duration totals in seconds | cha_success_charge | int | Total CHAdeMO seconds occupied by successful charging sessions. |
| Charging duration totals in seconds | nacs_success_charge | int | Total NACS seconds occupied by successful charging sessions. |
| Charging duration totals in seconds | ccs_failed_charge | int | Total CCS seconds occupied by failed charging sessions. |
| Charging duration totals in seconds | cha_failed_charge | int | Total CHAdeMO seconds occupied by failed charging sessions. |
| Charging duration totals in seconds | nacs_failed_charge | int | Total NACS seconds occupied by failed charging sessions. |
| Charging duration totals in seconds | ccs_success_charge_only | int | Subset of successful CCS charge time that represents only active charging time, excluding pre-charge or post-charge overhead when available. |
| Charging duration totals in seconds | cha_success_charge_only | int | Subset of successful CHAdeMO charge time that represents only active charging time. |
| Charging duration totals in seconds | nacs_success_charge_only | int | Subset of successful NACS charge time that represents only active charging time. |
| Availability and downtime | avail_count | int | Count of intervals where the charger was available or operational. |
| Availability and downtime | fault_count | int | Count of intervals where the charger reported a fault or down state. |
| Availability and downtime | open_secs | int | Total seconds the charger was considered open/available for the day. Use as the denominator for utilization and downtime normalization. |
| Availability and downtime | detected_downtime_plug1 | int | Seconds plug 1 explicitly reported as unavailable or down. |
| Availability and downtime | detected_downtime_plug2 | int | Seconds plug 2 explicitly reported as unavailable or down. |
| Availability and downtime | inferred_downtime_plug1 | int | Seconds plug 1 inferred as down by the internal inference algorithm. |
| Availability and downtime | inferred_downtime_plug2 | int | Seconds plug 2 inferred as down by the internal inference algorithm. |
| Small and large charge counts | ccs_smallcharge_count | int | Count of short or small CCS sessions based on internal threshold logic. |
| Small and large charge counts | cha_smallcharge_count | int | Count of short or small CHAdeMO sessions based on internal threshold logic. |
| Small and large charge counts | nacs_smallcharge_count | int | Count of short or small NACS sessions based on internal threshold logic. |
| Small and large charge counts | ccs_large_charge_count | int | Count of long or large CCS sessions based on internal threshold logic. |
| Small and large charge counts | cha_large_charge_count | int | Count of long or large CHAdeMO sessions based on internal threshold logic. |
| Small and large charge counts | nacs_large_charge_count | int | Count of long or large NACS sessions based on internal threshold logic. |
| Small and large charge counts | ccs_large_charge_total | int | Total CCS seconds associated with large charge sessions. |
| Small and large charge counts | cha_large_charge_total | int | Total CHAdeMO seconds associated with large charge sessions. |
| Small and large charge counts | nacs_large_charge_total | int | Total NACS seconds associated with large charge sessions. |
| Time of day totals in seconds | ccs_morning_charge_total | int | Total CCS charging or attempted charging seconds from 5:00 AM to 10:59:59 AM local time. |
| Time of day totals in seconds | cha_morning_charge_total | int | Total CHAdeMO charging or attempted charging seconds from 5:00 AM to 10:59:59 AM local time. |
| Time of day totals in seconds | nacs_morning_charge_total | int | Total NACS charging or attempted charging seconds from 5:00 AM to 10:59:59 AM local time. |
| Time of day totals in seconds | ccs_midday_charge_total | int | Total CCS charging or attempted charging seconds from 11:00 AM to 5:59:59 PM local time. |
| Time of day totals in seconds | cha_midday_charge_total | int | Total CHAdeMO charging or attempted charging seconds from 11:00 AM to 5:59:59 PM local time. |
| Time of day totals in seconds | nacs_midday_charge_total | int | Total NACS charging or attempted charging seconds from 11:00 AM to 5:59:59 PM local time. |
| Time of day totals in seconds | ccs_evening_charge_total | int | Total CCS charging or attempted charging seconds from 6:00 PM to 10:59:59 PM local time. |
| Time of day totals in seconds | cha_evening_charge_total | int | Total CHAdeMO charging or attempted charging seconds from 6:00 PM to 10:59:59 PM local time. |
| Time of day totals in seconds | nacs_evening_charge_total | int | Total NACS charging or attempted charging seconds from 6:00 PM to 10:59:59 PM local time. |
| Session duration bins | ccs_bin_1 | int | Count of CCS sessions with duration truncated to 1 minute(s). |
| Session duration bins | ccs_bin_2 | int | Count of CCS sessions with duration truncated to 2 minute(s). |
| Session duration bins | ccs_bin_3 | int | Count of CCS sessions with duration truncated to 3 minute(s). |
| Session duration bins | ccs_bin_4 | int | Count of CCS sessions with duration truncated to 4 minute(s). |
| Session duration bins | ccs_bin_5 | int | Count of CCS sessions with duration truncated to 5 minute(s). |
| Session duration bins | ccs_bin_6 | int | Count of CCS sessions with duration truncated to 6 minute(s). |
| Session duration bins | ccs_bin_7 | int | Count of CCS sessions with duration truncated to 7 minute(s). |
| Session duration bins | ccs_bin_8 | int | Count of CCS sessions with duration truncated to 8 minute(s). |
| Session duration bins | ccs_bin_9 | int | Count of CCS sessions with duration truncated to 9 minute(s). |
| Session duration bins | ccs_bin_10 | int | Count of CCS sessions lasting 10 to 19 minutes. |
| Session duration bins | ccs_bin_20 | int | Count of CCS sessions lasting 20 to 29 minutes. |
| Session duration bins | ccs_bin_30 | int | Count of CCS sessions lasting 30 to 39 minutes. |
| Session duration bins | ccs_bin_40 | int | Count of CCS sessions lasting 40 to 49 minutes. |
| Session duration bins | ccs_bin_50 | int | Count of CCS sessions lasting 50 to 59 minutes. |
| Session duration bins | ccs_bin_60 | int | Count of CCS sessions lasting 60 to 74 minutes. |
| Session duration bins | ccs_bin_75 | int | Count of CCS sessions lasting 75 to 89 minutes. |
| Session duration bins | ccs_bin_90 | int | Count of CCS sessions lasting 90 to 119 minutes. |
| Session duration bins | ccs_bin_120 | int | Count of CCS sessions lasting 120+ minutes. |
| Session duration bins | cha_bin_1 | int | Count of CHAdeMO sessions with duration truncated to 1 minute(s). |
| Session duration bins | cha_bin_2 | int | Count of CHAdeMO sessions with duration truncated to 2 minute(s). |
| Session duration bins | cha_bin_3 | int | Count of CHAdeMO sessions with duration truncated to 3 minute(s). |
| Session duration bins | cha_bin_4 | int | Count of CHAdeMO sessions with duration truncated to 4 minute(s). |
| Session duration bins | cha_bin_5 | int | Count of CHAdeMO sessions with duration truncated to 5 minute(s). |
| Session duration bins | cha_bin_6 | int | Count of CHAdeMO sessions with duration truncated to 6 minute(s). |
| Session duration bins | cha_bin_7 | int | Count of CHAdeMO sessions with duration truncated to 7 minute(s). |
| Session duration bins | cha_bin_8 | int | Count of CHAdeMO sessions with duration truncated to 8 minute(s). |
| Session duration bins | cha_bin_9 | int | Count of CHAdeMO sessions with duration truncated to 9 minute(s). |
| Session duration bins | cha_bin_10 | int | Count of CHAdeMO sessions lasting 10 to 19 minutes. |
| Session duration bins | cha_bin_20 | int | Count of CHAdeMO sessions lasting 20 to 29 minutes. |
| Session duration bins | cha_bin_30 | int | Count of CHAdeMO sessions lasting 30 to 39 minutes. |
| Session duration bins | cha_bin_40 | int | Count of CHAdeMO sessions lasting 40 to 49 minutes. |
| Session duration bins | cha_bin_50 | int | Count of CHAdeMO sessions lasting 50 to 59 minutes. |
| Session duration bins | cha_bin_60 | int | Count of CHAdeMO sessions lasting 60 to 74 minutes. |
| Session duration bins | cha_bin_75 | int | Count of CHAdeMO sessions lasting 75 to 89 minutes. |
| Session duration bins | cha_bin_90 | int | Count of CHAdeMO sessions lasting 90 to 119 minutes. |
| Session duration bins | cha_bin_120 | int | Count of CHAdeMO sessions lasting 120+ minutes. |



| Metric | Formula | Meaning |
| --- | --- | --- |
| sessions | SUM(ccs_successful_count + cha_successful_count + nacs_successful_count) | Total successful sessions across CCS, CHAdeMO, and NACS. |
| failed_sessions | SUM(ccs_failed_count + cha_failed_count + nacs_failed_count) | Total failed sessions across CCS, CHAdeMO, and NACS. |
| total_sessions | SUM(ccs_successful_count + ccs_failed_count + cha_successful_count + cha_failed_count + nacs_successful_count + nacs_failed_count) | Successful plus failed session count. |
| retry_sessions | SUM(retry_success_ccs_count + retry_success_cha_count + retry_success_nacs_count) | Successful sessions that involved retry behavior. |
| charge_total | SUM(ccs_success_charge + ccs_failed_charge + cha_success_charge + cha_failed_charge + nacs_success_charge + nacs_failed_charge) | Total occupied charging seconds, including successful and failed sessions. |
| charge_total_success_minutes | SUM(ccs_success_charge + cha_success_charge + nacs_success_charge) / 60.0 | Successful occupied charging time converted from seconds to minutes. |
| open_seconds | SUM(open_secs) | Total available/open seconds. |
| utilization | charge_total / open_seconds | Share of available/open time occupied by successful or failed charging. Multiply by 100 for percent. |
| charging_len | charge_total_success_minutes / sessions | Average successful charging length in minutes per successful session. |
| first_time_success_charge | total_sessions - retry_sessions | Count of sessions that did not require retry behavior, based on total sessions minus retry sessions. |
| first_time_success_rate | (total_sessions - retry_sessions) / total_sessions | Share of sessions without retry behavior. Use NULLIF(total_sessions, 0). |



| Component | Buckets expression | Notes |
| --- | --- | --- |
| CCS + NACS success pct | (ccs_successful_count + nacs_successful_count) / (ccs_successful_count + nacs_successful_count + ccs_failed_count + nacs_failed_count) | If no CCS/NACS success or failure activity exists, treat as 1.0. |
| CHA success pct | cha_successful_count / (cha_successful_count + cha_failed_count) | If no CHA activity exists, treat as 1.0. |
| Retry pct | (retry_success_ccs_count + retry_success_cha_count + retry_success_nacs_count) / (ccs_successful_count + cha_successful_count + nacs_successful_count) | If no successful sessions exist, treat as 0. |
| Detected downtime share plug 1 | detected_downtime_plug1 / open_secs | Weighted formula currently uses plug 1 only. |
| Inferred downtime share plug 1 | inferred_downtime_plug1 / open_secs | Weighted formula currently uses plug 1 only. |
| Detected downtime early exit | (detected_downtime_plug1 + detected_downtime_plug2) / open_secs | Early exit checks both plug 1 and plug 2. |
| Inferred downtime early exit | (inferred_downtime_plug1 + inferred_downtime_plug2) / open_secs | Early exit checks both plug 1 and plug 2. |

---

EV Charging Metadata Table - SQL Agent Data Dictionary

Station, charger, network, connector, power, location, and opening-date reference layer

Purpose: This document explains the metadata table for an EV SQL agent. Use this table whenever the user asks about station counts, charger counts, ports, connector mix, power level, location, geography, network footprint, opening trends, active/closed status, or NEVI/funding-related stations.

# 1. Table Grain and Join Keys

# 2. Column Definitions

# 3. Derived Metrics and Common Formulas

# 4. Example SQL Patterns

## 4.1 Active station, charger, and port count

SELECT
  COUNT(DISTINCT station) AS stations,
  COUNT(DISTINCT CONCAT(network, '-', charger_id)) AS chargers,
  SUM(ports) AS ports
FROM metadata
WHERE metadata_status = 'active';

## 4.2 Monthly charger openings

SELECT
  month_date,
  COUNT(DISTINCT CONCAT(md_network, '-', charger_id)) AS opened_chargers,
  SUM(ports) AS opened_ports
FROM metadata
WHERE OpenDate IS NOT NULL
GROUP BY month_date
ORDER BY month_date;

## 4.3 Cumulative ports by OpenDate

WITH daily_openings AS (
  SELECT
    OpenDate,
    SUM(ports) AS opened_ports
  FROM metadata
  WHERE OpenDate IS NOT NULL
  GROUP BY OpenDate
)
SELECT
  OpenDate,
  opened_ports,
  SUM(opened_ports) OVER (ORDER BY OpenDate) AS cumulative_ports
FROM daily_openings
ORDER BY OpenDate;

## 4.4 Station first-open date for cumulative station counts

WITH station_first_open AS (
  SELECT
    station,
    MIN(OpenDate) AS station_open_date
  FROM metadata
  WHERE OpenDate IS NOT NULL
  GROUP BY station
), daily_station_openings AS (
  SELECT
    station_open_date,
    COUNT(*) AS opened_stations
  FROM station_first_open
  GROUP BY station_open_date
)
SELECT
  station_open_date,
  opened_stations,
  SUM(opened_stations) OVER (ORDER BY station_open_date) AS cumulative_stations
FROM daily_station_openings
ORDER BY station_open_date;

# 5. Guardrails for the LLM / SQL Agent

# 6. Relationship to Other Tables

# 7. Agent Summary

The metadata table is the infrastructure reference table. It tells the SQL agent where a charger is, which station it belongs to, which network/subnetwork it belongs to, what connectors and ports it has, how powerful it is, when it opened, and whether it is active/closed/coming soon. Use it as the dimension table for location, station, charger, network, connector, power, funding, and opening-date questions.



| Concept | SQL Agent Guidance |
| --- | --- |
| Table grain | One row per station + charger_id + network. A station is an EV charging site/location. A station can contain multiple chargers, so the same station can appear in multiple rows with different charger_id values. |
| Primary charger key | charger_id + md_network. Use both fields together for charger-level joins because charger_id may not be globally unique across networks. |
| Station/site key | station. Use COUNT(DISTINCT station) for site-level station counts. |
| Network hierarchy | network is the final reporting network. If subd_network is present, network uses subd_network; otherwise network uses md_network. md_network is the parent network. subd_network may be NULL. |
| Recommended join to buckets | metadata.charger_id = buckets.charger_id AND metadata.md_network = buckets.network |



| Column | Type | Plain-English Meaning / Agent Guidance |
| --- | --- | --- |
| charger_id | varchar | Network-assigned unique charger/unit identifier. Use with network for charger-level joins to buckets or unit_aggs. |
| station | varchar / int | Station or site identifier. Represents an EV charging location. Multiple charger_id values can belong to the same station. |
| network | varchar | Final reporting network used in analytics. If subd_network is present, network takes subd_network; otherwise it takes md_network. |
| md_network | varchar | Parent network name from metadata. Use this when the user specifically asks for parent network rollups. |
| subd_network | varchar | Subnetwork name. Can be NULL. When present, it is usually used as the reporting network. |
| street | varchar | Street address of the charger or station. |
| city | varchar | City where the charger is located. |
| state | varchar | State/province abbreviation. Examples: TX, CA, NY, ON. |
| zip | varchar | ZIP or postal code. |
| country | varchar(2) | Two-character country code. Current values are mainly US and CA. |
| msa | varchar | Metro/market grouping such as MSA/CMA where available. Useful for regional benchmarking. |
| lat | decimal | Latitude of the charger/station location. |
| lon | decimal | Longitude of the charger/station location. |
| ports | int | Number of usable charging ports on the charger. Minimum is usually 1. Can be greater than 1 if the charger supports dual charging. |
| ccs_count | int | Number of CCS connectors on the charger. |
| nacs_count | int | Number of NACS/J3400 connectors on the charger. |
| chademo_count | int | Number of CHAdeMO connectors on the charger. |
| ccs_on_tesla | int / boolean-like | For Tesla network chargers, indicates CCS support for non-Tesla vehicles. A value greater than 0 indicates support. |
| tesla_adapter_on_non_tesla_network | int / boolean-like | Indicates whether a non-Tesla network charger supports Tesla/NACS adapter access. |
| max_socket_power | decimal | Maximum branded socket power for the charger. Use this as the default charger power/capacity field. |
| min_socket_power | decimal | Minimum branded socket power for the charger. |
| OpenDate | date | Primary charger opening date. Use this for opening-date, growth, cumulative charger/station, and cohort analysis. |
| month_date | date | Month derived from OpenDate. Useful for monthly opening/cohort analysis. |
| quarter_date | varchar / date | Quarter derived from OpenDate. Useful for quarterly opening/cohort analysis. |
| md_OpenDate | date | Opening date from metadata2 source. Usually not important unless comparing source-specific open dates. |
| afdc_OpenDate | date | Opening date from AFDC source. Usually not important unless comparing source-specific open dates. |
| last_updated | date | Last metadata update date. Can be NULL. Usually not important for most analytics. |
| metadata_status | varchar | Current metadata status. Common values include active, closed, and comingsoon. |
| source | varchar | Source of the metadata record, such as afdc or metadata. Usually not important unless the user asks about source lineage. |
| funding | varchar | Funding source/category. Use this only when the user asks about NEVI or funding-related stations. |
| afdc_start_date | date | AFDC-related start date. Usually not important for SQL agent analysis. |
| afdc_status | varchar | AFDC status field. Usually not important unless specifically requested. |



| Metric | Formula / SQL Pattern | Notes |
| --- | --- | --- |
| Station count | COUNT(DISTINCT station) | Use for number of EV charging sites. This is site-level, not charger-level. |
| Charger count | COUNT(DISTINCT CONCAT(network, '-', charger_id)) | Use for number of chargers/charging units. Use network + charger_id to avoid collisions. |
| Port count | SUM(ports) | Use for total charging port capacity. Ports can be greater than 1 for dual-charging units. |
| CCS connector count | SUM(ccs_count) | Total CCS connectors. |
| NACS connector count | SUM(nacs_count) | Total NACS/J3400 connectors. |
| CHAdeMO connector count | SUM(chademo_count) | Total CHAdeMO connectors. |
| Total connector count | SUM(ccs_count + nacs_count + chademo_count) | Use when the user asks for total connectors, not ports. |
| Max branded power | MAX(max_socket_power) | Use when the user asks highest power available. |
| Average max power | AVG(max_socket_power) | Use for average charger power, excluding NULL values by default. |
| Monthly openings | GROUP BY month_date | Use month_date, which is derived from OpenDate. |
| Quarterly openings | GROUP BY quarter_date | Use quarter_date, which is derived from OpenDate. |
| Cumulative ports by OpenDate | SUM(SUM(ports)) OVER (ORDER BY OpenDate) | Use for cumulative infrastructure growth. |
| Cumulative chargers by OpenDate | SUM(COUNT(DISTINCT CONCAT(network, '-', charger_id))) OVER (ORDER BY OpenDate) | Use for cumulative charger growth. |
| Cumulative stations by OpenDate | Use station first-open date, then cumulative COUNT(DISTINCT station) | Do not count the same station multiple times when it has multiple chargers. |



| Guardrail | Instruction |
| --- | --- |
| Station vs charger | Do not confuse station with charger_id. A station is a site; a charger is a unit at that site. Use COUNT(DISTINCT station) for sites and COUNT(DISTINCT md_network + charger_id) for chargers. |
| Join keys | Always join charger-level usage tables using charger_id and md_network. Do not join only on charger_id unless the user has confirmed charger_id is globally unique. |
| Network hierarchy | Use network for default reporting. Use md_network only for parent-network analysis. Use subd_network only when explicitly needed. |
| OpenDate | Use OpenDate as the primary opening date. Do not use md_OpenDate or afdc_OpenDate unless the user asks for source-specific open-date comparison. |
| Ports vs connectors | ports represents usable charging port capacity. ccs_count, nacs_count, and chademo_count represent connector counts. Do not treat them as the same metric. |
| Power | Use max_socket_power as the default power field. min_socket_power is usually secondary. |
| Funding | Use funding only when the user asks about NEVI or funding-related stations. |
| Geography | state is an abbreviation code. country is a two-character code, mainly US and CA. Use msa for metro-level analysis when available. |
| Cumulative station counts | For cumulative station counts, first collapse to one row per station using MIN(OpenDate), then calculate cumulative counts. Otherwise stations with multiple chargers will be double counted. |
| Source fields | source, afdc_start_date, and afdc_status,metadata_status are usually not important for general analytics unless the user asks specifically about AFDC/source details. |



| Relationship | Guidance |
| --- | --- |
| metadata -> buckets | Join on metadata.md_network = buckets.network AND metadata.charger_id = buckets.charger_id. Use this for combining station/geography/power/connector attributes with daily usage metrics. |
| metadata -> pricing | Pricing grain may differ. If pricing is station-level, join through station. If pricing is charger-level, join through network + charger_id. Also include month/date/customer_type when needed. |

---

EV Pricing Table - SQL Agent Data Dictionary

Purpose: This document explains the EV pricing table for an LLM SQL agent. It defines the table grain, join rules, columns, formulas, and guardrails for safe pricing analysis.

# 1. Table Grain

The pricing table stores monthly station pricing records. Data begins from April 2025.

# 2. Correct Join Rules

Pricing should never be joined directly to buckets. Pricing must always go through metadata first.

## Recommended Join Path

buckets b
  -> metadata m
       ON b.charger_id = m.charger_id
      AND b.network = m.md_network
  -> pricing p
       ON m.charger_id = p.charger_id
      AND m.md_network = p.network

# 3. Column Definitions

# 4. Pricing Model Meanings

# 5. Derived Metrics and Formulas

# 6. SQL Agent Guardrails

Never join pricing directly to buckets.

Always join pricing through metadata using metadata.charger_id = pricing.charger_id and metadata.md_network = pricing.network.

Do not join metadata.station to pricing.charging_station_id. charging_station_id is not the metadata station key.

For any station-level pricing calculation, select the row with maximum wavg_price for that station after joining to metadata.

Do not select max wavg_price by charger_id/network when the question is station-level pricing.

Default pricing filter for public comparisons: member_type = NON-MEMBER.

Default pricing models for per-kWh comparisons: pricing_model IN (TOU, FIXED). Avoid TIME, POWER, and FLAT unless user asks for those models.

Do not SUM prices. Use AVG, MIN, MAX, or station-level selected prices.

Hourly price columns hr_0_price through hr_23_price are in local station time.

When joining monthly pricing to usage, align usage dates to pricing start_date/end_date or month-end logic, depending on the question.

# 7. Canonical SQL Examples

## 7.1 Select one station-level pricing row using max wavg_price

WITH joined AS (
  SELECT
    m.station,
    m.md_network,
    m.charger_id,
    p.network AS pricing_network,
    p.start_date,
    p.end_date,
    p.member_type,
    p.pricing_model,
    p.wavg_price,
    p.currency,
    ROW_NUMBER() OVER (
      PARTITION BY m.station
      ORDER BY p.wavg_price DESC
    ) AS rn
  FROM metadata m
  JOIN pricing p
    ON m.charger_id = p.charger_id
   AND m.md_network = p.network
  WHERE p.member_type = 'NON-MEMBER'
    AND p.pricing_model IN ('TOU', 'FIXED')
)
SELECT *
FROM joined
WHERE rn = 1;

## 7.2 Average public station price by state

WITH station_price AS (
  SELECT
    m.station,
    m.state,
    p.wavg_price,
    ROW_NUMBER() OVER (
      PARTITION BY m.station
      ORDER BY p.wavg_price DESC
    ) AS rn
  FROM metadata m
  JOIN pricing p
    ON m.charger_id = p.charger_id
   AND m.md_network = p.network
  WHERE p.member_type = 'NON-MEMBER'
    AND p.pricing_model IN ('TOU', 'FIXED')
)
SELECT
  state,
  COUNT(DISTINCT station) AS priced_stations,
  AVG(wavg_price) AS avg_public_price
FROM station_price
WHERE rn = 1
GROUP BY state
ORDER BY avg_public_price DESC;

# 8. Relationship to Metadata and Buckets



| Concept | Definition |
| --- | --- |
| Pricing table grain | network + charger_id + start_date + end_date + member_type + pricing_model. A station can have multiple pricing records when pricing changes within a month or when dynamic pricing is present. |
| Month representation | Only monthly pricing data is stored. end_date is the end day of the active pricing period, usually the end of the month unless there is a mid-month price change. |
| Station relationship | Pricing does not have a reliable station_id for direct station joins. Station must be obtained by joining through metadata. |
| charging_station_id | This is not the metadata station key. Treat it as a pricing-side identifier similar to charger_id and do not use it to join to metadata.station. |



| Join | Rule |
| --- | --- |
| metadata -> pricing | Join metadata.charger_id = pricing.charger_id AND metadata.md_network = pricing.network. |
| metadata station mapping | After joining metadata to pricing, use metadata.station as the station/site identifier. |
| buckets -> pricing | Do not join buckets directly to pricing. Join buckets to metadata first, then metadata to pricing. |
| Station-level pricing | Whenever pricing is calculated at station level, pick the row where wavg_price is maximum for that station. Do not pick max by charger_id/network. |



| Column | Type | Plain-English Meaning / SQL Agent Guidance |
| --- | --- | --- |
| network | varchar | Network name in pricing. Join to metadata.md_network, not metadata.network. |
| charger_id | varchar | Pricing charger identifier. Join to metadata.charger_id. |
| charging_station_id | varchar | Pricing-side station/charger-like identifier. Do not use this as metadata.station. Not important for most SQL agent analysis. |
| start_date | date | Start date when the pricing record was active within the month. |
| end_date | date | End date when the pricing record was active. Usually month-end, unless price changed mid-month. |
| member_type | varchar(16) | Customer category. MEMBER is usually discounted network-member pricing. NON-MEMBER is standard public pricing for nonmembers. |
| pricing_model | varchar(8) | Pricing model. Supported values include FIXED, TOU, TIME, POWER, and FLAT. |
| min_price | decimal | Minimum price for the active date range. |
| max_price | decimal | Maximum price for the active date range. |
| pre_charging_fee | decimal | Future field for fees to initiate a charge. Usually not used. |
| parking_fee | decimal | Future field for parking fees at the charging location. Usually not used. |
| post_charging_fee | decimal | Future field for idle or post-charge fees. Usually not used. |
| wavg_price / wavg | decimal | Weighted average price for the pricing record. Use this for most average price per kWh comparisons. |
| currency | varchar(3) | Currency code. Currently USD and CAD are supported. |
| hr_0_price through hr_23_price | decimal | Hourly price columns in local station time. Mostly relevant for TOU pricing. |



| Pricing Model | Meaning |
| --- | --- |
| FIXED | Per-kWh price fixed across all hours in the active date range. min_price and max_price are usually the same until price changes. |
| TOU | Time-of-use per-kWh price that varies by hour of day. Use hr_0_price through hr_23_price for hourly analysis. |
| TIME | Time-based price based on minutes spent charging. This can distort per-kWh comparisons. |
| POWER | Price varies based on energy output / delivered kW tier. This can distort simple per-kWh comparisons. |
| FLAT | One-time price to charge. This can distort per-kWh comparisons. |



| Metric / Formula | Definition |
| --- | --- |
| Station-level selected price | For each metadata.station, select the pricing row with MAX(wavg_price). This avoids under-representing station price when multiple charger-level or dynamic rows exist. |
| Average station price | AVG(selected_station_wavg_price), where selected_station_wavg_price is already one selected max-wavg row per station. |
| TOU average daily price | (hr_0_price + hr_1_price + ... + hr_23_price) / 24. This is equivalent to the TOU wavg logic when hourly prices are available. |
| Fixed price | For FIXED pricing, wavg_price is usually the average of min_price and max_price, which are often the same. |
| Comparable public price filter | Use member_type = 'NON-MEMBER' and pricing_model IN ('TOU', 'FIXED') for apples-to-apples public per-kWh comparisons. |



| Table | Relationship |
| --- | --- |
| metadata | Provides the correct station/site identifier and network hierarchy for pricing. |
| pricing | Provides station pricing records after joining through metadata. |
| buckets | Daily usage table. Must join to metadata first before adding pricing. |

---