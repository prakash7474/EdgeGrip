"""Edge publisher: writes to outbox before send, publishes over MQTT QoS 1,
subscribes to ACKs, resends unacked with exponential backoff."""
from __future__ import annotations

import json
import logging
import threading
import time

import paho.mqtt.client as mqtt

from edgegrip.delivery.message import Message, new_message_id, prepare_jpeg_under_size
from edgegrip.delivery.config import Settings, load_settings
from edgegrip.delivery.outbox import Outbox

LOG = logging.getLogger("phase2.publisher")

BACKOFF_SEQUENCE = [1.0, 2.0, 4.0]
MAX_BACKOFF = 30.0


def compute_backoff(retry_count: int) -> float:
    if retry_count < len(BACKOFF_SEQUENCE):
        return BACKOFF_SEQUENCE[retry_count]
    val = BACKOFF_SEQUENCE[-1] * (2 ** (retry_count - len(BACKOFF_SEQUENCE) + 1))
    return min(val, MAX_BACKOFF)


def _make_client():
    """Create an MQTT client with QoS 1 and a persistent session.

    A persistent session lets the broker keep queued frames and ACKs while the
    other side is briefly offline. The outbox resend loop is the fallback: it
    redelivers any row that was not acked, so delivery never depends on the
    broker keeping the session.
    """
    client_id = f"edge-{new_message_id()[:8]}"
    try:
        return mqtt.Client(client_id=client_id, protocol=mqtt.MQTTv311, clean_session=False)
    except TypeError:
        # Older paho builds do not accept clean_session in the constructor.
        return mqtt.Client(client_id=client_id, protocol=mqtt.MQTTv311)


class Publisher:
    def __init__(self, settings: Settings | None = None, outbox: Outbox | None = None):
        self.settings = settings or load_settings()
        self.outbox = outbox or Outbox(self.settings.outbox_db)
        self.client = _make_client()
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message
        self._connected = threading.Event()
        self._drain_lock = threading.Lock()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._drain_thread: threading.Thread | None = None

    def start(self):
        self._connect()

    def _connect(self):
        # paho replaces the connection object on connect, so re-attach the
        # callbacks first: otherwise the ACK subscription and the ACK handler
        # are lost after the broker restarts.
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message
        self._connected.clear()
        try:
            self.client.connect(self.settings.broker_host, self.settings.broker_port, 60)
        except Exception as e:
            # Still offline (e.g. the broker is restarting). The outbox keeps
            # the rows and the drain loop sends them once the broker is back.
            LOG.warning("Publisher connect failed: %s", e)
            return
        self.client.loop_start()
        self._connected.wait(timeout=10)
        self.client.subscribe(self.settings.topic_ack, qos=1)
        self._start_drain()

    def _start_drain(self):
        # One drain loop per start; a reconnect restarts it and it picks up
        # whatever was left unacked when the broker was down.
        with self._drain_lock:
            if self._drain_thread is not None and self._drain_thread.is_alive():
                return
            self._drain_thread = threading.Thread(target=self._drain_loop, daemon=True)
            self._drain_thread.start()

    def stop(self):
        self._stop.set()
        try:
            self.client.loop_stop()
            self.client.disconnect()
        except Exception:
            pass

    def _on_connect(self, client, userdata, flags, rc):
        if rc == 0:
            self._connected.set()
            LOG.info("Edge connected to broker")
        else:
            LOG.warning("Edge connect rc=%s", rc)

    def _on_message(self, client, userdata, msg):
        try:
            payload = msg.payload.decode("utf-8")
            data = json.loads(payload)
            mid = data.get("message_id")
            if mid:
                if self.outbox.mark_acked(mid):
                    LOG.info("ACK received for %s", mid)
        except Exception as e:
            LOG.warning("Bad ACK: %s", e)

    def send_frame(self, jpeg_bytes: bytes, *, message_id: str | None = None,
                   attempt: int = 1, frame_timestamp: str = "", deadline: float = 0.0) -> str:
        # prepare/compress to under ~100KB
        prepared = prepare_jpeg_under_size(jpeg_bytes, max_kb=100.0)
        msg = self.outbox.enqueue(prepared, message_id=message_id, attempt=attempt,
                                  frame_timestamp=frame_timestamp, deadline=deadline)
        self._publish_message(msg)
        return msg.message_id

    def _publish_message(self, msg: Message) -> bool:
        """Publish one row and mark it sent only when the broker accepted it.

        Returns True when the broker accepted the publish. While offline the
        row stays pending and the drain loop sends it on reconnect, so nothing
        is lost between the broker restarts.
        """
        try:
            if not self._connected.is_set():
                # Offline: keep the row pending and let the drain loop send it.
                return False
            info = self.client.publish(self.settings.topic_publish, msg.to_json(), qos=1)
            if getattr(info, "rc", None) != mqtt.MQTT_ERR_SUCCESS:
                LOG.warning("Publish not accepted by broker for %s: rc=%s", msg.message_id, info.rc)
                return False
            self.outbox.mark_sent(msg.message_id)
            return True
        except Exception as e:
            LOG.warning("Publish failed for %s: %s", msg.message_id, e)
            return False

    def _drain_loop(self):
        # Runs in a background thread: resends rows that are pending or sent
        # and past their next_retry_at, oldest first, and advances their retry
        # schedule. While offline, nothing is published; the next cycle retries.
        def loop():
            while not self._stop.is_set():
                try:
                    now = time.time()
                    entries = self.outbox.get_unacked_for_resend(now)
                    if entries:
                        if self._connected.is_set():
                            for entry in entries:
                                if self._stop.is_set():
                                    break
                                msg = Message(
                                    message_id=entry.message_id,
                                    created_at=entry.created_at,
                                    payload=entry.payload_b64,
                                    attempt=getattr(entry, "attempt", 1) or 1,
                                    frame_timestamp=getattr(entry, "frame_timestamp", "") or "",
                                    deadline=float(getattr(entry, "deadline", 0.0) or 0.0),
                                )
                                backoff = compute_backoff(entry.retry_count)
                                if self._publish_message(msg):
                                    self.outbox.schedule_retry(entry.message_id, entry.retry_count, backoff)
                                    LOG.info("Resent %s (retry %d)", entry.message_id, entry.retry_count + 1)
                                else:
                                    # The broker went away between the check and
                                    # the publish; the next cycle tries again.
                                    self.outbox.schedule_retry(entry.message_id, entry.retry_count, backoff)
                        else:
                            # Offline: wait one cycle, then retry.
                            pass
                    time.sleep(0.5)
                except Exception as e:
                    LOG.warning("Drain error: %s", e)
                    time.sleep(1)
        t = threading.Thread(target=loop, daemon=True)
        t.start()
        self._drain_thread = t
