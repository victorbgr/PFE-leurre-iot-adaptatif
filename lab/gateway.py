"""Front MQTT endpoint and loopback-only demonstration coordinator."""

import argparse
import asyncio
import logging
import os
import re
import secrets
import socket
import time

from paho.mqtt.client import topic_matches_sub

from lab.backends import BackendFeeds
from lab.bandit import ContextualBandit
from lab.brain import prepare_model
from lab.contract import BAIT, CATALOG, CHECK, CONTROL, DESK_PREFIX, TELEMETRY
from lab.mqtt_wire import Fields, ProtocolError, connect_fields, packet, read_packet, subscriptions, text
from lab.session import FILTERS, Session, catalog
from lab.store import Store, db_path

FRONT_PORT, ADMIN_PORT = 1883, 8099
READINGS = {topic for topic in FILTERS if topic_matches_sub(topic, TELEMETRY)}


class Peer:
    def __init__(self, writer, label, bandit):
        clean = re.sub("[^a-zA-Z0-9_.-]", "_", label)[:48] or "client"
        self.name = f"{clean}-{secrets.token_hex(3)}"
        self.writer = writer
        self.filters = set()
        self.session = Session(bandit)

    def emit(self, name, payload, retained=False):
        if self.writer.is_closing():
            return
        if self.writer.transport.get_write_buffer_size() > 65536:
            self.writer.close()
            return
        self.writer.write(packet(0x31 if retained else 0x30, text(name) + payload))


class Gateway:
    def __init__(self, store):
        self.store = store
        self.bandit = ContextualBandit.from_file(os.getenv("LAB_BANDIT_MODEL"))
        saved = self.store.load_bandit_state()
        if saved:
            self.bandit.load_state(saved)
        self.run = None
        self.in_demo = False
        self.at_desk = False
        self.starting = False
        self.peers = set()
        self.handshakes = 0
        self.feeds = BackendFeeds(asyncio.get_running_loop(), self.sample)

    def begin(self, mode="live"):
        self.run = self.store.begin(mode)
        for zone, (_, sample) in self.feeds.latest.items():
            self.store.sample(self.run, zone, sample)
        return self.run

    def record(self, peer, action, topic="", payload=b""):
        previous = peer.session.profile
        if topic and topic not in FILTERS and topic not in (CONTROL, CHECK):
            topic = "[hors périmètre]"
        observation = peer.session.observe(action, topic, payload, send_clone=self.feeds.clone_command,
                                           on_switch=self.feeds.fork_clone)
        self.store.event(self.run, peer.name, observation)
        if (observation.route == "clone" and (observation.switched or previous != observation.profile)
                and CATALOG in peer.filters):
            peer.emit(CATALOG, catalog(observation.profile, observation.route, peer.session.lure))
            peer.session.expose_lure()
        elif action == "subscribe" and topic == CATALOG \
                and observation.route == "clone" and observation.reply:
            peer.session.expose_lure()
        if observation.bandit_feedback:
            self.store.bandit_event(self.run, peer.name, observation.bandit_feedback, observation.ts)
            self.store.save_bandit_state(self.bandit.export_state())
        return observation

    def sample(self, zone, sample):
        if self.run is not None:
            self.store.sample(self.run, zone, sample)
        body = sample.wire()
        for peer in self.peers:
            if peer.session.route == zone and peer.filters & READINGS:
                peer.emit(TELEMETRY, body)

    def retained(self, peer):
        cached = self.feeds.latest.get(peer.session.route)
        if cached and time.monotonic() - cached[0] < 6:
            peer.emit(TELEMETRY, cached[1].wire(), retained=True)

    def frame(self, peer, header, body):
        if (header, body) == (0xE0, b""):
            return False
        if (header, body) == (0xC0, b""):
            peer.writer.write(packet(0xD0))
        elif header == 0x82:
            mid, items = subscriptions(body)
            replies, codes = [], bytearray()
            for topic, qos in items:
                # A QoS 1/2 subscription may receive QoS 0 (granted in SUBACK).
                out = self.record(peer, "subscribe", topic)
                if topic not in FILTERS:
                    codes.append(0x80)
                    continue
                codes.append(0)
                peer.filters.add(topic)
                if out.reply:
                    replies.append((topic, out.reply))
            peer.writer.write(packet(0x90, mid + codes))
            if any(t in READINGS for t, _ in items):
                self.retained(peer)
            for topic, reply in replies:
                peer.emit(topic, reply)
        elif header == 0xA2:
            mid, items = subscriptions(body, unsubscribe=True)
            for topic, _ in items:
                peer.filters.discard(topic)
                self.record(peer, "unsubscribe", topic)
            peer.writer.write(packet(0xB0, mid))
        elif header == 0x30:
            f = Fields(body)
            topic = f.string()
            if not topic or "+" in topic or "#" in topic:
                raise ProtocolError("invalid publication topic")
            self.record(peer, "publish", topic, f.take(f.remaining()))
        else:
            raise ProtocolError("unsupported packet")
        return True

    async def serve(self, reader, writer):
        peer = None
        try:
            if self.handshakes + len(self.peers) >= 32:
                return
            self.handshakes += 1
            try:
                header, body = await asyncio.wait_for(read_packet(reader), timeout=6)
                if header != 0x10:
                    return
                label, keepalive = connect_fields(body)
            finally:
                self.handshakes -= 1
            desk = label.startswith(DESK_PREFIX)
            # One shared mutable clone: never mix a desk visit with another exercise.
            # The label only groups observations; it cannot grant broker permissions.
            if (self.starting or self.at_desk or (desk and (self.in_demo or self.peers))
                    or not self.feeds.available()):
                writer.write(packet(0x20, b"\x00\x03"))
                await writer.drain()
                return
            if self.run is None:
                self.starting = True
                try:
                    await asyncio.wait_for(self.feeds.reset_clone(os.urandom(16)), 3)
                    self.begin("interactive" if desk else "live")
                    self.at_desk = desk
                finally:
                    self.starting = False
            peer = Peer(writer, label, self.bandit)
            self.peers.add(peer)
            self.record(peer, "connect")
            writer.write(packet(0x20, b"\x00\x00"))
            await writer.drain()
            while True:
                header, body = await asyncio.wait_for(
                    read_packet(reader), timeout=min(120, keepalive * 1.5) if keepalive else 120)
                if not self.frame(peer, header, body):
                    break
                await asyncio.wait_for(writer.drain(), timeout=4)
        except (EOFError, OSError, TimeoutError, ValueError):
            pass
        finally:
            if peer:
                self.record(peer, "disconnect")
                self.peers.discard(peer)
                if not self.peers and not self.in_demo:
                    self.store.end(self.run)
                    self.run = None
                    self.at_desk = False
                    self.feeds.mirroring = True
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass

    async def manage(self, reader, writer):
        # No destination, command payload or SQL is accepted on the admin channel.
        try:
            line = (await asyncio.wait_for(reader.readline(), 2)).decode("ascii").strip()
            result = "NO"
            if line == "STATUS":
                result = "READY" if self.feeds.available() else "WAIT"
            elif line == "START" and not (self.peers or self.in_demo or self.starting):
                if self.feeds.available():
                    self.starting = True
                    try:
                        await asyncio.wait_for(self.feeds.reset_clone(os.urandom(16)), 3)
                        self.in_demo = True
                        result = self.begin()
                    finally:
                        self.starting = False
            elif line.startswith("FINISH ") and line[7:] == self.run and self.in_demo:
                if not self.peers:
                    self.store.end(self.run)
                    self.run, self.in_demo = None, False
                    self.feeds.mirroring = True
                    result = "OK"
            writer.write(result.encode() + b"\n")
            await writer.drain()
        except (OSError, TimeoutError, ValueError):
            pass
        finally:
            writer.close()
            await writer.wait_closed()

    async def run_forever(self):
        front = await asyncio.start_server(self.serve, "0.0.0.0", FRONT_PORT, limit=16384)
        admin = await asyncio.start_server(self.manage, "127.0.0.1", ADMIN_PORT, limit=256)
        logging.info("MQTT facade and local coordinator listening")
        try:
            async with front, admin:
                await asyncio.gather(front.serve_forever(), admin.serve_forever())
        finally:
            self.feeds.close()
            self.store.close()


def admin_request(message):
    with socket.create_connection(("127.0.0.1", ADMIN_PORT), timeout=5) as conn:
        conn.sendall(message.encode("ascii") + b"\n")
        return conn.makefile("rb").readline(128).decode().strip()


async def serve():
    logging.info("Decision : %s", "XGBoost CPU + regles" if prepare_model() else "regles locales")
    await Gateway(Store(db_path())).run_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--health", action="store_true")
    args = parser.parse_args()
    if args.health:
        try:
            raise SystemExit(0 if admin_request("STATUS") == "READY" else 1)
        except OSError:
            raise SystemExit(1)
    logging.basicConfig(level=logging.INFO)
    asyncio.run(serve())
