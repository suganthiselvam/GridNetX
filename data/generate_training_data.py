"""
GridNetX - Synthetic Training Data Generator
Generates reproducible synthetic smart-meter telemetry for offline machine learning model training.
Simulates a 10-day period (2,880 observations at 5-minute intervals) with diurnal load patterns.

Units:
- power: Watts (W) calculated as voltage * current
- voltage: Volts (V)
- current: Amperes (A)
- frequency: Hertz (Hz)
- energy: Kilowatt-hours (kWh, cumulative)
"""

import os
import math
import random
import csv
from datetime import datetime, timedelta

RANDOM_SEED = 42
NUM_OBSERVATIONS = 2880  # 10 days * 24 hours * 12 (5-min intervals)
INTERVAL_MINUTES = 5
START_TIME = datetime(2026, 10, 1, 0, 0, 0)
OUTPUT_DIR = os.path.join(os.path.dirname(__file__))
OUTPUT_FILE = os.path.join(OUTPUT_DIR, "synthetic_grid_load_train.csv")


def generate_synthetic_dataset(seed: int = RANDOM_SEED) -> str:
    random.seed(seed)
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    rows = []
    current_time = START_TIME
    cumulative_energy_kwh = 1000.0  # realistic starting meter baseline
    ar_noise = 0.0

    for i in range(NUM_OBSERVATIONS):
        hour = current_time.hour + (current_time.minute / 60.0)

        # Diurnal load curve: base current + morning peak + evening peak
        base_current = 7.0
        morning_peak = 3.5 * math.exp(-0.5 * ((hour - 9.0) / 1.8) ** 2)
        evening_peak = 5.0 * math.exp(-0.5 * ((hour - 19.5) / 2.0) ** 2)
        diurnal_current = base_current + morning_peak + evening_peak

        # Autoregressive smooth noise: eta ~ N(0, 0.3^2), ar_noise = 0.7 * ar_noise + eta
        eta = random.gauss(0.0, 0.3)
        ar_noise = 0.7 * ar_noise + eta

        raw_current = diurnal_current + ar_noise
        current = round(max(5.0, min(15.0, raw_current)), 2)

        # Voltage: nominal 120V with minor load-dependent drop and slight noise
        voltage_drop = (current - 7.0) * 0.2
        voltage = round(max(112.0, min(128.0, 120.0 - voltage_drop + random.gauss(0.0, 0.5))), 2)

        # Power in Watts (P = V * I)
        power = round(voltage * current, 2)

        # Grid frequency around 60.0 Hz
        frequency = round(max(59.5, min(60.5, 60.0 + random.gauss(0.0, 0.08))), 2)

        # Integrate energy: (power [W] * 5 min) / (60 min/h * 1000 W/kW)
        energy_increment = (power * INTERVAL_MINUTES) / (60.0 * 1000.0)
        cumulative_energy_kwh += energy_increment
        energy = round(cumulative_energy_kwh, 2)

        rows.append({
            "timestamp": current_time.strftime("%Y-%m-%d %H:%M:%S"),
            "voltage": voltage,
            "current": current,
            "power": power,
            "frequency": frequency,
            "energy": energy,
            "simulated": True
        })

        current_time += timedelta(minutes=INTERVAL_MINUTES)

    # Write to CSV
    fieldnames = ["timestamp", "voltage", "current", "power", "frequency", "energy", "simulated"]
    with open(OUTPUT_FILE, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    print(f"Generated {len(rows)} observations to {OUTPUT_FILE}")
    print(f"Time range: {rows[0]['timestamp']} to {rows[-1]['timestamp']}")
    return OUTPUT_FILE


if __name__ == "__main__":
    generate_synthetic_dataset()
