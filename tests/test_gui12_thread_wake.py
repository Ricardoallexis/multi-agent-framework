# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Run-thread stream notifications use the read API and keep the polling fallback."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

import pytest


JS = Path(__file__).resolve().parents[1] / "multiagent" / "gui" / "static" / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


@needs_node
def test_wake_delay_reads_after_quiet_and_limits_a_burst():
    script = f"import {{ POLL_MS, THREAD_WAKE_MS, threadWakeDelay }} from {json.dumps((JS / 'thread-model.js').as_uri())};\n" + """
      let lastReadAt = null;
      const reads = [];
      const read = (at) => { if (threadWakeDelay(lastReadAt, at) === 0) { reads.push(at); lastReadAt = at; } };
      read(0);                         // an isolated event reads immediately
      for (let at = 500; at < 10000; at += 500) read(at);
      read(12000);                     // one last read after the burst goes quiet
      console.log(JSON.stringify({poll: POLL_MS, wake: THREAD_WAKE_MS, reads,
        tooSoon: reads.some((at, index) => index && at - reads[index - 1] < THREAD_WAKE_MS),
        wait: threadWakeDelay(lastReadAt, 12500), quiet: threadWakeDelay(lastReadAt, 14000)}));
    """
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                            encoding="utf-8", timeout=60)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"poll": 4000, "wake": 2000,
                                        "reads": [0, 2000, 4000, 6000, 8000, 12000],
                                        "tooSoon": False, "wait": 1500, "quiet": 0}


def test_run_thread_follows_its_stream_and_closes_it():
    source = (JS / "thread.js").read_text(encoding="utf-8")
    run = source[source.index("export function RunThread"):source.index("// AVA-T05: the message box")]
    assert 'import { parseBlock, startStream } from "./stream.js";' in source
    assert 'session: "framework:" + runId' in run
    assert 'after: streamAfter(current.current)' in run   # RND-T10: was String(current.current.cursor)
    assert 'onEvent: () => {' in run and 'const readNow = wake();' in run
    assert 'const page = await apiGet("/gui/api/threads/runs/"' in run
    assert 'timer = setInterval(() => { if (!isTerminal(current.current.status)) wake(); }, POLL_MS)' in run
    assert 'if (isTerminal(current.current.status)) wakeControl.current?.stop();' in run
    assert 'return () => { stop(); wakeControl.current = null;' in run
    assert 'stopStream();' in run
    assert 'if (stopped || document.hidden || isTerminal(current.current.status)) return;' in run
    assert 'if (!readNow) quietTimer = setTimeout(wake, THREAD_WAKE_MS)' in run
    stop = run[run.index('const stop = () => {'):run.index('const wake = () => {')]
    assert 'clearInterval(timer);' in stop


@needs_node
def test_run_thread_wake_timers_cover_isolated_and_in_flight_events_and_stop_at_terminal():
    source = (JS / "thread.js").read_text(encoding="utf-8")
    run = source[source.index("export function RunThread"):]
    effect = run[run.index("  useEffect(() => {"):run.index("  }, [runId, token]);") + len("  }, [runId, token]);")]
    script = "const effect = " + json.dumps(effect) + ";\n" + """
      function scenario() {
        let now = 0, nextId = 0, onEvent, streamStops = 0, cleanup;
        const timeouts = new Map(), intervals = new Map(), reads = [];
        const current = { current: { status: "running" } };
        const inFlight = { current: false }, ticket = { current: 0 }, wakeControl = { current: null };
        const context = {
          Date: { now: () => now }, current, inFlight, ticket, wakeControl,
          runId: "run", token: "token", document: { hidden: false, addEventListener() {}, removeEventListener() {} },
          createThread: () => ({ status: "running" }),
          setThread() {}, setReviewView() {}, setRunLimit() {}, setRunSteps() {}, setDecisions() {}, setError() {},
          isTerminal: (status) => status === "completed", THREAD_WAKE_MS: 2000, POLL_MS: 4000,
          threadWakeDelay: (last, time) => last === null ? 0 : Math.max(0, 2000 - (time - last)),
          streamAfter: () => "0",
          startStream: ({ onEvent: event }) => { onEvent = event; return () => { streamStops++; }; },
          setTimeout: (fn, delay) => { const id = ++nextId; timeouts.set(id, { at: now + delay, fn }); return id; },
          clearTimeout: (id) => timeouts.delete(id),
          setInterval: (fn, delay) => { const id = ++nextId; intervals.set(id, { fn, delay }); return id; },
          clearInterval: (id) => intervals.delete(id),
          useEffect: (fn) => { cleanup = fn(); },
          load: (full = false) => {
            inFlight.current = true;
            wakeControl.current?.markRead(now);
            if (full) { inFlight.current = false; return Promise.resolve(); }
            reads.push(now);
            return Promise.resolve();
          },
        };
        new Function("context", "with (context) { " + effect + " }")(context);
        const advance = (time) => {
          now = time;
          for (let attempts = 0; attempts < 100; attempts++) {
            const due = [...timeouts].find(([, timer]) => timer.at <= now);
            if (!due) return;
            timeouts.delete(due[0]); due[1].fn();
          }
          throw new Error("timer did not settle");
        };
        return { ready: () => Promise.resolve(), event: () => onEvent(), advance,
          finish: (status) => { current.current.status = status; if (status === "completed") wakeControl.current?.stop(); inFlight.current = false; },
          reads, timeouts, intervals, streamStops: () => streamStops, cleanup: () => cleanup() };
      }
      const isolated = scenario();
      await isolated.ready();
      isolated.advance(2001); isolated.event(); isolated.finish("running");
      isolated.advance(4001);
      const isolatedResult = { reads: isolated.reads.length, pending: isolated.timeouts.size };
      isolated.cleanup();

      const cooldown = scenario();
      await cooldown.ready();
      cooldown.advance(500); cooldown.event();
      cooldown.advance(2000); cooldown.finish("running");
      cooldown.advance(2500);
      const cooldownResult = { reads: cooldown.reads.length, pending: cooldown.timeouts.size };
      cooldown.cleanup();

      const burst = scenario();
      await burst.ready();
      burst.advance(2001); burst.event(); burst.finish("running");
      burst.advance(2100); burst.event();
      burst.advance(2200); burst.event();
      burst.advance(4001); burst.finish("running");
      burst.advance(4200);
      const burstResult = { reads: burst.reads.length, pending: burst.timeouts.size };
      burst.cleanup();

      const inFlight = scenario();
      await inFlight.ready();
      inFlight.advance(2001); inFlight.event();
      inFlight.advance(2100); inFlight.event();
      inFlight.advance(4100);
      inFlight.finish("running");
      inFlight.advance(4200);
      const inFlightResult = { reads: inFlight.reads.length, pending: inFlight.timeouts.size };
      inFlight.cleanup();

      const terminal = scenario();
      await terminal.ready();
      terminal.advance(2001); terminal.event(); terminal.finish("completed");
      const terminalResult = { intervals: terminal.intervals.size, streamStops: terminal.streamStops() };
      terminal.cleanup();
      console.log(JSON.stringify({ isolatedResult, cooldownResult, burstResult, inFlightResult, terminalResult }));
    """
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                            encoding="utf-8", timeout=60)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "isolatedResult": {"reads": 1, "pending": 0},
        "cooldownResult": {"reads": 1, "pending": 0},
        "burstResult": {"reads": 2, "pending": 0},
        "inFlightResult": {"reads": 2, "pending": 0},
        "terminalResult": {"intervals": 0, "streamStops": 1},
    }


@needs_node
def test_run_thread_quiet_read_cancels_a_residual_wake_timer():
    source = (JS / "thread.js").read_text(encoding="utf-8")
    run = source[source.index("export function RunThread"):]
    effect = run[run.index("  useEffect(() => {"):run.index("  }, [runId, token]);") + len("  }, [runId, token]);")]
    script = "const effect = " + json.dumps(effect) + ";\n" + """
      let now = 0, nextId = 0, onEvent;
      const timeouts = new Map(), reads = [];
      const current = { current: { status: "running" } };
      const inFlight = { current: false }, ticket = { current: 0 }, wakeControl = { current: null };
      const context = {
        Date: { now: () => now }, current, inFlight, ticket, wakeControl,
        runId: "run", token: "token", document: { hidden: false, addEventListener() {}, removeEventListener() {} },
        createThread: () => ({ status: "running" }),
        setThread() {}, setReviewView() {}, setRunLimit() {}, setRunSteps() {}, setDecisions() {}, setError() {},
        isTerminal: (status) => status === "completed", THREAD_WAKE_MS: 2000, POLL_MS: 4000,
        threadWakeDelay: (last, time) => last === null ? 0 : Math.max(0, 2000 - (time - last)),
        streamAfter: () => "0",
        startStream: ({ onEvent: event }) => { onEvent = event; return () => {}; },
        setTimeout: (fn, delay) => { const id = ++nextId; timeouts.set(id, { at: now + delay, fn }); return id; },
        clearTimeout: (id) => timeouts.delete(id),
        setInterval: () => ++nextId, clearInterval() {},
        useEffect: (fn) => { fn(); },
        load: (full = false) => {
          inFlight.current = true;
          wakeControl.current?.markRead(now);
          if (full) { inFlight.current = false; return Promise.resolve(); }
          reads.push(now);
          return Promise.resolve();
        },
      };
      new Function("context", "with (context) { " + effect + " }")(context);
      await Promise.resolve();
      const advance = (time) => {
        now = time;
        for (let attempts = 0; attempts < 100; attempts++) {
          const due = [...timeouts].find(([, timer]) => timer.at <= now);
          if (!due) return;
          timeouts.delete(due[0]); due[1].fn();
        }
        throw new Error("timer did not settle");
      };
      advance(2001); onEvent();         // first read remains in flight
      advance(2200); onEvent();         // event schedules quiet and retry timers
      advance(4101);                   // retry sees the in-flight read and reschedules
      advance(4199); inFlight.current = false;
      advance(4200);                   // quiet timer starts the closing read
      inFlight.current = false;       // its response arrives before the retry
      advance(4201);                   // a stale retry can schedule an extra read
      advance(6200);                   // no third read after the cooldown
      console.log(JSON.stringify({ reads, pending: timeouts.size }));
    """
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                            encoding="utf-8", timeout=60)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"reads": [2001, 4200], "pending": 0}


@needs_node
def test_rnd_t10_the_stream_opens_at_the_store_wide_cursor_and_falls_back_to_the_run_cursor():
    script = f"import {{ createThread, mergeThread, streamAfter }} from {json.dumps((JS / 'thread-model.js').as_uri())};\n" + """
      const entry = { seq: 3, kind: "step", step_id: "a", attempt: 1 };
      const fresh = mergeThread(createThread(), { cursor: 3, stream_cursor: 41, status: "running", entries: [entry] });
      const older = mergeThread(createThread(), { cursor: 3, status: "running", entries: [entry] });
      // a later page that lacks the key (or is behind) never lowers what the thread has seen
      const kept = mergeThread(fresh, { cursor: 3, status: "running", entries: [] });
      const empty = mergeThread(createThread(), { cursor: 0, stream_cursor: 0, status: "running", entries: [] });
      console.log(JSON.stringify({ fresh: streamAfter(fresh), older: streamAfter(older), kept: streamAfter(kept),
        empty: streamAfter(empty), initial: streamAfter(createThread()) }));
    """
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                            encoding="utf-8", timeout=60)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"fresh": "41", "older": "3", "kept": "41", "empty": "0", "initial": "0"}
