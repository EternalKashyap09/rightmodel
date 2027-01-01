"""A few counters in the Prometheus text format. They restart from zero with the process."""

from collections import defaultdict

BUCKETS = (0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120, 300, 600)
Labels = tuple[tuple[str, str], ...]


class Metrics:
    def __init__(self) -> None:
        self._counts: dict[tuple[str, Labels], float] = defaultdict(float)
        self._seconds = [0] * (len(BUCKETS) + 1)
        self._seconds_sum = 0.0

    def add(self, name: str, amount: float = 1, **labels: str) -> None:
        self._counts[name, tuple(sorted(labels.items()))] += amount

    def observe_latency(self, seconds: float) -> None:
        self._seconds_sum += seconds
        place = next((i for i, top in enumerate(BUCKETS) if seconds <= top), len(BUCKETS))
        self._seconds[place] += 1

    def render(self) -> str:
        lines: list[str] = []
        for name in sorted({name for name, _ in self._counts}):
            lines.append(f"# TYPE {name} counter")
            for (found, labels), value in sorted(self._counts.items()):
                if found == name:
                    inside = ",".join(f'{key}="{text}"' for key, text in labels)
                    lines.append(f"{name}{{{inside}}} {value:g}" if inside else f"{name} {value:g}")
        lines.append("# TYPE rightmodel_latency_seconds histogram")
        total = 0
        for top, count in zip([*map(str, BUCKETS), "+Inf"], self._seconds, strict=True):
            total += count
            lines.append(f'rightmodel_latency_seconds_bucket{{le="{top}"}} {total}')
        lines.append(f"rightmodel_latency_seconds_sum {self._seconds_sum:g}")
        lines.append(f"rightmodel_latency_seconds_count {total}")
        return "\n".join(lines) + "\n"
