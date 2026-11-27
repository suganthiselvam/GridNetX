"""
GridNetX MQTT Publisher
Simulates smart-meter telemetry and publishes JSON payloads to Mosquitto MQTT broker.
Local-only development: connects strictly to 127.0.0.1:1883.
"""

import json
import logging
import random
import signal
import sys
import time
import uuid
from datetime import datetime, timezone

import paho.mqtt.client as mqtt

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [Publisher] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("GridNetXPublisher")

# Configuration constants
BROKER_HOST = "127.0.0.1"
BROKER_PORT = 1883
TOPIC_TELEMETRY = "gridnetx/sensor/telemetry"
PUBLISH_INTERVAL_SECONDS = 5
CLIENT_ID = "gridnetx_smartmeter_sim"

running = True


def handle_shutdown(signum, frame):
    global running
    logger.info("Shutdown signal received. Stopping publisher...")
    running = False


signal.signal(signal.SIGINT, handle_shutdown)
signal.signal(signal.SIGTERM, handle_shutdown)


def on_connect(client, userdata, flags, reason_code, properties=None):
    if reason_code == 0:
        logger.info(
            f"Successfully connected to MQTT broker at {BROKER_HOST}:{BROKER_PORT} (rc={reason_code})"
        )
    else:
        logger.error(f"Failed to connect to broker: reason_code={reason_code}")


def on_disconnect(client, userdata, disconnect_flags, reason_code, properties=None):
    logger.warning(f"Disconnected from MQTT broker: reason_code={reason_code}")


def on_publish(client, userdata, mid, reason_code, properties=None):
    logger.debug(f"Message {mid} published with code {reason_code}")


def generate_telemetry_payload() -> dict:
    """
    Generate realistic smart-meter telemetry values matching GridNetX model specifications.
    Includes explicit simulation indicator and unique message_id for traceability.
    """
    voltage = round(random.uniform(110.0, 130.0), 2)
    current = round(random.uniform(5.0, 15.0), 2)
    power = round(voltage * current, 2)
    frequency = round(random.uniform(59.5, 60.5), 2)
    energy = round(random.uniform(1000.0, 2000.0), 2)
    timestamp = datetime.now(timezone.utc).isoformat()
    msg_id = str(uuid.uuid4())

    return {
        "message_id": msg_id,
        "timestamp": timestamp,
        "voltage": voltage,
        "current": current,
        "power": power,
        "frequency": frequency,
        "energy": energy,
        "simulated": True,
    }


def main():
    logger.info("Initializing GridNetX MQTT Publisher...")
    logger.info(f"Target broker: {BROKER_HOST}:{BROKER_PORT}, Topic: {TOPIC_TELEMETRY}")

    client = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id=CLIENT_ID,
    )
    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_publish = on_publish

    try:
        client.connect(BROKER_HOST, BROKER_PORT, keepalive=60)
    except Exception as e:
        logger.error(f"Connection attempt to {BROKER_HOST}:{BROKER_PORT} failed: {e}")
        logger.error("Please verify that the Mosquitto broker service is running.")
        sys.exit(1)

    client.loop_start()

    logger.info(f"Publisher loop started. Publishing every {PUBLISH_INTERVAL_SECONDS} seconds. Press Ctrl+C to stop.")

    try:
        while running:
            payload = generate_telemetry_payload()
            payload_json = json.dumps(payload)
            result = client.publish(TOPIC_TELEMETRY, payload_json, qos=1)

            logger.info(
                f"Published [mid={result.mid}] V={payload['voltage']}V, I={payload['current']}A, "
                f"P={payload['power']}W, F={payload['frequency']}Hz, E={payload['energy']}kWh"
            )

            # Sleep in small increments to respond quickly to shutdown signals
            for _ in range(PUBLISH_INTERVAL_SECONDS * 10):
                if not running:
                    break
                time.sleep(0.1)
    finally:
        logger.info("Disconnecting publisher client...")
        client.loop_stop()
        client.disconnect()
        logger.info("Publisher terminated cleanly.")


if __name__ == "__main__":
    main()
