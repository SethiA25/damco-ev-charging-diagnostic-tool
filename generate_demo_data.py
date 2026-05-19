"""
Generate synthetic demo data for the EV Charging Station Health Diagnostics system.

Creates realistic CSV files with deliberate CHX drop scenarios:
  - Station 1001: Hardware fault spike (detected downtime surges mid-month)
  - Station 1002: CCS connector degradation (failure rate climbs)
  - Station 1003: Low traffic amplification (few sessions → volatile CHX)
  - Station 1004: Weather-correlated drop (cold snap causes failures)
  - Station 1005: Healthy control station (stable CHX ~85-90)
  - Stations 1006-1010: Healthy peers for comparison

Run: python generate_demo_data.py
Then: python setup_database.py
"""

import csv
import random
from datetime import date, timedelta
from pathlib import Path

random.seed(42)

RAW_DIR = Path(__file__).resolve().parent / "raw_csv"
RAW_DIR.mkdir(exist_ok=True)

DATE_START = date(2026, 3, 1)
DATE_END = date(2026, 3, 31)
DATES = [DATE_START + timedelta(days=i) for i in range((DATE_END - DATE_START).days + 1)]
MIDPOINT = date(2026, 3, 16)

OPEN_SECS_PER_DAY = 86400

# ── Station definitions ──────────────────────────────────────────────────────

STATIONS = {
    1001: {
        "city": "Austin", "state": "TX", "zip": "78701", "lat": 30.2672, "lon": -97.7431,
        "network": "ChargePoint", "md_network": "cp", "street": "100 Congress Ave",
        "chargers": ["CP-1001A", "CP-1001B", "CP-1001C"],
        "ports": 2, "ccs_count": 1, "nacs_count": 1, "chademo_count": 0,
        "max_power": 150, "scenario": "fault_spike",
    },
    1002: {
        "city": "Denver", "state": "CO", "zip": "80202", "lat": 39.7392, "lon": -104.9903,
        "network": "Electrify America", "md_network": "ea", "street": "1700 Broadway",
        "chargers": ["EA-2001A", "EA-2001B"],
        "ports": 2, "ccs_count": 2, "nacs_count": 0, "chademo_count": 1,
        "max_power": 350, "scenario": "ccs_degradation",
    },
    1003: {
        "city": "Bozeman", "state": "MT", "zip": "59715", "lat": 45.6770, "lon": -111.0429,
        "network": "EVgo", "md_network": "evgo", "street": "45 E Main St",
        "chargers": ["EVGO-3001A"],
        "ports": 1, "ccs_count": 1, "nacs_count": 0, "chademo_count": 0,
        "max_power": 100, "scenario": "low_traffic",
    },
    1004: {
        "city": "Minneapolis", "state": "MN", "zip": "55401", "lat": 44.9778, "lon": -93.2650,
        "network": "ChargePoint", "md_network": "cp", "street": "250 Marquette Ave",
        "chargers": ["CP-4001A", "CP-4001B"],
        "ports": 2, "ccs_count": 1, "nacs_count": 1, "chademo_count": 0,
        "max_power": 150, "scenario": "weather_correlated",
    },
    1005: {
        "city": "San Jose", "state": "CA", "zip": "95110", "lat": 37.3382, "lon": -121.8863,
        "network": "Tesla", "md_network": "tesla", "street": "200 Park Ave",
        "chargers": ["TSL-5001A", "TSL-5001B", "TSL-5001C", "TSL-5001D"],
        "ports": 1, "ccs_count": 0, "nacs_count": 1, "chademo_count": 0,
        "max_power": 250, "scenario": "healthy",
    },
}

# Peer stations for traffic comparison
for i, (city, state, zip_code, lat, lon, net, md_net) in enumerate([
    ("Austin", "TX", "78702", 30.2600, -97.7300, "EVgo", "evgo"),
    ("Austin", "TX", "78703", 30.2900, -97.7500, "Blink", "blink"),
    ("Denver", "CO", "80203", 39.7300, -104.9800, "ChargePoint", "cp"),
    ("Denver", "CO", "80204", 39.7400, -104.9700, "Tesla", "tesla"),
    ("San Jose", "CA", "95112", 37.3400, -121.8900, "ChargePoint", "cp"),
], start=1006):
    STATIONS[i] = {
        "city": city, "state": state, "zip": zip_code, "lat": lat, "lon": lon,
        "network": net, "md_network": md_net,
        "street": f"{100 + i * 10} Main St",
        "chargers": [f"PEER-{i}A", f"PEER-{i}B"],
        "ports": 2, "ccs_count": 1, "nacs_count": 1, "chademo_count": 0,
        "max_power": 150, "scenario": "healthy",
    }


# ── Buckets generation ───────────────────────────────────────────────────────

BUCKETS_COLS = [
    "charger_id", "network", "date", "status",
    "ccs_success_charge", "cha_success_charge", "nacs_success_charge",
    "ccs_failed_charge", "cha_failed_charge", "nacs_failed_charge",
    "avail_count", "fault_count",
    "ccs_successful_count", "cha_successful_count", "nacs_successful_count",
    "ccs_replug_count",
    "ccs_failed_count", "cha_failed_count", "nacs_failed_count",
    "retry_success_ccs_count", "retry_success_cha_count", "retry_success_nacs_count",
    "ccs_smallcharge_count", "cha_smallcharge_count", "nacs_smallcharge_count",
    "ccs_large_charge_count", "cha_large_charge_count", "nacs_large_charge_count",
    "ccs_large_charge_total", "cha_large_charge_total", "nacs_large_charge_total",
    "ccs_morning_charge_total", "cha_morning_charge_total", "nacs_morning_charge_total",
    "ccs_midday_charge_total", "cha_midday_charge_total", "nacs_midday_charge_total",
    "ccs_evening_charge_total", "cha_evening_charge_total", "nacs_evening_charge_total",
    "ccs_bin_1", "ccs_bin_2", "ccs_bin_3", "ccs_bin_4", "ccs_bin_5",
    "ccs_bin_6", "ccs_bin_7", "ccs_bin_8", "ccs_bin_9",
    "cha_bin_1", "cha_bin_2", "cha_bin_3", "cha_bin_4", "cha_bin_5",
    "cha_bin_6", "cha_bin_7", "cha_bin_8", "cha_bin_9",
    "ccs_bin_10", "ccs_bin_20", "ccs_bin_30", "ccs_bin_40", "ccs_bin_50",
    "ccs_bin_60", "ccs_bin_75", "ccs_bin_90", "ccs_bin_120",
    "cha_bin_10", "cha_bin_20", "cha_bin_30", "cha_bin_40", "cha_bin_50",
    "cha_bin_60", "cha_bin_75", "cha_bin_90", "cha_bin_120",
    "detected_downtime_plug1", "detected_downtime_plug2",
    "inferred_downtime_plug1", "inferred_downtime_plug2",
    "open_secs",
    "ccs_success_charge_only", "cha_success_charge_only", "nacs_success_charge_only",
]


def _gen_session_bins(count: int, prefix_is_ccs: bool) -> dict:
    """Distribute session count across duration bins."""
    bins_short = [f"{'ccs' if prefix_is_ccs else 'cha'}_bin_{i}" for i in range(1, 10)]
    bins_long = [f"{'ccs' if prefix_is_ccs else 'cha'}_bin_{i}" for i in [10, 20, 30, 40, 50, 60, 75, 90, 120]]
    all_bins = bins_short + bins_long
    result = {b: 0 for b in all_bins}
    for _ in range(count):
        b = random.choice([bins_long[1], bins_long[2], bins_long[3], bins_long[0]])
        result[b] += 1
    return result


def _gen_healthy_day(charger_id: str, network: str, d: date, has_cha: bool, base_sessions: int = 15) -> dict:
    """Generate a healthy charger-day with good CHX score."""
    sessions = max(1, base_sessions + random.randint(-5, 5))
    ccs_success = sessions if not has_cha else int(sessions * 0.7)
    cha_success = sessions - ccs_success if has_cha else 0
    nacs_success = 0

    ccs_fail = random.choices([0, 0, 0, 0, 1], weights=[80, 5, 5, 5, 5])[0]
    cha_fail = random.choices([0, 0, 1], weights=[90, 5, 5])[0] if has_cha else 0
    nacs_fail = 0

    ccs_retry = 1 if random.random() < 0.05 else 0
    cha_retry = 0

    open_secs = OPEN_SECS_PER_DAY
    avg_charge_secs = random.randint(1200, 2400)
    ccs_success_charge = ccs_success * avg_charge_secs
    cha_success_charge = cha_success * avg_charge_secs if has_cha else 0
    ccs_failed_charge = ccs_fail * random.randint(60, 300)
    cha_failed_charge = cha_fail * random.randint(60, 300) if has_cha else 0

    det_dt = random.randint(0, 3600)
    inf_dt = random.randint(0, 1800)
    fault = random.choices([0, 0, 0, 1], weights=[85, 5, 5, 5])[0]

    morning = int(ccs_success_charge * 0.25)
    midday = int(ccs_success_charge * 0.50)
    evening = ccs_success_charge - morning - midday

    bins = _gen_session_bins(ccs_success, True)
    cha_bins = _gen_session_bins(cha_success, False) if has_cha else {f"cha_bin_{i}": 0 for i in list(range(1, 10)) + [10, 20, 30, 40, 50, 60, 75, 90, 120]}

    row = {
        "charger_id": charger_id, "network": network, "date": d.isoformat(),
        "status": "NORMAL",
        "ccs_success_charge": ccs_success_charge,
        "cha_success_charge": cha_success_charge,
        "nacs_success_charge": 0,
        "ccs_failed_charge": ccs_failed_charge,
        "cha_failed_charge": cha_failed_charge,
        "nacs_failed_charge": 0,
        "avail_count": random.randint(20, 48),
        "fault_count": fault,
        "ccs_successful_count": ccs_success,
        "cha_successful_count": cha_success,
        "nacs_successful_count": nacs_success,
        "ccs_replug_count": 0,
        "ccs_failed_count": ccs_fail,
        "cha_failed_count": cha_fail,
        "nacs_failed_count": nacs_fail,
        "retry_success_ccs_count": ccs_retry,
        "retry_success_cha_count": cha_retry,
        "retry_success_nacs_count": 0,
        "ccs_smallcharge_count": random.choices([0, 1], weights=[90, 10])[0],
        "cha_smallcharge_count": 0,
        "nacs_smallcharge_count": 0,
        "ccs_large_charge_count": random.choices([0, 1], weights=[80, 20])[0],
        "cha_large_charge_count": 0,
        "nacs_large_charge_count": 0,
        "ccs_large_charge_total": 0,
        "cha_large_charge_total": 0,
        "nacs_large_charge_total": 0,
        "ccs_morning_charge_total": morning,
        "cha_morning_charge_total": int(cha_success_charge * 0.25) if has_cha else 0,
        "nacs_morning_charge_total": 0,
        "ccs_midday_charge_total": midday,
        "cha_midday_charge_total": int(cha_success_charge * 0.50) if has_cha else 0,
        "nacs_midday_charge_total": 0,
        "ccs_evening_charge_total": evening,
        "cha_evening_charge_total": cha_success_charge - int(cha_success_charge * 0.25) - int(cha_success_charge * 0.50) if has_cha else 0,
        "nacs_evening_charge_total": 0,
        "detected_downtime_plug1": det_dt,
        "detected_downtime_plug2": random.randint(0, 1800),
        "inferred_downtime_plug1": inf_dt,
        "inferred_downtime_plug2": random.randint(0, 900),
        "open_secs": open_secs,
        "ccs_success_charge_only": int(ccs_success_charge * 0.85),
        "cha_success_charge_only": int(cha_success_charge * 0.85) if has_cha else 0,
        "nacs_success_charge_only": 0,
    }
    row.update(bins)
    row.update(cha_bins)
    return row


def gen_fault_spike(charger_id, network, d, has_cha):
    """Station 1001: Detected downtime surges after March 16."""
    row = _gen_healthy_day(charger_id, network, d, has_cha)
    if d >= MIDPOINT:
        days_past = (d - MIDPOINT).days
        severity = min(days_past / 15.0, 1.0)
        row["detected_downtime_plug1"] = int(3600 + severity * 50000)
        row["inferred_downtime_plug1"] = int(1800 + severity * 20000)
        row["fault_count"] = random.randint(3, 12)
        row["status"] = random.choices(["NORMAL", "FAULTED", "DEGRADED"], weights=[20, 50, 30])[0]
        if severity > 0.5:
            row["ccs_failed_count"] += random.randint(1, 3)
            row["ccs_failed_charge"] += random.randint(300, 900)
    return row


def gen_ccs_degradation(charger_id, network, d, has_cha):
    """Station 1002: CCS failure rate climbs gradually."""
    row = _gen_healthy_day(charger_id, network, d, has_cha, base_sessions=20)
    if d >= MIDPOINT:
        days_past = (d - MIDPOINT).days
        extra_fails = int(days_past * 0.5) + random.randint(0, 3)
        row["ccs_failed_count"] += extra_fails
        row["ccs_failed_charge"] += extra_fails * random.randint(120, 600)
        row["retry_success_ccs_count"] += random.randint(1, max(1, extra_fails // 2))
        row["ccs_smallcharge_count"] += random.randint(0, 2)
    return row


def gen_low_traffic(charger_id, network, d, has_cha):
    """Station 1003: Very few sessions → volatile CHX."""
    row = _gen_healthy_day(charger_id, network, d, has_cha, base_sessions=2)
    if random.random() < 0.15:
        row["ccs_successful_count"] = 0
        row["ccs_success_charge"] = 0
        row["ccs_morning_charge_total"] = 0
        row["ccs_midday_charge_total"] = 0
        row["ccs_evening_charge_total"] = 0
    if d >= MIDPOINT and random.random() < 0.3:
        row["ccs_failed_count"] = random.randint(1, 2)
        row["ccs_successful_count"] = max(0, row["ccs_successful_count"] - 1)
        if row["ccs_successful_count"] == 0 and row["ccs_failed_count"] > 0:
            row["ccs_success_charge"] = 0
    return row


def gen_weather_correlated(charger_id, network, d, has_cha):
    """Station 1004: Cold snap March 18-22 causes failures and downtime."""
    row = _gen_healthy_day(charger_id, network, d, has_cha)
    cold_snap_start = date(2026, 3, 18)
    cold_snap_end = date(2026, 3, 22)
    if cold_snap_start <= d <= cold_snap_end:
        row["ccs_failed_count"] += random.randint(3, 7)
        row["ccs_failed_charge"] += random.randint(600, 1800)
        row["detected_downtime_plug1"] = random.randint(15000, 35000)
        row["inferred_downtime_plug1"] = random.randint(8000, 20000)
        row["fault_count"] = random.randint(2, 6)
        row["retry_success_ccs_count"] += random.randint(1, 3)
        row["ccs_smallcharge_count"] += random.randint(1, 4)
        row["status"] = "FAULTED"
    return row


SCENARIO_GENERATORS = {
    "fault_spike": gen_fault_spike,
    "ccs_degradation": gen_ccs_degradation,
    "low_traffic": gen_low_traffic,
    "weather_correlated": gen_weather_correlated,
    "healthy": lambda cid, net, d, cha: _gen_healthy_day(cid, net, d, cha),
}


def generate_buckets():
    """Generate buckets CSV with all scenarios."""
    rows = []
    for station_id, info in STATIONS.items():
        gen = SCENARIO_GENERATORS[info["scenario"]]
        has_cha = info["chademo_count"] > 0
        for charger_id in info["chargers"]:
            for d in DATES:
                row = gen(charger_id, info["md_network"], d, has_cha)
                rows.append(row)

    out_path = RAW_DIR / "buckets_2026_q1.csv"
    with open(out_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=BUCKETS_COLS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"  {out_path.name}: {len(rows)} rows")


def generate_metadata():
    """Generate metadata CSV for all stations/chargers."""
    rows = []
    for station_id, info in STATIONS.items():
        for charger_id in info["chargers"]:
            rows.append({
                "charger_id": charger_id,
                "station": station_id,
                "network": info["network"],
                "md_network": info["md_network"],
                "subd_network": "",
                "street": info["street"],
                "city": info["city"],
                "state": info["state"],
                "zip": info["zip"],
                "country": "US",
                "msa": "",
                "lat": info["lat"] + random.uniform(-0.001, 0.001),
                "lon": info["lon"] + random.uniform(-0.001, 0.001),
                "ports": info["ports"],
                "ccs_count": info["ccs_count"],
                "nacs_count": info["nacs_count"],
                "chademo_count": info["chademo_count"],
                "ccs_on_tesla": 0,
                "tesla_adapter_on_non_tesla_network": 0,
                "max_socket_power": info["max_power"],
                "min_socket_power": info["max_power"] * 0.5,
                "OpenDate": "2023-06-01",
                "month_date": 202306,
                "quarter_date": "2023Q2",
                "md_OpenDate": "2023-06-01",
                "afdc_OpenDate": "2023-06-01",
                "last_updated": "",
                "metadata_status": "ACTIVE",
                "source": "metadata",
                "funding": "",
                "afdc_start_date": "",
                "afdc_status": "UNKNOWN",
            })

    out_path = RAW_DIR / "afdc_plus_all_latest.csv"
    with open(out_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=[
            "charger_id", "station", "network", "md_network", "subd_network",
            "street", "city", "state", "zip", "country", "msa", "lat", "lon",
            "ports", "ccs_count", "nacs_count", "chademo_count",
            "ccs_on_tesla", "tesla_adapter_on_non_tesla_network",
            "max_socket_power", "min_socket_power",
            "OpenDate", "month_date", "quarter_date", "md_OpenDate", "afdc_OpenDate",
            "last_updated", "metadata_status", "source", "funding",
            "afdc_start_date", "afdc_status",
        ])
        writer.writeheader()
        writer.writerows(rows)
    print(f"  {out_path.name}: {len(rows)} rows")


def generate_pricing():
    """Generate pricing CSV for demo stations."""
    rows = []
    for station_id, info in STATIONS.items():
        price = round(random.uniform(0.35, 0.65), 2)
        for charger_id in info["chargers"]:
            rows.append({
                "network": info["md_network"],
                "charger_id": charger_id,
                "start_date": "2026-03-01",
                "end_date": "2026-03-31",
                "type": "monthly",
                "customer_type": "non-member",
                "currency": "USD",
                "pre_fees": 0.0,
                "post_fees": 0.0,
                "pricing_model": "fixed",
                "wavg_price": price,
                "min_price": price,
                "max_price": price,
                **{f"hr_{h}_price": price for h in range(24)},
                "charging_station_id": station_id,
            })

    out_path = RAW_DIR / "pricing_data.csv"
    with open(out_path, "w", newline="") as f:
        cols = [
            "network", "charger_id", "start_date", "end_date", "type",
            "customer_type", "currency", "pre_fees", "post_fees", "pricing_model",
            "wavg_price", "min_price", "max_price",
        ] + [f"hr_{h}_price" for h in range(24)] + ["charging_station_id"]
        writer = csv.DictWriter(f, fieldnames=cols)
        writer.writeheader()
        writer.writerows(rows)
    print(f"  {out_path.name}: {len(rows)} rows")


def generate_network_types():
    out_path = RAW_DIR / "network_types.csv"
    rows = [
        {"friendly_name": "ChargePoint", "network_type": "CPO,Network", "country": "US"},
        {"friendly_name": "Electrify America", "network_type": "Automaker,CPO", "country": "US"},
        {"friendly_name": "EVgo", "network_type": "CPO,Network", "country": "US"},
        {"friendly_name": "Tesla", "network_type": "Automaker", "country": "US"},
        {"friendly_name": "Blink", "network_type": "CPO,Network", "country": "US"},
    ]
    with open(out_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["friendly_name", "network_type", "country"])
        writer.writeheader()
        writer.writerows(rows)
    print(f"  {out_path.name}: {len(rows)} rows")


def generate_msa():
    out_path = RAW_DIR / "msa.csv"
    msa_data = [
        (4, "Austin-Round Rock-Georgetown, TX", [("78701", "TX", "Travis"), ("78702", "TX", "Travis"), ("78703", "TX", "Travis")]),
        (8, "Denver-Aurora-Lakewood, CO", [("80202", "CO", "Denver"), ("80203", "CO", "Denver"), ("80204", "CO", "Denver")]),
        (1, "San Jose-Sunnyvale-Santa Clara, CA", [("95110", "CA", "Santa Clara"), ("95112", "CA", "Santa Clara")]),
        (12, "Minneapolis-St. Paul-Bloomington, MN-WI", [("55401", "MN", "Hennepin")]),
    ]
    rows = []
    for rank, msa_name, zips in msa_data:
        for z, st, county in zips:
            rows.append({"rank_msa": rank, "MSA": msa_name, "zip": z, "state": st, "county": county})

    with open(out_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["rank_msa", "MSA", "zip", "state", "county"])
        writer.writeheader()
        writer.writerows(rows)
    print(f"  {out_path.name}: {len(rows)} rows")


def generate_amenities():
    out_path = RAW_DIR / "amenities.csv"
    rows = [
        {"station_id": 1001, "vertical": "restaurants"},
        {"station_id": 1001, "vertical": "convenience"},
        {"station_id": 1002, "vertical": "supermarket"},
        {"station_id": 1003, "vertical": "convenience"},
        {"station_id": 1005, "vertical": "restaurants"},
        {"station_id": 1005, "vertical": "supermarket"},
    ]
    with open(out_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["station_id", "vertical"])
        writer.writeheader()
        writer.writerows(rows)
    print(f"  {out_path.name}: {len(rows)} rows")


def main():
    print("Generating demo data...")
    generate_buckets()
    generate_metadata()
    generate_pricing()
    generate_network_types()
    generate_msa()
    generate_amenities()
    print("\nDone! Now run: python setup_database.py")


if __name__ == "__main__":
    main()
