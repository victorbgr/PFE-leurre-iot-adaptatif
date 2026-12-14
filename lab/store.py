"""Single writer per run; dashboard readers can tail the WAL concurrently."""

import os
import sqlite3
import time
import uuid
from pathlib import Path


def db_path():
    return Path(os.getenv("LAB_DB", "data/lab.sqlite3"))


class Store:
    def __init__(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=5, isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS runs(
              id TEXT PRIMARY KEY, mode TEXT NOT NULL, started REAL NOT NULL, ended REAL);
            CREATE TABLE IF NOT EXISTS events(
              id INTEGER PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs, ts REAL NOT NULL,
              session TEXT NOT NULL, action TEXT NOT NULL, topic TEXT NOT NULL,
              profile TEXT NOT NULL, route TEXT NOT NULL, reason TEXT NOT NULL,
              switched INTEGER NOT NULL, latency_ms REAL NOT NULL, effect TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS samples(
              id INTEGER PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs, ts REAL NOT NULL,
              zone TEXT NOT NULL, temperature REAL NOT NULL, pressure REAL NOT NULL,
              valve_open INTEGER NOT NULL, status TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS bandit_feedback(
              id INTEGER PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs, ts REAL NOT NULL,
              session TEXT NOT NULL, profile TEXT NOT NULL, arm TEXT NOT NULL,
              followups INTEGER NOT NULL, reward INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS bandit_state(
              profile TEXT NOT NULL, arm TEXT NOT NULL, alpha REAL NOT NULL, beta REAL NOT NULL,
              PRIMARY KEY(profile,arm));
            CREATE INDEX IF NOT EXISTS events_run ON events(run_id,id);
            CREATE INDEX IF NOT EXISTS samples_run ON samples(run_id,zone,id);
            CREATE INDEX IF NOT EXISTS bandit_feedback_run ON bandit_feedback(run_id,id);
        """)

    def begin(self, mode, ts=None):
        ident = f"{mode}-{uuid.uuid4().hex[:10]}"
        self.db.execute("INSERT INTO runs VALUES (?,?,?,NULL)",
                        (ident, mode, time.time() if ts is None else ts))
        return ident

    def end(self, run, ts=None):
        self.db.execute("UPDATE runs SET ended=? WHERE id=? AND ended IS NULL",
                        (time.time() if ts is None else ts, run))

    def event(self, run, session, observation):
        o = observation
        self.db.execute(
            """INSERT INTO events(run_id,ts,session,action,topic,profile,route,reason,
               switched,latency_ms,effect) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (run, o.ts, session, o.action, o.topic, o.profile, o.route, o.reason,
             int(o.switched), o.latency_ms, o.effect))

    def sample(self, run, zone, sample, ts=None):
        self.db.execute(
            """INSERT INTO samples(run_id,ts,zone,temperature,pressure,valve_open,status)
               VALUES (?,?,?,?,?,?,?)""",
            (run, time.time() if ts is None else ts, zone, sample.temperature,
             sample.pressure, int(sample.valve_open), sample.status))

    def bandit_event(self, run, session, feedback, ts=None):
        self.db.execute(
            """INSERT INTO bandit_feedback(run_id,ts,session,profile,arm,followups,reward)
               VALUES (?,?,?,?,?,?,?)""",
            (run, time.time() if ts is None else ts, session, feedback["profile"],
             feedback["arm"], feedback["followups"], feedback["reward"]))

    def load_bandit_state(self):
        rows = self.db.execute("SELECT profile,arm,alpha,beta FROM bandit_state").fetchall()
        return {profile: {arm: [alpha, beta]} for profile, arm, alpha, beta in rows}

    def save_bandit_state(self, state):
        rows = [(profile, arm, pair[0], pair[1])
                for profile, arms in state.items() for arm, pair in arms.items()]
        self.db.executemany(
            """INSERT INTO bandit_state(profile,arm,alpha,beta) VALUES (?,?,?,?)
               ON CONFLICT(profile,arm) DO UPDATE SET alpha=excluded.alpha,beta=excluded.beta""",
            rows)

    def close(self):
        self.db.close()
