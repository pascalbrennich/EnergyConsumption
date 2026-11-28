"""NILM engine: step detection, signature clustering and plug-based training.

This module has no Home Assistant imports so it can be unit-tested on its own.
All timestamps are UNIX seconds (float), all power values are watts.
"""
from __future__ import annotations

import statistics
import uuid
from collections import deque
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class StepEvent:
    """A detected transition between two steady power levels."""

    ts: float
    delta: float
    level_before: float
    level_after: float


class StepDetector:
    """Detects steps between steady states in a power signal.

    Steady state: the signal stays inside a tolerance band around a base level.
    When it leaves the band, a transition starts. The transition ends once the
    last ``stable_samples`` samples are inside a band again (or after
    ``max_transition`` seconds). The difference between the two levels is the step.
    Short spikes (inrush current, controller overshoot) that return to the old
    level produce a delta below ``min_delta`` and are discarded.
    """

    def __init__(
        self,
        min_delta: float,
        stable_samples: int = 3,
        abs_tol: float | None = None,
        rel_tol: float = 0.03,
        max_transition: float = 30.0,
    ) -> None:
        self.min_delta = min_delta
        self.stable_samples = max(2, stable_samples)
        self.abs_tol = abs_tol if abs_tol is not None else max(10.0, min_delta * 0.3)
        self.rel_tol = rel_tol
        self.max_transition = max_transition
        self.base: float | None = None
        self._in_transition = False
        self._t_start = 0.0
        self._pre = 0.0
        self._window: list[float] = []

    def _tol(self, level: float) -> float:
        return max(self.abs_tol, abs(level) * self.rel_tol)

    def feed(self, ts: float, power: float) -> StepEvent | None:
        if self.base is None:
            self.base = power
            return None

        if not self._in_transition:
            if abs(power - self.base) <= self._tol(self.base):
                # follow slow drift inside the band
                self.base += 0.1 * (power - self.base)
                return None
            self._in_transition = True
            self._t_start = ts
            self._pre = self.base
            self._window = [power]
            return None

        self._window.append(power)
        recent = self._window[-self.stable_samples :]
        if len(recent) < self.stable_samples:
            return None
        level = statistics.fmean(recent)
        stable = max(recent) - min(recent) <= self._tol(level)
        timed_out = ts - self._t_start >= self.max_transition
        if not stable and not timed_out:
            return None
        if not stable:
            level = statistics.median(recent)
        return self._finish(level)

    def _finish(self, level: float) -> StepEvent | None:
        delta = level - self._pre
        event = None
        if abs(delta) >= self.min_delta:
            event = StepEvent(self._t_start, delta, self._pre, level)
        self.base = level
        self._in_transition = False
        self._window = []
        return event


MAX_COMPONENTS = 8
RESTORE_MAX_GAP = 600.0  # s; older running state is not trusted after a restart


@dataclass
class Component:
    """One stage of an appliance (heater, motor, pump …): a cluster of similar on-steps."""

    id: str
    centroid: float = 0.0
    count: int = 0


@dataclass
class Appliance:
    """A device made of one or more components, optionally named by the user.

    Discovered signatures start with exactly one component. Multi-stage devices
    (washing machine, dishwasher) collect further components through plug
    training or when the user merges signatures into them. Each component keeps
    its own centroid, so a 2000 W heater and a 150 W motor are never averaged.
    """

    id: str
    count: int = 0
    components: list[Component] = field(default_factory=list)
    name: str | None = None
    ignored: bool = False
    durations: list[float] = field(default_factory=list)
    energy_kwh: float = 0.0
    first_seen: float = 0.0
    last_seen: float = 0.0
    plug_entity: str | None = None
    stats: dict[str, float] = field(
        default_factory=lambda: {
            "plug_events": 0,
            "matched": 0,
            "false_positive": 0,
            "mae_w": 0.0,
        }
    )

    @property
    def avg_duration(self) -> float | None:
        return statistics.median(self.durations) if self.durations else None

    @property
    def main_component(self) -> Component | None:
        return max(self.components, key=lambda c: c.count, default=None)

    @property
    def centroid(self) -> float:
        """Centroid of the most frequently seen component."""
        main = self.main_component
        return main.centroid if main else 0.0

    def component(self, component_id: str | None) -> Component | None:
        return next((c for c in self.components if c.id == component_id), None)


@dataclass
class Instance:
    """One running activation of an appliance."""

    id: str
    appliance_id: str
    power: float
    start: float
    component_id: str = ""


def _new_id() -> str:
    return uuid.uuid4().hex[:8]


class NilmEngine:
    """Turns a total power signal into per-appliance power and energy."""

    def __init__(
        self,
        min_delta: float = 60.0,
        stable_samples: int = 3,
        min_occurrences: int = 3,
        match_window: float = 10.0,
        rel_tol: float = 0.08,
        off_rel_tol: float = 0.20,
        plug_min_delta: float = 15.0,
    ) -> None:
        self.min_delta = min_delta
        self.stable_samples = stable_samples
        self.min_occurrences = min_occurrences
        self.match_window = match_window
        self.rel_tol = rel_tol
        self.off_rel_tol = off_rel_tol
        self.abs_tol = max(15.0, min_delta * 0.3)
        self.plug_min_delta = plug_min_delta

        self.detector = StepDetector(min_delta, stable_samples)
        self.appliances: dict[str, Appliance] = {}
        self.running: list[Instance] = []
        self.events: deque[dict[str, Any]] = deque(maxlen=200)
        self.history: deque[tuple[float, float]] = deque(maxlen=900)
        self.total = 0.0
        self.unmatched_off = 0
        self._last_ts: float | None = None
        self._excess_since: float | None = None
        self._restored_at: float | None = None

        self._plug_detectors: dict[str, StepDetector] = {}
        self.plug_power: dict[str, float] = {}
        self._pending_main: deque[dict[str, Any]] = deque(maxlen=100)
        self._pending_plug: deque[dict[str, Any]] = deque(maxlen=100)

    # ------------------------------------------------------------------ helpers
    def _tol(self, centroid: float) -> float:
        return max(self.abs_tol, abs(centroid) * self.rel_tol)

    def appliance_power(self, appliance_id: str) -> float:
        return sum(i.power for i in self.running if i.appliance_id == appliance_id)

    def is_running(self, appliance_id: str) -> bool:
        return any(i.appliance_id == appliance_id for i in self.running)

    @property
    def now(self) -> float:
        return self._last_ts or 0.0

    @property
    def residual(self) -> float:
        return self.total - sum(i.power for i in self.running)

    def named(self) -> list[Appliance]:
        return [a for a in self.appliances.values() if a.name]

    def _log(self, ts: float, kind: str, delta: float, app: Appliance | None) -> None:
        self.events.append(
            {
                "ts": ts,
                "kind": kind,
                "delta": round(delta, 1),
                "appliance_id": app.id if app else None,
            }
        )

    # ------------------------------------------------------------- main signal
    def process(self, ts: float, power: float) -> list[str]:
        """Feed one total-power sample. Returns ids of newly created appliances."""
        created: list[str] = []
        self.total = power
        self.history.append((ts, power))
        if self._restored_at is not None:
            if ts - self._restored_at > RESTORE_MAX_GAP:
                self.running = []
            self._restored_at = None

        if self._last_ts is not None:
            dt = max(0.0, min(ts - self._last_ts, 60.0))
            for inst in self.running:
                app = self.appliances.get(inst.appliance_id)
                if app:
                    app.energy_kwh += inst.power * dt / 3_600_000
        self._last_ts = ts

        event = self.detector.feed(ts, power)
        if event is not None:
            if event.delta > 0:
                new = self._handle_on(event)
                if new:
                    created.append(new)
            else:
                self._handle_off(event)

        self._expire_instances(ts)
        self._sanity_check(ts)
        self._expire_pending(ts)
        self._update_mae()
        return created

    def _match_cluster(self, delta: float) -> tuple[Appliance, Component] | None:
        best, best_err = None, None
        for app in self.appliances.values():
            for comp in app.components:
                if comp.count == 0:
                    continue
                err = abs(delta - comp.centroid)
                if err <= self._tol(comp.centroid) and (best_err is None or err < best_err):
                    best, best_err = (app, comp), err
        return best

    def _update_centroid(self, app: Appliance, comp: Component, delta: float) -> None:
        weight = min(comp.count, 50)
        comp.centroid = (comp.centroid * weight + delta) / (weight + 1)
        comp.count += 1
        app.count += 1

    def _owner(self, component_id: str) -> tuple[Appliance, Component] | None:
        for app in self.appliances.values():
            if comp := app.component(component_id):
                return app, comp
        return None

    def _component_for(self, app: Appliance, delta: float) -> Component:
        """The component of ``app`` that fits ``delta``, or a new one."""
        best = min(app.components, key=lambda c: abs(c.centroid - delta), default=None)
        if best is not None and abs(best.centroid - delta) <= self._tol(best.centroid):
            return best
        if len(app.components) >= MAX_COMPONENTS:
            weakest = min(app.components, key=lambda c: c.count)
            self._drop_component(app, weakest)
        comp = Component(_new_id(), delta, 0)
        app.components.append(comp)
        return comp

    def _drop_component(self, app: Appliance, comp: Component) -> None:
        app.components.remove(comp)
        app.count = max(0, app.count - comp.count)
        self.running = [i for i in self.running if i.component_id != comp.id]

    def _collapse(self, app: Appliance) -> None:
        """Combine components of one appliance whose centroids drifted together."""
        changed = True
        while changed:
            changed = False
            comps = sorted(app.components, key=lambda c: c.centroid)
            for a, b in zip(comps, comps[1:]):
                if b.centroid - a.centroid > self._tol(a.centroid) / 2:
                    continue
                keep, gone = (a, b) if a.count >= b.count else (b, a)
                total = keep.count + gone.count
                if total:
                    keep.centroid = (keep.centroid * keep.count + gone.centroid * gone.count) / total
                keep.count = total
                app.components.remove(gone)
                for inst in self.running:
                    if inst.component_id == gone.id:
                        inst.component_id = keep.id
                for pend in self._pending_main:
                    if pend.get("comp") == gone.id:
                        pend["comp"] = keep.id
                changed = True
                break

    def _handle_on(self, ev: StepEvent) -> str | None:
        match = self._match_cluster(ev.delta)
        created = None
        if match is None:
            app = Appliance(id=_new_id(), first_seen=ev.ts)
            comp = Component(_new_id(), ev.delta, 0)
            app.components.append(comp)
            self.appliances[app.id] = app
            created = app.id
        else:
            app, comp = match
        self._update_centroid(app, comp, ev.delta)
        app.last_seen = ev.ts
        inst = Instance(_new_id(), app.id, ev.delta, ev.ts, comp.id)
        self.running.append(inst)
        self._log(ev.ts, "on", ev.delta, app)
        self._pending_main.append(
            {
                "ts": ev.ts,
                "delta": ev.delta,
                "instance": inst.id,
                "app": app.id,
                "comp": comp.id,
                "matched": False,
            }
        )
        self._try_match_plugs()
        self._auto_merge(comp.id)
        return created if created in self.appliances else None

    def _handle_off(self, ev: StepEvent) -> None:
        magnitude = -ev.delta
        best, best_err = None, None
        for inst in self.running:
            err = abs(inst.power - magnitude)
            tol = max(self.abs_tol, inst.power * self.off_rel_tol)
            if err <= tol and (best_err is None or err < best_err):
                best, best_err = inst, err
        if best is None:
            if self._step_down(ev.ts, magnitude):
                return
            self.unmatched_off += 1
            self._log(ev.ts, "off_unknown", ev.delta, None)
            return
        self.running.remove(best)
        app = self.appliances.get(best.appliance_id)
        if app:
            app.durations.append(ev.ts - best.start)
            app.durations = app.durations[-50:]
            app.last_seen = ev.ts
        self._log(ev.ts, "off", ev.delta, app)

    def _step_down(self, ts: float, magnitude: float) -> bool:
        """A device switching off in stages (oil burner, oven, washer).

        Starts with one big on-step and drops in several smaller steps. A drop
        clearly smaller than a running activation lowers that activation's power
        instead of being discarded; the last drop then matches the remainder
        and ends it. The most recently started candidate wins.
        """
        candidates = [
            i
            for i in self.running
            if magnitude <= 0.85 * i.power and i.power - magnitude >= self.min_delta * 0.5
        ]
        if not candidates:
            return False
        inst = max(candidates, key=lambda i: i.start)
        inst.power -= magnitude
        self._log(ts, "step_down", -magnitude, self.appliances.get(inst.appliance_id))
        return True

    def _expire_instances(self, ts: float) -> None:
        keep = []
        for inst in self.running:
            app = self.appliances.get(inst.appliance_id)
            limit = 6 * 3600.0
            if app and len(app.durations) >= 3:
                limit = max(600.0, 3 * max(app.durations))
            if app and ts - inst.start <= limit:
                keep.append(inst)
            elif app:
                self._log(ts, "timeout", -inst.power, app)
        self.running = keep

    def _sanity_check(self, ts: float) -> None:
        """Running instances can never draw more than the house in total.

        Only checked in steady state and only if the excess persists for a
        while, so a pending off-step gets the chance to be matched first.
        """
        if self.detector._in_transition:
            return
        excess = sum(i.power for i in self.running) - self.total
        limit = self.abs_tol * 2 + 0.1 * max(self.total, 0)
        if not self.running or excess <= limit:
            self._excess_since = None
            return
        if self._excess_since is None:
            self._excess_since = ts
            return
        if ts - self._excess_since < 15:
            return
        while self.running and excess > limit:
            victim = min(self.running, key=lambda i: abs(i.power - excess))
            self.running.remove(victim)
            self._log(ts, "dropped", -victim.power, self.appliances.get(victim.appliance_id))
            excess = sum(i.power for i in self.running) - self.total
        self._excess_since = None

    def _auto_merge(self, component_id: str) -> None:
        """Merge signatures whose centroids drifted together.

        Two components of the same appliance are combined. An unnamed signature
        close to a component of another appliance is absorbed by it; two named
        devices are never merged automatically.
        """
        found = self._owner(component_id)
        if not found:
            return
        app, comp = found
        self._collapse(app)
        if app.component(component_id) is None:
            return
        for other in list(self.appliances.values()):
            if other is app:
                continue
            for oc in other.components:
                if oc.count == 0 or abs(oc.centroid - comp.centroid) > self._tol(comp.centroid) / 2:
                    continue
                app_keep = bool(app.name or app.plug_entity)
                other_keep = bool(other.name or other.plug_entity)
                if app_keep and other_keep:
                    continue
                if app_keep or (not other_keep and app.count >= other.count):
                    self.merge(other.id, app.id)
                else:
                    self.merge(app.id, other.id)
                return

    # ----------------------------------------------------------- user actions
    def merge(self, source_id: str, target_id: str) -> None:
        """Add the components of ``source`` to ``target`` (as further stages)."""
        src = self.appliances.get(source_id)
        dst = self.appliances.get(target_id)
        if not src or not dst or src is dst:
            return
        dst.components.extend(src.components)
        dst.count += src.count
        dst.durations = (dst.durations + src.durations)[-50:]
        dst.energy_kwh += src.energy_kwh
        dst.first_seen = min((x for x in (src.first_seen, dst.first_seen) if x), default=0.0)
        dst.last_seen = max(src.last_seen, dst.last_seen)
        for inst in self.running:
            if inst.appliance_id == src.id:
                inst.appliance_id = dst.id
        for pend in self._pending_main:
            if pend["app"] == src.id:
                pend["app"] = dst.id
        for ev in self.events:
            if ev["appliance_id"] == src.id:
                ev["appliance_id"] = dst.id
        del self.appliances[src.id]
        self._collapse(dst)
        while len(dst.components) > MAX_COMPONENTS:
            self._drop_component(dst, min(dst.components, key=lambda c: c.count))

    def delete(self, appliance_id: str) -> None:
        self.running = [i for i in self.running if i.appliance_id != appliance_id]
        self.appliances.pop(appliance_id, None)

    def remove_component(self, appliance_id: str, component_id: str) -> bool:
        """Forget one stage of a device, e.g. a wrongly learned signature."""
        app = self.appliances.get(appliance_id)
        comp = app.component(component_id) if app else None
        if comp is None:
            return False
        self._drop_component(app, comp)
        return True

    def create_for_plug(self, name: str, plug_entity: str, ts: float) -> Appliance:
        app = Appliance(id=_new_id(), name=name, plug_entity=plug_entity, first_seen=ts)
        self.appliances[app.id] = app
        return app

    def link_plug(self, appliance_id: str, plug_entity: str | None) -> None:
        app = self.appliances[appliance_id]
        app.plug_entity = plug_entity
        app.stats = {"plug_events": 0, "matched": 0, "false_positive": 0, "mae_w": 0.0}
        if plug_entity:
            self._plug_detectors.pop(plug_entity, None)

    # ------------------------------------------------------- plug training
    def _plug_app(self, entity: str) -> Appliance | None:
        for app in self.appliances.values():
            if app.plug_entity == entity:
                return app
        return None

    def process_plug(self, entity: str, ts: float, power: float) -> None:
        self.plug_power[entity] = power
        det = self._plug_detectors.get(entity)
        if det is None:
            det = StepDetector(self.plug_min_delta, stable_samples=2, abs_tol=5.0, rel_tol=0.05)
            self._plug_detectors[entity] = det
        ev = det.feed(ts, power)
        if ev is None or ev.delta <= 0 or ev.delta < self.min_delta * 0.8:
            return
        app = self._plug_app(entity)
        if app is None:
            return
        app.stats["plug_events"] += 1
        self._pending_plug.append(
            {"ts": ev.ts, "delta": ev.delta, "entity": entity, "app": app.id, "matched": False}
        )
        self._try_match_plugs()

    def _try_match_plugs(self) -> None:
        for p in self._pending_plug:
            if p["matched"]:
                continue
            best, best_err = None, None
            for m in self._pending_main:
                if m["matched"] or abs(m["ts"] - p["ts"]) > self.match_window:
                    continue
                err = abs(m["delta"] - p["delta"])
                if err <= max(self.abs_tol, 0.25 * p["delta"]) and (best_err is None or err < best_err):
                    best, best_err = m, err
            if best is None:
                continue
            p["matched"] = best["matched"] = True
            self._learn(p["app"], best)

    def _learn(self, app_id: str, main_ev: dict[str, Any]) -> None:
        app = self.appliances.get(app_id)
        if app is None:
            return
        app.stats["matched"] += 1
        current = main_ev["app"]
        if current != app.id:
            src = self.appliances.get(current)
            if src and not src.name and not src.plug_entity:
                # the unnamed signature is a stage of this device: absorb it
                # as its own component instead of averaging it into another one
                self.merge(src.id, app.id)
            else:
                # step was credited to another named device: take it over
                if src and (sc := src.component(main_ev.get("comp"))):
                    sc.count -= 1
                    src.count = max(0, src.count - 1)
                    if sc.count <= 0:
                        src.components.remove(sc)
                comp = self._component_for(app, main_ev["delta"])
                self._update_centroid(app, comp, main_ev["delta"])
                for inst in self.running:
                    if inst.id == main_ev["instance"]:
                        inst.appliance_id = app.id
                        inst.component_id = comp.id
                main_ev["comp"] = comp.id
                self._collapse(app)
            main_ev["app"] = app.id
        app.last_seen = max(app.last_seen, main_ev["ts"])

    def _expire_pending(self, ts: float) -> None:
        horizon = ts - self.match_window - 2
        while self._pending_main and self._pending_main[0]["ts"] < horizon:
            m = self._pending_main.popleft()
            app = self.appliances.get(m["app"])
            if not m["matched"] and app and app.plug_entity:
                app.stats["false_positive"] += 1
        while self._pending_plug and self._pending_plug[0]["ts"] < horizon:
            self._pending_plug.popleft()

    def _update_mae(self) -> None:
        for app in self.appliances.values():
            if not app.plug_entity or app.plug_entity not in self.plug_power:
                continue
            err = abs(self.appliance_power(app.id) - self.plug_power[app.plug_entity])
            app.stats["mae_w"] = 0.99 * app.stats.get("mae_w", 0.0) + 0.01 * err

    @staticmethod
    def accuracy(app: Appliance) -> dict[str, float | None]:
        s = app.stats
        matched = s.get("matched", 0)
        plug = s.get("plug_events", 0)
        fp = s.get("false_positive", 0)
        return {
            "recall": round(matched / plug, 3) if plug else None,
            "precision": round(matched / (matched + fp), 3) if (matched + fp) else None,
            "mae_w": round(s.get("mae_w", 0.0), 1),
        }

    # ---------------------------------------------------------- persistence
    def to_dict(self) -> dict[str, Any]:
        return {
            "appliances": [asdict(a) for a in self.appliances.values()],
            "running": [asdict(i) for i in self.running],
            "saved_at": self._last_ts,
        }

    def load(self, data: dict[str, Any]) -> None:
        self.appliances = {}
        for raw in data.get("appliances", []):
            raw = dict(raw)
            comps = raw.pop("components", None)
            centroid = raw.pop("centroid", 0.0)
            if comps is None:
                # storage from before components existed: one signature per device
                comps = (
                    [{"id": _new_id(), "centroid": centroid, "count": raw["count"]}]
                    if raw.get("count")
                    else []
                )
            app = Appliance(**raw, components=[Component(**c) for c in comps])
            self.appliances[app.id] = app
        # devices that were on at shutdown stay on, so their off-step still
        # finds a partner after a restart; discarded if the gap was too long
        self.running = [
            Instance(**raw)
            for raw in data.get("running", [])
            if raw.get("appliance_id") in self.appliances
        ]
        self._restored_at = data.get("saved_at")
