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


if __name__ == "__main__":
    test_discovers_devices_and_tracks_energy()
    test_plug_training_names_cluster()
    print("ok")
