"""Hosting adapter for durable message dispatch, independent of the desktop pet."""
import logging
import threading


class MessagePump(threading.Thread):
    def __init__(self, dispatch, interval=2):
        super().__init__(daemon=True, name='message-dispatch')
        self.dispatch, self.interval = dispatch, interval
        self.stop_event = threading.Event()

    def run(self):
        while not self.stop_event.is_set():
            try:
                self.dispatch()
            except Exception:
                logging.getLogger(__name__).exception('Message dispatch failed; durable rows remain pending')
            self.stop_event.wait(self.interval)

    def close(self):
        self.stop_event.set()
