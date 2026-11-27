"""
GridNetX - Machine Learning Load Forecasting Model Trainer
Trains a scikit-learn Ridge regression model to forecast next-step grid power demand (Watts).
Evaluates performance chronologically (80% train / 20% test) against a persistence baseline.
Saves model to models/load_model.joblib and metadata to models/model_metadata.json.
Uses standard library csv and numpy (no pandas dependency).
"""

import os
import csv
import json
import numpy as np
from datetime import datetime, timezone

import joblib
from sklearn.linear_model import Ridge
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import Pipeline
from sklearn.metrics import mean_absolute_error, root_mean_squared_error, r2_score

DATA_PATH = os.path.join(os.path.dirname(__file__), "data", "synthetic_grid_load_train.csv")
MODELS_DIR = os.path.join(os.path.dirname(__file__), "models")
MODEL_PATH = os.path.join(MODELS_DIR, "load_model.joblib")
METADATA_PATH = os.path.join(MODELS_DIR, "model_metadata.json")

FEATURE_NAMES = [
    "power_lag0",
    "power_lag1",
    "power_lag2",
    "power_rolling_mean_3",
    "voltage",
    "current",
    "frequency",
    "hour_sin",
    "hour_cos"
]


def prepare_dataset(csv_path: str):
    """
    Load CSV using standard library csv, compute lag/rolling and cyclical features with numpy,
    and pair each observation t strictly with the future target P(t+1).
    No future exogenous features are leaked.
    """
    raw_rows = []
    with open(csv_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            raw_rows.append({
                "timestamp": datetime.strptime(row["timestamp"], "%Y-%m-%d %H:%M:%S"),
                "voltage": float(row["voltage"]),
                "current": float(row["current"]),
                "power": float(row["power"]),
                "frequency": float(row["frequency"]),
                "energy": float(row["energy"]),
            })

    # Ensure chronological sort
    raw_rows.sort(key=lambda r: r["timestamp"])
    n = len(raw_rows)

    X_list = []
    y_list = []
    baseline_list = []
    timestamp_list = []

    # For each index t from 2 to n - 2 (we need lags t-2, t-1, t and target t+1)
    for t in range(2, n - 1):
        curr = raw_rows[t]
        prev1 = raw_rows[t - 1]
        prev2 = raw_rows[t - 2]
        future = raw_rows[t + 1]

        # Cyclical hour features derived from current observation timestamp
        hour = curr["timestamp"].hour + (curr["timestamp"].minute / 60.0)
        hour_sin = np.sin(2.0 * np.pi * hour / 24.0)
        hour_cos = np.cos(2.0 * np.pi * hour / 24.0)

        # Lags and rolling features
        p_lag0 = curr["power"]
        p_lag1 = prev1["power"]
        p_lag2 = prev2["power"]
        p_rolling_3 = (p_lag0 + p_lag1 + p_lag2) / 3.0

        features = [
            p_lag0,
            p_lag1,
            p_lag2,
            p_rolling_3,
            curr["voltage"],
            curr["current"],
            curr["frequency"],
            hour_sin,
            hour_cos
        ]

        X_list.append(features)
        y_list.append(future["power"])
        baseline_list.append(p_lag0)  # Naive persistence: P(t+1) = P(t)
        timestamp_list.append(curr["timestamp"])

    X = np.array(X_list, dtype=np.float64)
    y = np.array(y_list, dtype=np.float64)
    baseline = np.array(baseline_list, dtype=np.float64)

    return X, y, baseline, timestamp_list


def train_and_evaluate():
    print("=" * 60)
    print("GridNetX - Training Machine Learning Load Forecasting Model")
    print("=" * 60)

    if not os.path.exists(DATA_PATH):
        raise FileNotFoundError(f"Training data not found at {DATA_PATH}. Run data/generate_training_data.py first.")

    X, y, baseline, timestamps = prepare_dataset(DATA_PATH)
    total_samples = len(X)
    split_idx = int(total_samples * 0.8)

    # Chronological 80/20 train/test split without shuffling
    X_train, X_test = X[:split_idx], X[split_idx:]
    y_train, y_test = y[:split_idx], y[split_idx:]
    baseline_test = baseline[split_idx:]
    train_times = (timestamps[0], timestamps[split_idx - 1])
    test_times = (timestamps[split_idx], timestamps[-1])

    print(f"Total aligned samples: {total_samples}")
    print(f"Training samples (80%): {len(X_train)} ({train_times[0]} to {train_times[1]})")
    print(f"Testing samples  (20%): {len(X_test)} ({test_times[0]} to {test_times[1]})")

    # Pipeline with StandardScaler and Ridge regression
    pipeline = Pipeline([
        ("scaler", StandardScaler()),
        ("ridge", Ridge(alpha=1.0, random_state=42))
    ])

    # Fit preprocessing and model strictly on training data
    pipeline.fit(X_train, y_train)

    # Predictions
    y_pred_test = pipeline.predict(X_test)

    # Evaluate Model Metrics
    model_mae = mean_absolute_error(y_test, y_pred_test)
    model_rmse = root_mean_squared_error(y_test, y_pred_test)
    model_r2 = r2_score(y_test, y_pred_test)

    # Evaluate Naive Persistence Baseline Metrics
    base_mae = mean_absolute_error(y_test, baseline_test)
    base_rmse = root_mean_squared_error(y_test, baseline_test)
    base_r2 = r2_score(y_test, baseline_test)

    print("\n--- Model Evaluation Results (Held-Out Test Set) ---")
    print(f"Trained Ridge Model:")
    print(f"  MAE:  {model_mae:.2f} Watts")
    print(f"  RMSE: {model_rmse:.2f} Watts")
    print(f"  R^2:  {model_r2:.4f}")

    print(f"\nNaive Persistence Baseline (P_t+1 = P_t):")
    print(f"  MAE:  {base_mae:.2f} Watts")
    print(f"  RMSE: {base_rmse:.2f} Watts")
    print(f"  R^2:  {base_r2:.4f}")

    mae_improvement = ((base_mae - model_mae) / base_mae) * 100
    print(f"\nImprovement over baseline MAE: {mae_improvement:.2f}%")

    # Save artifacts
    os.makedirs(MODELS_DIR, exist_ok=True)
    joblib.dump(pipeline, MODEL_PATH)
    print(f"\nSaved model artifact to: {MODEL_PATH}")

    metadata = {
        "model_type": "Ridge Regression Pipeline (StandardScaler + Ridge(alpha=1.0))",
        "library": "scikit-learn",
        "target": "power_t_plus_1",
        "target_horizon": "1 step ahead (5 minutes)",
        "units": {
            "power": "Watts (W)",
            "voltage": "Volts (V)",
            "current": "Amperes (A)",
            "frequency": "Hertz (Hz)"
        },
        "feature_names_order": FEATURE_NAMES,
        "feature_count": len(FEATURE_NAMES),
        "random_seed": 42,
        "split_method": "Chronological 80/20 (No shuffling)",
        "train_samples": len(X_train),
        "test_samples": len(X_test),
        "train_time_range": [str(train_times[0]), str(train_times[1])],
        "test_time_range": [str(test_times[0]), str(test_times[1])],
        "evaluation_metrics": {
            "model_mae_watts": round(float(model_mae), 2),
            "model_rmse_watts": round(float(model_rmse), 2),
            "model_r2_score": round(float(model_r2), 4),
            "baseline_mae_watts": round(float(base_mae), 2),
            "baseline_rmse_watts": round(float(base_rmse), 2),
            "baseline_r2_score": round(float(base_r2), 4),
            "mae_improvement_percent": round(float(mae_improvement), 2)
        },
        "training_timestamp": datetime.now(timezone.utc).isoformat(),
        "notes": "Model trained and evaluated on synthetic data; does not establish real-world grid forecasting accuracy."
    }

    with open(METADATA_PATH, "w", encoding="utf-8") as f:
        json.dump(metadata, f, indent=2)

    print(f"Saved metadata to: {METADATA_PATH}")
    return metadata


if __name__ == "__main__":
    train_and_evaluate()
