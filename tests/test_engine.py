"""Simulation tests for the NILM engine (run with: python -m pytest tests/)."""
import importlib.util
import pathlib
import random
import sys

_spec = importlib.util.spec_from_file_location(
    "engine", pathlib.Path(__file__).parents[1] / "custom_components/nilm/engine.py"
)
engine_mod = importlib.util.module_from_spec(_spec)
sys.modules["engine"] = engine_mod
_spec.loader.exec_module(engine_mod)
NilmEngine = engine_mod.NilmEngine

DEVICES = {
    "kettle": (2000, 180),
    "oven": (2800, 2400),
    "microwave": (1200, 120),
    "fridge": (110, 900),
    "coffee": (1380, 60),
}


def simulate(seconds, seed=1, starts_per_hour=3):
    rng = random.Random(seed)
    schedule = []  # (start, end, name)
    t = 0
    while t < seconds:
        t += rng.expovariate(starts_per_hour / 3600)
        name = rng.choice(list(DEVICES))
        p, dur = DEVICES[name]
        schedule.append((int(t), int(t + dur * rng.uniform(0.8, 1.2)), name))

    def power_at(ts):
        on = {n for s, e, n in schedule if s <= ts < e}
        total = 150 + rng.gauss(0, 4)
        per = {}
        for n in on:
            per[n] = DEVICES[n][0] * rng.uniform(0.99, 1.01)
            total += per[n]
        return total, per

    return schedule, power_at


def test_discovers_devices_and_tracks_energy():
    eng = NilmEngine(min_delta=60, min_occurrences=3)
    _, power_at = simulate(2 * 86400)
    for ts in range(2 * 86400):
        total, _ = power_at(ts)
        eng.process(float(ts), total)

    centroids = sorted(round(a.centroid) for a in eng.appliances.values() if a.count >= 3)
    for p, _ in DEVICES.values():
        assert any(abs(c - p) < p * 0.08 for c in centroids), (p, centroids)


def test_plug_training_names_cluster():
    eng = NilmEngine(min_delta=60)
    _, power_at = simulate(86400, seed=7)
    app = eng.create_for_plug("Kaffeemaschine", "sensor.plug", 0)
    for ts in range(86400):
        total, per = power_at(ts)
        eng.process(float(ts), total)
        eng.process_plug("sensor.plug", float(ts), per.get("coffee", 1.5))

    acc = eng.accuracy(eng.appliances[app.id])
    assert eng.appliances[app.id].count > 0
    assert acc["recall"] is not None and acc["recall"] > 0.8, acc
    assert abs(eng.appliances[app.id].centroid - 1380) < 80


WASHER_HEATER, WASHER_MOTOR, WASHER_SPIN = 2300, 150, 450


def washer_power(t):
    """One 90 min washing cycle starting at t=0: motor pulses, heater, spin."""
    if t < 0 or t >= 5400:
        return 0.0
    p = 0.0
    if t < 4200 and t % 30 < 20:  # drum turns 20 s, pauses 10 s
        p += WASHER_MOTOR
    if 125 <= t < 1025:  # heating phase, 15 min
        p += WASHER_HEATER
    if 4200 <= t < 4500 or 4800 <= t < 5100:  # two spin phases
        p += WASHER_SPIN
    return p


def run_with_washer(eng, seconds, cycle_starts, seed=3):
    _, power_at = simulate(seconds, seed=seed, starts_per_hour=1)
    rng = random.Random(seed)
    plug_kwh = 0.0
    for ts in range(seconds):
        total, _ = power_at(ts)
        washer = sum(washer_power(ts - s) for s in cycle_starts)
        washer *= rng.uniform(0.99, 1.01)
        plug_kwh += washer / 3_600_000
        eng.process(float(ts), total + washer)
        eng.process_plug("sensor.washer", float(ts), washer + 1.0)
    return plug_kwh


def test_multi_stage_device_keeps_separate_components():
    eng = NilmEngine(min_delta=60)
    app = eng.create_for_plug("Waschmaschine", "sensor.washer", 0)
    seconds = 86400
    plug_kwh = run_with_washer(eng, seconds, cycle_starts=[3600, 25000, 50000, 70000])

    washer = eng.appliances[app.id]
    centroids = sorted(round(c.centroid) for c in washer.components)
    assert any(abs(c - WASHER_HEATER) < 150 for c in centroids), centroids
    assert any(abs(c - WASHER_MOTOR) < 30 for c in centroids), centroids
    # nothing averaged between the stages
    assert not any(600 < c < 2000 for c in centroids), centroids
    assert abs(washer.energy_kwh - plug_kwh) < 0.3 * plug_kwh, (washer.energy_kwh, plug_kwh)


def test_merge_adds_component_instead_of_averaging():
    eng = NilmEngine(min_delta=60)
    for ts, p in [(0, 100), (10, 2100), (20, 100), (30, 250), (40, 100)]:
        for s in range(5):
            eng.process(float(ts + s), float(p))
    apps = sorted(eng.appliances.values(), key=lambda a: a.centroid)
    small, big = apps[0], apps[-1]
    big.name = "Waschmaschine"
    eng.merge(small.id, big.id)
    centroids = sorted(round(c.centroid) for c in big.components)
    assert centroids == [150, 2000], centroids
    assert eng.remove_component(big.id, big.main_component.id)
    assert len(big.components) == 1


def test_load_migrates_old_storage():
    eng = NilmEngine()
    eng.load({"appliances": [{"id": "a1", "centroid": 1999.0, "count": 5, "name": "Kessel"}]})
    app = eng.appliances["a1"]
    assert [round(c.centroid) for c in app.components] == [1999]
    assert app.components[0].count == 5
    restored = NilmEngine()
    restored.load(eng.to_dict())
    assert round(restored.appliances["a1"].centroid) == 1999


def burner_power(t):
    """Oil burner: +605 W at start, ignition off after 15 s, blower off after 8 min."""
    if t < 0:
        return 0.0
    if t < 15:
        return 605.0
    if t < 480:
        return 390.0
    if t < 600:
        return 130.0  # pump runs on
    return 0.0


def test_stepwise_switch_off_ends_device():
    eng = NilmEngine(min_delta=60)
    starts = [1000, 5000, 9000, 13000]
    true_kwh = 0.0
    for ts in range(16000):
        p = sum(burner_power(ts - s) for s in starts)
        true_kwh += p / 3_600_000
        eng.process(float(ts), 300 + p)
    kinds = [e["kind"] for e in eng.events]
    assert "off_unknown" not in kinds, kinds
    assert kinds.count("step_down") == 2 * len(starts), kinds
    assert not eng.running
    burner = max(eng.appliances.values(), key=lambda a: a.count)
    assert abs(burner.centroid - 605) < 30
    assert abs(burner.avg_duration - 600) < 10, burner.durations
    assert abs(burner.energy_kwh - true_kwh) < 0.05 * true_kwh, (burner.energy_kwh, true_kwh)


def test_running_devices_survive_restart():
    eng = NilmEngine(min_delta=60)
    for ts in range(100):
        eng.process(float(ts), 300 + (2000 if ts >= 50 else 0))
    assert len(eng.running) == 1
    saved = eng.to_dict()

    restarted = NilmEngine(min_delta=60)
    restarted.load(saved)
    for ts in range(130, 200):  # 30 s downtime, kettle switches off at 160
        restarted.process(float(ts), 300 + (2000 if ts < 160 else 0))
    assert not restarted.running
    assert [e["kind"] for e in restarted.events] == ["off"]

    stale = NilmEngine(min_delta=60)
    stale.load(saved)
    stale.process(5000.0, 2300)  # one hour later: running state is discarded
    assert not stale.running


if __name__ == "__main__":
    test_stepwise_switch_off_ends_device()
    test_running_devices_survive_restart()
    test_discovers_devices_and_tracks_energy()
    test_plug_training_names_cluster()
    test_multi_stage_device_keeps_separate_components()
    test_merge_adds_component_instead_of_averaging()
    test_load_migrates_old_storage()
    print("ok")
