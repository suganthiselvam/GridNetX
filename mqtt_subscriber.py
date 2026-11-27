"""
GridNetX MQTT Subscriber
Subscribes to smart-meter telemetry from Mosquitto MQTT broker, validates payloads,
and persists valid readings and alerts into the existing SQLite database via SQLAlchemy.
Local-only development: connects strictly to 127.0.0.1:1883.
"""

from collections import deque
from datetime import datetime, timezone
import json
import logging
import signal
import sys
import time

import paho.mqtt.client as mqtt

# Import existing SQLAlchemy models and session from app.py
from app import Alert, SensorReading, Session

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [Subscriber] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("GridNetXSubscriber")

# Configuration constants
BROKER_HOST = "127.0.0.1"
BROKER_PORT = 1883
TOPIC_TELEMETRY = "gridnetx/sensor/telemetry"
CLIENT_ID = "gridnetx_storage_subscriber"

# In-memory deduplication cache (sliding window of recent message IDs)
MAX_DEDUP_CACHE_SIZE = 1000
seen_message_ids = set()
seen_message_queue = deque()

running = True


def handle_shutdown(signum, frame):
    global running
    logger.info("Shutdown signal received. Stopping subscriber...")
    running = False


signal.signal(signal.SIGINT, handle_shutdown)
signal.signal(signal.SIGTERM, handle_shutdown)


def parse_timestamp(ts_str: str) -> datetime:
    """Safely parse ISO timestamp string into a UTC naive datetime for SQLite compatibility."""
    try:
        dt = datetime.fromisoformat(ts_str)
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt
    except Exception as e:
        logger.warning(f"Could not parse timestamp '{ts_str}', using UTC now: {e}")
        return datetime.now(timezone.utc).replace(tzinfo=None)


def validate_payload(data: dict) -> tuple[bool, str]:
    """
    Validate incoming telemetry payload for required fields, types, and realistic physical ranges.
    Returns (is_valid, error_message).
    """
    if not isinstance(data, dict):
        return False, "Payload must be a JSON object"

    required_fields = ["voltage", "current", "power", "frequency", "energy"]
    for field in required_fields:
        if field not in data:
            return False, f"Missing required field: '{field}'"
        val = data[field]
        if not isinstance(val, (int, float)) or isinstance(val, bool):
            return False, f"Field '{field}' must be a numeric value, got {type(val).__name__}"

    voltage = float(data["voltage"])
    current = float(data["current"])
    power = float(data["power"])
    frequency = float(data["frequency"])
    energy = float(data["energy"])

    # Physical range validations for grid sensor readings
    if not (80.0 <= voltage <= 300.0):
        return False, f"Voltage out of valid range [80, 300] V: {voltage}"
    if not (0.0 <= current <= 100.0):
        return False, f"Current out of valid range [0, 100] A: {current}"
    if power < 0.0:
        return False, f"Power cannot be negative: {power}"
    if not (45.0 <= frequency <= 65.0):
        return False, f"Frequency out of valid range [45, 65] Hz: {frequency}"
    if energy < 0.0:
        return False, f"Energy cannot be negative: {energy}"

    return True, ""


def process_telemetry_message(payload_bytes: bytes) -> bool:
    """
    Decode, validate, deduplicate, and persist incoming telemetry to the database.
    Preserves existing alert threshold logic.
    """
    try:
        payload_text = payload_bytes.decode("utf-8")
        data = json.loads(payload_text)
    except UnicodeDecodeError as e:
        logger.error(f"Malformed payload (UTF-8 decode failed): {e}")
        return False
    except json.JSONDecodeError as e:
        logger.error(f"Malformed payload (Invalid JSON): {e}")
        return False

    is_valid, err_msg = validate_payload(data)
    if not is_valid:
        logger.warning(f"Rejected invalid payload: {err_msg} | Data: {data}")
        return False

    # 1. In-memory message_id deduplication check
    msg_id = data.get("message_id")
    if msg_id:
        if msg_id in seen_message_ids:
            logger.info(f"Duplicate message_id '{msg_id}' detected in memory cache. Skipping insert.")
            return True
        seen_message_ids.add(msg_id)
        seen_message_queue.append(msg_id)
        if len(seen_message_queue) > MAX_DEDUP_CACHE_SIZE:
            oldest = seen_message_queue.popleft()
            seen_message_ids.discard(oldest)

    # 2. Database persistence with safe session lifecycle
    ts_obj = parse_timestamp(data.get("timestamp", ""))
    voltage = round(float(data["voltage"]), 2)
    current = round(float(data["current"]), 2)
    power = round(float(data["power"]), 2)
    frequency = round(float(data["frequency"]), 2)
    energy = round(float(data["energy"]), 2)
    simulated = bool(data.get("simulated", True))

    session = Session()
    try:
        # Database-level deduplication: check for identical reading at the exact timestamp
        existing = (
            session.query(SensorReading)
            .filter_by(
                timestamp=ts_obj,
                voltage=voltage,
                current=current,
                power=power,
            )
            .first()
        )
        if existing:
            logger.info(
                f"Duplicate reading detected in database (timestamp={ts_obj}, V={voltage}, I={current}). Skipping insert."
            )
            return True

        reading = SensorReading(
            timestamp=ts_obj,
            voltage=voltage,
            current=current,
            power=power,
            frequency=frequency,
            energy=energy,
            simulated=simulated,
        )
        session.add(reading)

        # Preserve existing alert-generation behavior and thresholds from app.py
        alert_msgs = []
        if voltage > 125:
            alert_msgs.append("High voltage")
        if current > 12:
            alert_msgs.append("High current")

        for msg in alert_msgs:
            session.add(Alert(timestamp=ts_obj, message=msg, acknowledged=False))

        session.commit()
        logger.info(
            f"Stored reading: V={voltage}V, I={current}A, P={power}W, F={frequency}Hz, "
            f"E={energy}kWh | Alerts generated: {alert_msgs if alert_msgs else 'None'}"
        )
        return True
    except Exception as e:
        session.rollback()
        logger.error(f"Database error while storing reading: {e}", exc_info=True)
        return False
    finally:
        session.close()


def on_connect(client, userdata, flags, reason_code, properties=None):
    if reason_code == 0:
        logger.info(
            f"Successfully connected to MQTT broker at {BROKER_HOST}:{BROKER_PORT} (rc={reason_code})"
        )
        # Subscribe with QoS 1
        client.subscribe(TOPIC_TELEMETRY, qos=1)
        logger.info(f"Subscribed to topic: '{TOPIC_TELEMETRY}' (QoS 1)")
    else:
        logger.error(f"Failed to connect to broker: reason_code={reason_code}")


def on_disconnect(client, userdata, disconnect_flags, reason_code, properties=None):
    logger.warning(f"Disconnected from MQTT broker: reason_code={reason_code}")


def on_message(client, userdata, msg):
    logger.debug(f"Received message on {msg.topic}: length={len(msg.payload)} bytes")
    process_telemetry_message(msg.payload)


def main():
    logger.info("Initializing GridNetX MQTT Subscriber...")
    logger.info(f"Target broker: {BROKER_HOST}:{BROKER_PORT}, Topic: {TOPIC_TELEMETRY}")

    client = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id=CLIENT_ID,
    )
    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_message = on_message

    try:
        client.connect(BROKER_HOST, BROKER_PORT, keepalive=60)
    except Exception as e:
        logger.error(f"Connection attempt to {BROKER_HOST}:{BROKER_PORT} failed: {e}")
        logger.error("Please verify that the Mosquitto broker service is running.")
        sys.exit(1)

    client.loop_start()

    logger.info("Subscriber loop started. Listening for telemetry messages. Press Ctrl+C to stop.")

    try:
        while running:
            time.sleep(0.5)
    finally:
        logger.info("Disconnecting subscriber client...")
        client.loop_stop()
        client.disconnect()
        logger.info("Subscriber terminated cleanly.")


if __name__ == "__main__":
    main()
