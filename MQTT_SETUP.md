# GridNetX — MQTT Telemetry Setup Guide

This guide documents the setup and execution of the local MQTT smart-meter telemetry pipeline for GridNetX.

---

## 1. Architecture Overview

```
+--------------------------+       MQTT Topic:        +--------------------------+
|    mqtt_publisher.py     | -----------------------> |    mqtt_subscriber.py    |
| (Simulated Smart Meter)  | gridnetx/sensor/telemetry| (Validator & Ingester)   |
+--------------------------+                          +--------------------------+
             |                                                     |
     TCP 127.0.0.1:1883                                   TCP 127.0.0.1:1883
             \                                                     /
              +---------------------------------------------------+
              |          Eclipse Mosquitto MQTT Broker            |
              |             (Windows Service / Local)             |
              +---------------------------------------------------+
                                                                   |
                                                              SQLAlchemy
                                                                   v
                                                      +--------------------------+
                                                      |       gridnetx.db        |
                                                      |     (SQLite Database)    |
                                                      +--------------------------+
```

---

## 2. Prerequisites

1. **Python Virtual Environment:**
   Ensure dependencies (`paho-mqtt>=2.1.0`, `SQLAlchemy>=2.0.30`, `Flask>=3.0.3`) are installed in `.venv`.
2. **Mosquitto MQTT Broker:**
   Ensure the Mosquitto service is running and listening locally on `127.0.0.1:1883`:
   ```powershell
   sc query mosquitto
   ```

---

## 3. Running the Pipeline

To run the pipeline interactively, open three separate PowerShell/command-prompt terminals in the project folder:

### Terminal 1: Run MQTT Subscriber
Start the subscriber first so it is ready to receive and validate incoming readings:
```powershell
.\.venv\Scripts\python.exe mqtt_subscriber.py
```
- Subscribes to topic `gridnetx/sensor/telemetry` with QoS 1.
- Validates payload structure and physical ranges.
- Stores readings into the SQLite `sensor_readings` table.
- Evaluates alert thresholds (`voltage > 125` -> High voltage, `current > 12` -> High current) and persists to `alerts` table.
- Skips duplicate messages using in-memory `message_id` tracking and database existence checks.

### Terminal 2: Run MQTT Publisher
Start the simulated smart-meter publisher:
```powershell
.\.venv\Scripts\python.exe mqtt_publisher.py
```
- Generates realistic voltage (110–130 V), current (5–15 A), power, frequency (59.5–60.5 Hz), and energy (1000–2000 kWh).
- Publishes JSON telemetry every 5 seconds.
- Connects strictly to `127.0.0.1:1883` (local-only).
- Includes UUID `message_id` and `simulated: True` indicators.

### Terminal 3: Run Flask Web Dashboard (Optional)
```powershell
.\.venv\Scripts\python.exe app.py
```
- Access the web interface at `http://127.0.0.1:5000/`.
- View live charts on the `/dashboard` and `/monitor` routes.

---

## 4. Telemetry Payload Format

```json
{
  "message_id": "8f48b135-2bd0-424b-972c-e1bc1be03847",
  "timestamp": "2026-10-21T06:45:00.123456+00:00",
  "voltage": 122.45,
  "current": 9.82,
  "power": 1202.46,
  "frequency": 60.02,
  "energy": 1450.32,
  "simulated": true
}
```

---

## 5. Idempotency & Duplicate Protection

1. **In-Memory Cache:** The subscriber maintains a sliding-window set of the last 1,000 processed `message_id`s to immediately discard duplicate deliveries without hitting the database.
2. **Database Existence Filter:** The subscriber queries the database for an identical `(timestamp, voltage, current, power)` record before insertion, preventing duplicate records on network reconnects or subscriber restarts.
3. **Database Schema:** The existing SQLite schema remains unmodified. If a permanent unique column constraint on `message_id` is desired, a schema migration can be applied with user approval.

---

## 6. Stopping the Services

Press `Ctrl+C` in each terminal window. Both the publisher and subscriber handle `SIGINT` gracefully and disconnect cleanly from the broker before exiting.
