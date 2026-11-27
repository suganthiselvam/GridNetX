"""
GridNetX Location-Based Synthetic Demand Generation & Geocoding Service
-------------------------------------------------------------------------
Provides:
1. Nominatim OpenStreetMap geocoding with caching, rate-limiting, and error handling.
2. Reproducible, time-consistent synthetic electricity demand modeling for any location.
3. Multi-horizon forecasting (+15m, +30m, +60m) and historical synthetic timeseries.
4. Threshold classifications (Low, Moderate, High) and percentage change calculations.

SAFETY & COMPLIANCE:
- Synthetic simulation only. Uses NO real smart meters or utility sensors.
- Nominatim Usage Policy compliant (User-Agent header, 1 req/sec rate limit, in-memory cache).
- Never invents coordinates for unresolvable places.
"""

import datetime
import hashlib
import json
import logging
import math
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("GridNetXLocationDemand")

# ─── Configurable Demo Thresholds (kW) ───
THRESHOLD_LOW_MAX_KW = 500.0       # Below 500 kW is Low demand
THRESHOLD_MODERATE_MAX_KW = 1200.0 # 500 - 1200 kW is Moderate demand; > 1200 kW is High demand

DEMO_DISCLAIMER = (
    "Synthetic demand estimate — not real electricity consumption. "
    "Generated for academic demonstration and simulation purposes only."
)

# ─── Geocoding Cache & Rate Limiting ───
_geocoding_cache: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
_cache_lock = threading.Lock()
_last_request_time: float = 0.0
_MIN_REQUEST_INTERVAL_SECONDS = 1.1  # Nominatim usage limit: max 1 request/sec

# Fallback cache for key demonstration cities in Tamil Nadu & India
# Enables offline resilience if Nominatim service is unreachable or rate-limited
POPULAR_LOCATIONS_FALLBACK: Dict[str, Dict[str, Any]] = {
    "namakkal": {
        "display_name": "Namakkal, Namakkal District, Tamil Nadu, India",
        "name": "Namakkal",
        "lat": 11.2189,
        "lon": 78.1674,
        "type": "city",
        "district": "Namakkal District",
        "state": "Tamil Nadu",
        "country": "India"
    },
    "dharmapuri": {
        "display_name": "Dharmapuri, Dharmapuri District, Tamil Nadu, India",
        "name": "Dharmapuri",
        "lat": 12.1456,
        "lon": 78.1132,
        "type": "town",
        "district": "Dharmapuri District",
        "state": "Tamil Nadu",
        "country": "India"
    },
    "tiruchengode": {
        "display_name": "Tiruchengode, Namakkal District, Tamil Nadu, India",
        "name": "Tiruchengode",
        "lat": 11.3804,
        "lon": 77.8943,
        "type": "town",
        "district": "Namakkal District",
        "state": "Tamil Nadu",
        "country": "India"
    },
    "salem": {
        "display_name": "Salem, Salem District, Tamil Nadu, India",
        "name": "Salem",
        "lat": 11.6643,
        "lon": 78.1460,
        "type": "city",
        "district": "Salem District",
        "state": "Tamil Nadu",
        "country": "India"
    },
    "coimbatore": {
        "display_name": "Coimbatore, Coimbatore District, Tamil Nadu, India",
        "name": "Coimbatore",
        "lat": 11.0168,
        "lon": 76.9558,
        "type": "city",
        "district": "Coimbatore District",
        "state": "Tamil Nadu",
        "country": "India"
    },
    "chennai": {
        "display_name": "Chennai, Chennai District, Tamil Nadu, India",
        "name": "Chennai",
        "lat": 13.0827,
        "lon": 80.2707,
        "type": "city",
        "district": "Chennai District",
        "state": "Tamil Nadu",
        "country": "India"
    },
    "madurai": {
        "display_name": "Madurai, Madurai District, Tamil Nadu, India",
        "name": "Madurai",
        "lat": 9.9252,
        "lon": 78.1198,
        "type": "city",
        "district": "Madurai District",
        "state": "Tamil Nadu",
        "country": "India"
    },
    "erode": {
        "display_name": "Erode, Erode District, Tamil Nadu, India",
        "name": "Erode",
        "lat": 11.3410,
        "lon": 77.7172,
        "type": "city",
        "district": "Erode District",
        "state": "Tamil Nadu",
        "country": "India"
    }
}


def geocode_location(query: str, limit: int = 5) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """
    Resolve a user-provided location query to coordinate candidates using Nominatim OSM.
    Complies with OSM Nominatim usage policy:
      - Valid custom User-Agent identifying application
      - Thread-safe 1.1s rate limiting between HTTP calls
      - In-memory result caching (1 hour TTL)
    Returns: (results_list, error_message)
    """
    clean_query = query.strip()
    if not clean_query:
        return [], "Please enter a location name to search."

    cache_key = clean_query.lower()

    # 1. Check in-memory cache
    with _cache_lock:
        if cache_key in _geocoding_cache:
            cache_time, cached_results = _geocoding_cache[cache_key]
            if time.time() - cache_time < 3600:  # 1 hour TTL
                return cached_results, None

    # 2. Rate limit Nominatim requests
    global _last_request_time
    with _cache_lock:
        elapsed = time.time() - _last_request_time
        if elapsed < _MIN_REQUEST_INTERVAL_SECONDS:
            time.sleep(_MIN_REQUEST_INTERVAL_SECONDS - elapsed)
        _last_request_time = time.time()

    # 3. Request Nominatim
    url = "https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode({
        "q": clean_query,
        "format": "jsonv2",
        "addressdetails": "1",
        "limit": str(limit)
    })

    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "GridNetX-SmartGrid/2.0 (student.project@gridnetx.local)",
            "Accept": "application/json"
        }
    )

    try:
        with urllib.request.urlopen(req, timeout=6.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            results = []
            for item in data:
                addr = item.get("address", {})
                lat = float(item.get("lat", 0))
                lon = float(item.get("lon", 0))

                # Extract administrative hierarchy
                locality = (
                    addr.get("city") or addr.get("town") or addr.get("municipality") or
                    addr.get("village") or addr.get("suburb") or addr.get("hamlet") or
                    item.get("name")
                )
                district = addr.get("state_district") or addr.get("county") or addr.get("district") or ""
                state = addr.get("state") or ""
                country = addr.get("country") or ""

                results.append({
                    "name": item.get("name") or locality,
                    "display_name": item.get("display_name", clean_query),
                    "lat": lat,
                    "lon": lon,
                    "locality": locality,
                    "district": district,
                    "state": state,
                    "country": country,
                    "type": item.get("type", "administrative")
                })

            if results:
                with _cache_lock:
                    _geocoding_cache[cache_key] = (time.time(), results)
                return results, None
            else:
                # Check fallback cache before reporting not found
                if cache_key in POPULAR_LOCATIONS_FALLBACK:
                    fallback = [POPULAR_LOCATIONS_FALLBACK[cache_key]]
                    with _cache_lock:
                        _geocoding_cache[cache_key] = (time.time(), fallback)
                    return fallback, None
                return [], f"No locations found matching '{clean_query}'. Please check spelling or try a nearby city."

    except Exception as e:
        logger.warning(f"Nominatim lookup failed for '{clean_query}': {e}")
        # If offline or timeout, check popular locations fallback
        if cache_key in POPULAR_LOCATIONS_FALLBACK:
            fallback = [POPULAR_LOCATIONS_FALLBACK[cache_key]]
            return fallback, None
        return [], f"Geocoding service temporarily unavailable: {str(e)}. Please retry shortly."


def _compute_place_seed(name: str, lat: float, lon: float) -> int:
    """Generate a reproducible, deterministic integer seed from normalized location properties."""
    norm_name = re.sub(r'[^a-z0-9]', '', name.lower().strip())
    # Round coordinates to 3 decimals (~110m resolution) for stable spatial identity
    key = f"{norm_name}:{lat:.3f}:{lon:.3f}"
    return int(hashlib.sha256(key.encode("utf-8")).hexdigest()[:12], 16)


def _diurnal_curve_multiplier(hour_float: float, day_of_week: int) -> float:
    """
    Realistic electrical diurnal curve with morning and evening peaks.
    hour_float: 0.0 to 24.0
    day_of_week: 0=Monday, 6=Sunday
    """
    h = hour_float

    # 1. Base diurnal curve normalized around 1.0
    # Deep night trough (02:00 - 05:00)
    # Morning commercial/industrial surge (08:30 - 11:30)
    # Afternoon slight dip with rooftop solar self-consumption (12:00 - 14:30)
    # Evening residential peak (18:30 - 21:30)
    morning_peak = 0.30 * math.exp(-((h - 10.0) ** 2) / (2 * (1.8 ** 2)))
    evening_peak = 0.45 * math.exp(-((h - 19.8) ** 2) / (2 * (2.0 ** 2)))
    night_trough = 0.35 * math.exp(-((h - 3.8) ** 2) / (2 * (2.2 ** 2)))
    solar_offset = 0.12 * math.exp(-((h - 13.0) ** 2) / (2 * (2.5 ** 2)))

    base = 0.88 + morning_peak + evening_peak - night_trough - solar_offset

    # 2. Day-of-week factor: Weekdays higher commercial load than weekends
    dow_factor = 1.05 if day_of_week < 5 else (0.95 if day_of_week == 5 else 0.88)

    return max(0.40, base * dow_factor)


def generate_location_demand_profile(
    name: str,
    lat: float,
    lon: float,
    display_name: str = "",
    district: str = "",
    state: str = "",
    reference_dt: Optional[datetime.datetime] = None
) -> Dict[str, Any]:
    """
    Generate a complete, reproducible synthetic demand profile for a resolved location.
    Produces:
      - Current simulated demand in kW
      - Forecasts for +15m, +30m, +60m in kW with percentage deltas
      - Demand classification level (Low, Moderate, High)
      - Historical 2-hour synthetic timeseries for trend visualization
      - Metadata, timestamps, and explicit synthetic disclaimers
    """
    now = reference_dt or datetime.datetime.now(datetime.timezone.utc)
    seed = _compute_place_seed(name, lat, lon)

    # Base capacity scale derived from seed and coordinate characteristics
    # Produces realistic loads (e.g., 250 kW for small towns up to 2500 kW for large urban centers)
    seed_norm = (seed % 10000) / 10000.0  # 0.0 to 1.0
    base_kw = 350.0 + (seed_norm * 1400.0)  # Range: 350 kW - 1750 kW base

    # Small location-specific diurnal shift (+/- 20 mins) based on longitude
    lon_offset_hours = ((lon - 78.0) * 4.0) / 60.0

    def calc_demand_at(dt: datetime.datetime) -> float:
        h = dt.hour + (dt.minute / 60.0) + (dt.second / 3600.0) + lon_offset_hours
        h = h % 24.0
        curve = _diurnal_curve_multiplier(h, dt.weekday())

        # Deterministic 10-minute pseudo-random noise
        bucket_10m = int(dt.timestamp() // 600)
        noise_hash = int(hashlib.md5(f"{seed}:{bucket_10m}".encode("utf-8")).hexdigest()[:6], 16)
        noise_pct = ((noise_hash % 1000) / 500.0 - 1.0) * 0.04  # +/- 4%

        demand = base_kw * curve * (1.0 + noise_pct)
        return max(50.0, round(demand, 2))

    # 1. Current Demand
    current_kw = calc_demand_at(now)

    # 2. Future Forecasts (+15m, +30m, +60m)
    t_15 = now + datetime.timedelta(minutes=15)
    t_30 = now + datetime.timedelta(minutes=30)
    t_60 = now + datetime.timedelta(minutes=60)

    pred_15_kw = calc_demand_at(t_15)
    pred_30_kw = calc_demand_at(t_30)
    pred_60_kw = calc_demand_at(t_60)

    # 3. Percentage changes compared to current demand
    def pct_change(forecast_kw: float) -> float:
        if current_kw == 0:
            return 0.0
        return round(((forecast_kw - current_kw) / current_kw) * 100.0, 2)

    pct_15 = pct_change(pred_15_kw)
    pct_30 = pct_change(pred_30_kw)
    pct_60 = pct_change(pred_60_kw)

    delta_15 = round(pred_15_kw - current_kw, 2)
    delta_30 = round(pred_30_kw - current_kw, 2)
    delta_60 = round(pred_60_kw - current_kw, 2)

    # 4. Demand Level Classification
    if current_kw < THRESHOLD_LOW_MAX_KW:
        demand_level = "Low"
        demand_badge_color = "#21845B"  # Success green
    elif current_kw <= THRESHOLD_MODERATE_MAX_KW:
        demand_level = "Moderate"
        demand_badge_color = "#C88719"  # Warning amber
    else:
        demand_level = "High"
        demand_badge_color = "#C43D3D"  # Danger red

    # 5. Historical synthetic timeseries (Past 105 mins in 15-min steps: -105m, -90m, ..., -15m, 0m)
    history_points: List[Dict[str, Any]] = []
    for step in range(7, 0, -1):
        hist_dt = now - datetime.timedelta(minutes=step * 15)
        history_points.append({
            "timestamp": hist_dt.strftime("%H:%M"),
            "demand_kw": calc_demand_at(hist_dt),
            "step_label": f"-{step * 15}m"
        })

    # Add current point
    history_points.append({
        "timestamp": now.strftime("%H:%M"),
        "demand_kw": current_kw,
        "step_label": "Now"
    })

    # Forecast series points
    forecast_points: List[Dict[str, Any]] = [
        {
            "timestamp": t_15.strftime("%H:%M"),
            "demand_kw": pred_15_kw,
            "step_label": "+15m",
            "delta_pct": pct_15
        },
        {
            "timestamp": t_30.strftime("%H:%M"),
            "demand_kw": pred_30_kw,
            "step_label": "+30m",
            "delta_pct": pct_30
        },
        {
            "timestamp": t_60.strftime("%H:%M"),
            "demand_kw": pred_60_kw,
            "step_label": "+60m",
            "delta_pct": pct_60
        }
    ]

    return {
        "status": "success",
        "location": {
            "name": name,
            "display_name": display_name or name,
            "district": district,
            "state": state,
            "lat": round(lat, 5),
            "lon": round(lon, 5)
        },
        "current_demand_kw": current_kw,
        "unit": "kW",
        "is_synthetic": True,
        "demand_level": demand_level,
        "demand_badge_color": demand_badge_color,
        "thresholds_kw": {
            "low_max": THRESHOLD_LOW_MAX_KW,
            "moderate_max": THRESHOLD_MODERATE_MAX_KW
        },
        "forecasts": {
            "15m": {"demand_kw": pred_15_kw, "delta_kw": delta_15, "delta_pct": pct_15, "timestamp": t_15.strftime("%H:%M")},
            "30m": {"demand_kw": pred_30_kw, "delta_kw": delta_30, "delta_pct": pct_30, "timestamp": t_30.strftime("%H:%M")},
            "60m": {"demand_kw": pred_60_kw, "delta_kw": delta_60, "delta_pct": pct_60, "timestamp": t_60.strftime("%H:%M")}
        },
        "timeseries": {
            "history": history_points,
            "forecast": forecast_points
        },
        "updated_at": now.strftime("%Y-%m-%d %H:%M:%S UTC"),
        "disclaimer": DEMO_DISCLAIMER
    }


# ─── Configured Demonstration Places for Live Monitoring ───
CONFIGURED_PLACES: Dict[str, Dict[str, Any]] = {
    "namakkal": {
        "name": "Namakkal",
        "display_name": "Namakkal, Namakkal District, Tamil Nadu, India",
        "lat": 11.2189,
        "lon": 78.1674,
        "district": "Namakkal District",
        "state": "Tamil Nadu",
        "nominal_voltage": 230.0,
        "nominal_frequency": 50.0,
        "base_capacity_kw": 850.0,
        "substation": "Namakkal 230/110 kV Master Substation",
        "feeders": [
            {"id": "NMK-F1", "name": "Mohanur Road Commercial Feeder", "share": 0.32, "anomaly": None},
            {"id": "NMK-F2", "name": "Paramathi Industrial Zone", "share": 0.28, "anomaly": None},
            {"id": "NMK-F3", "name": "Sendamangalam Rural Feeder", "share": 0.22, "anomaly": None},
            {"id": "NMK-F4", "name": "Collectorate Administrative Grid", "share": 0.18, "anomaly": None},
        ]
    },
    "tiruchengode": {
        "name": "Tiruchengode",
        "display_name": "Tiruchengode, Namakkal District, Tamil Nadu, India",
        "lat": 11.3804,
        "lon": 77.8943,
        "district": "Namakkal District",
        "state": "Tamil Nadu",
        "nominal_voltage": 230.0,
        "nominal_frequency": 50.0,
        "base_capacity_kw": 920.0,
        "substation": "Tiruchengode 110/33 kV Substation",
        "feeders": [
            {"id": "TGD-F1", "name": "Kailasampalayam Textile Cluster", "share": 0.36, "anomaly": "Suspected load anomaly - Investigation recommended"},
            {"id": "TGD-F2", "name": "Sankari Road Industrial Substation", "share": 0.26, "anomaly": None},
            {"id": "TGD-F3", "name": "Velur Road Residential Feeder", "share": 0.20, "anomaly": None},
            {"id": "TGD-F4", "name": "CHC Hospital Priority Line", "share": 0.18, "anomaly": None},
        ]
    },
    "salem": {
        "name": "Salem",
        "display_name": "Salem, Salem District, Tamil Nadu, India",
        "lat": 11.6643,
        "lon": 78.1460,
        "district": "Salem District",
        "state": "Tamil Nadu",
        "nominal_voltage": 230.0,
        "nominal_frequency": 50.0,
        "base_capacity_kw": 1250.0,
        "substation": "Salem Central 400/230 kV Grid Substation",
        "feeders": [
            {"id": "SLM-F1", "name": "Steel Plant Industrial Feeder", "share": 0.38, "anomaly": None},
            {"id": "SLM-F2", "name": "Shevapet Commercial Market Grid", "share": 0.25, "anomaly": None},
            {"id": "SLM-F3", "name": "Hasthampatti Residential Feeder", "share": 0.20, "anomaly": None},
            {"id": "SLM-F4", "name": "Omalur Main Road Substation", "share": 0.17, "anomaly": None},
        ]
    },
    "dharmapuri": {
        "name": "Dharmapuri",
        "display_name": "Dharmapuri, Dharmapuri District, Tamil Nadu, India",
        "lat": 12.1456,
        "lon": 78.1132,
        "district": "Dharmapuri District",
        "state": "Tamil Nadu",
        "nominal_voltage": 230.0,
        "nominal_frequency": 50.0,
        "base_capacity_kw": 460.0,
        "substation": "Dharmapuri 110/33 kV Substation",
        "feeders": [
            {"id": "DPI-F1", "name": "SIPCOT Industrial Estate", "share": 0.34, "anomaly": None},
            {"id": "DPI-F2", "name": "Pennagaram Agro-Irrigation Line", "share": 0.26, "anomaly": None},
            {"id": "DPI-F3", "name": "Town Center Commercial Grid", "share": 0.22, "anomaly": None},
            {"id": "DPI-F4", "name": "Morappur Rural Feeder", "share": 0.18, "anomaly": None},
        ]
    },
    "coimbatore": {
        "name": "Coimbatore",
        "display_name": "Coimbatore, Coimbatore District, Tamil Nadu, India",
        "lat": 11.0168,
        "lon": 76.9558,
        "district": "Coimbatore District",
        "state": "Tamil Nadu",
        "nominal_voltage": 230.0,
        "nominal_frequency": 50.0,
        "base_capacity_kw": 2100.0,
        "substation": "Arasur 400/230 kV Extra High Voltage Substation",
        "feeders": [
            {"id": "CBE-F1", "name": "Peelamedu IT & Commercial Corridor", "share": 0.35, "anomaly": None},
            {"id": "CBE-F2", "name": "Kurichi Foundry & Pump Cluster", "share": 0.30, "anomaly": None},
            {"id": "CBE-F3", "name": "Gandhipuram Central Commercial Grid", "share": 0.20, "anomaly": None},
            {"id": "CBE-F4", "name": "Saravanampatti Substation", "share": 0.15, "anomaly": None},
        ]
    },
    "erode": {
        "name": "Erode",
        "display_name": "Erode, Erode District, Tamil Nadu, India",
        "lat": 11.3410,
        "lon": 77.7172,
        "district": "Erode District",
        "state": "Tamil Nadu",
        "nominal_voltage": 230.0,
        "nominal_frequency": 50.0,
        "base_capacity_kw": 780.0,
        "substation": "Erode 230/110 kV Main Substation",
        "feeders": [
            {"id": "ERD-F1", "name": "Texvalley Textile Market Feeder", "share": 0.35, "anomaly": None},
            {"id": "ERD-F2", "name": "Perundurai SIPCOT Feeder", "share": 0.28, "anomaly": None},
            {"id": "ERD-F3", "name": "Bhavani Hydro-Interconnect Grid", "share": 0.20, "anomaly": None},
            {"id": "ERD-F4", "name": "Solar Fed Agro Substation", "share": 0.17, "anomaly": None},
        ]
    }
}


def get_place_telemetry(
    place_name: str,
    lat: Optional[float] = None,
    lon: Optional[float] = None,
    display_name: str = "",
    district: str = "",
    state: str = "",
    reference_dt: Optional[datetime.datetime] = None
) -> Dict[str, Any]:
    """
    Retrieve place-specific electricity readings, demand, supply, surplus/shortfall,
    forecast horizons, and area comparisons for the Live Monitoring module.
    Supports any searched city, town, district, or place via coordinates or geocoding.
    """
    clean_name = (place_name or "").strip()
    if not clean_name:
        return {
            "status": "error",
            "message": "Location name is required."
        }

    clean_key = clean_name.lower()
    cfg = None
    for k, v in CONFIGURED_PLACES.items():
        if k == clean_key or clean_key == v["name"].lower():
            cfg = dict(v)
            break

    resolved_lat = lat
    resolved_lon = lon
    resolved_display = display_name or clean_name
    resolved_district = district
    resolved_state = state

    if cfg:
        if resolved_lat is None:
            resolved_lat = cfg["lat"]
        if resolved_lon is None:
            resolved_lon = cfg["lon"]
        if not resolved_display:
            resolved_display = cfg["display_name"]
        if not resolved_district:
            resolved_district = cfg["district"]
        if not resolved_state:
            resolved_state = cfg["state"]
    elif resolved_lat is None or resolved_lon is None:
        results, err = geocode_location(clean_name, limit=1)
        if not results:
            return {
                "status": "error",
                "message": err or f"Location '{clean_name}' could not be resolved."
            }
        top = results[0]
        resolved_lat = float(top["lat"])
        resolved_lon = float(top["lon"])
        resolved_display = top.get("display_name", clean_name)
        resolved_district = top.get("district", "")
        resolved_state = top.get("state", "")

    try:
        resolved_lat = float(resolved_lat)
        resolved_lon = float(resolved_lon)
        if not (-90.0 <= resolved_lat <= 90.0 and -180.0 <= resolved_lon <= 180.0):
            return {
                "status": "error",
                "message": f"Coordinates for '{clean_name}' are out of bounds."
            }
    except (ValueError, TypeError):
        return {
            "status": "error",
            "message": f"Invalid coordinates for '{clean_name}'."
        }

    dt = reference_dt or datetime.datetime.now(datetime.timezone.utc)
    seed = _compute_place_seed(clean_name, resolved_lat, resolved_lon)
    seed_norm = (seed % 10000) / 10000.0

    if cfg:
        base_capacity_kw = cfg["base_capacity_kw"]
        substation = cfg["substation"]
        feeders = cfg["feeders"]
        nominal_voltage = cfg.get("nominal_voltage", 230.0)
        nominal_frequency = cfg.get("nominal_frequency", 50.0)
    else:
        base_capacity_kw = round(350.0 + (seed_norm * 1400.0), 2)
        v_tier = "230/110 kV" if (seed % 2 == 0) else "110/33 kV"
        substation = f"{clean_name} {v_tier} Substation"
        nominal_voltage = 230.0
        nominal_frequency = 50.0

        prefix = re.sub(r'[^A-Z]', '', clean_name.upper())[:3]
        if not prefix:
            prefix = "FDR"
        feeders = [
            {"id": f"{prefix}-F1", "name": f"{clean_name} Commercial Corridor", "share": 0.35, "anomaly": None},
            {"id": f"{prefix}-F2", "name": f"{clean_name} Industrial Zone Feeder", "share": 0.28, "anomaly": None},
            {"id": f"{prefix}-F3", "name": f"{clean_name} Residential Grid Feeder", "share": 0.22, "anomaly": None},
            {"id": f"{prefix}-F4", "name": f"{clean_name} Essential & Healthcare Line", "share": 0.15, "anomaly": None},
        ]

    lon_offset_hours = ((resolved_lon - 78.0) * 4.0) / 60.0
    h = (dt.hour + (dt.minute / 60.0) + (dt.second / 3600.0) + lon_offset_hours) % 24.0
    curve = _diurnal_curve_multiplier(h, dt.weekday())

    current_demand_kw = round(base_capacity_kw * curve, 2)
    supply_capacity_kw = round(base_capacity_kw * 1.15, 2)
    surplus_shortfall_kw = round(supply_capacity_kw - current_demand_kw, 2)
    is_surplus = surplus_shortfall_kw >= 0

    voltage = round(nominal_voltage + ((seed % 15) - 7) * 0.35 + math.sin(h * 0.26) * 1.2, 2)
    frequency = round(nominal_frequency + ((seed % 9) - 4) * 0.02 + math.cos(h * 0.35) * 0.04, 2)
    power_kw = current_demand_kw
    current_a = round((power_kw * 1000.0) / (math.sqrt(3) * voltage * 0.92), 2)

    energy_consumed_24h_kwh = round(current_demand_kw * 18.2, 2)
    energy_supplied_24h_kwh = round(supply_capacity_kw * 20.1, 2)

    def calc_forecast(minutes: int) -> Dict[str, Any]:
        f_dt = dt + datetime.timedelta(minutes=minutes)
        f_h = (f_dt.hour + (f_dt.minute / 60.0) + lon_offset_hours) % 24.0
        f_curve = _diurnal_curve_multiplier(f_h, f_dt.weekday())
        dem = round(base_capacity_kw * f_curve, 2)
        pct = round(((dem - current_demand_kw) / current_demand_kw) * 100.0, 2) if current_demand_kw else 0.0
        return {"demand_kw": dem, "delta_pct": pct, "timestamp": f_dt.strftime("%H:%M")}

    f15 = calc_forecast(15)
    f30 = calc_forecast(30)
    f60 = calc_forecast(60)

    feeders_data = []
    for f in feeders:
        f_demand = round(current_demand_kw * f["share"], 2)
        f_supply = round(supply_capacity_kw * f["share"], 2)
        f_surplus = round(f_supply - f_demand, 2)
        f_energy = round(f_demand * 18.2, 2)
        feeders_data.append({
            "id": f["id"],
            "name": f["name"],
            "share_pct": int(f["share"] * 100),
            "demand_kw": f_demand,
            "supply_kw": f_supply,
            "surplus_kw": f_surplus,
            "energy_consumed_kwh": f_energy,
            "forecast_15m_kw": round(f15["demand_kw"] * f["share"], 2),
            "forecast_30m_kw": round(f30["demand_kw"] * f["share"], 2),
            "forecast_60m_kw": round(f60["demand_kw"] * f["share"], 2),
            "anomaly_status": f.get("anomaly") or "Normal"
        })

    feeders_data.sort(key=lambda x: x["demand_kw"], reverse=True)
    for idx, fd in enumerate(feeders_data):
        fd["is_highest_demand"] = (idx == 0)
        fd["rank"] = idx + 1

    active_alerts = []
    if not is_surplus:
        active_alerts.append({
            "place": clean_name,
            "area": "System Wide",
            "severity": "high",
            "message": f"Supply shortfall detected ({abs(surplus_shortfall_kw):.2f} kW deficit)"
        })
    for fd in feeders_data:
        if fd["anomaly_status"] != "Normal":
            active_alerts.append({
                "place": clean_name,
                "area": fd["name"],
                "severity": "medium",
                "message": fd["anomaly_status"]
            })

    history_points = []
    for step in range(8, 0, -1):
        hist_dt = dt - datetime.timedelta(minutes=step * 15)
        hist_h = (hist_dt.hour + (hist_dt.minute / 60.0) + lon_offset_hours) % 24.0
        hist_curve = _diurnal_curve_multiplier(hist_h, hist_dt.weekday())
        history_points.append({
            "timestamp": hist_dt.strftime("%H:%M"),
            "demand_kw": round(base_capacity_kw * hist_curve, 2),
            "step_label": f"-{step * 15}m"
        })
    history_points.append({
        "timestamp": dt.strftime("%H:%M"),
        "demand_kw": current_demand_kw,
        "step_label": "Now"
    })

    forecast_points = [
        {"timestamp": f15["timestamp"], "demand_kw": f15["demand_kw"], "step_label": "+15m", "delta_pct": f15["delta_pct"]},
        {"timestamp": f30["timestamp"], "demand_kw": f30["demand_kw"], "step_label": "+30m", "delta_pct": f30["delta_pct"]},
        {"timestamp": f60["timestamp"], "demand_kw": f60["demand_kw"], "step_label": "+60m", "delta_pct": f60["delta_pct"]}
    ]

    return {
        "status": "success",
        "place": {
            "name": clean_name,
            "display_name": resolved_display,
            "lat": round(resolved_lat, 5),
            "lon": round(resolved_lon, 5),
            "district": resolved_district,
            "state": resolved_state,
            "substation": substation
        },
        "telemetry": {
            "voltage_v": voltage,
            "current_a": current_a,
            "power_kw": power_kw,
            "frequency_hz": frequency,
            "current_demand_kw": current_demand_kw,
            "available_supply_kw": supply_capacity_kw,
            "surplus_shortfall_kw": surplus_shortfall_kw,
            "is_surplus": is_surplus,
            "energy_consumed_24h_kwh": energy_consumed_24h_kwh,
            "energy_supplied_24h_kwh": energy_supplied_24h_kwh,
            "period": "Last 24 Hours",
            "freshness": "Live (Fresh, polled every 5s)",
            "is_fresh": True,
            "last_updated": dt.strftime("%Y-%m-%d %H:%M:%S UTC")
        },
        "forecasts": {
            "15m": f15,
            "30m": f30,
            "60m": f60
        },
        "timeseries": {
            "history": history_points,
            "forecast": forecast_points
        },
        "feeders_comparison": feeders_data,
        "active_alerts": active_alerts
    }

