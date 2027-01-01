"""Optional Observer seam for attaching side-channel telemetry (e.g. JFR, cgroup, Prom)."""

from __future__ import annotations

from typing import Any, Protocol, Sequence

from percuss.models import Hypothesis


class Observer(Protocol):
    """Adapter interface invoked around each hypothesis execution."""

    name: str

    def before_hypothesis(self, hypothesis: Hypothesis) -> None: ...

    def after_hypothesis(
        self,
        hypothesis: Hypothesis,
        started_at: str,
        finished_at: str,
    ) -> dict[str, Any]: ...


class ObserverManager:
    """Safely coordinates zero or more observers; failures never break a run or verdict."""

    def __init__(self, observers: Sequence[Observer] | None = None) -> None:
        self._observers: list[Observer] = list(observers) if observers else []

    def before(self, hypothesis: Hypothesis) -> dict[str, dict[str, Any]]:
        errors: dict[str, dict[str, Any]] = {}
        for obs in self._observers:
            try:
                obs.before_hypothesis(hypothesis)
            except Exception as exc:  # noqa: BLE001
                errors[obs.name] = {"error": f"before_hypothesis failed: {exc}"}
        return errors

    def after(
        self,
        hypothesis: Hypothesis,
        started_at: str,
        finished_at: str,
        prior_errors: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        collected: dict[str, Any] = dict(prior_errors) if prior_errors else {}
        for obs in self._observers:
            if obs.name in collected:
                continue
            try:
                data = obs.after_hypothesis(hypothesis, started_at, finished_at)
                if isinstance(data, dict):
                    collected[obs.name] = data
                elif data is not None:
                    collected[obs.name] = {"value": data}
            except Exception as exc:  # noqa: BLE001
                collected[obs.name] = {"error": f"after_hypothesis failed: {exc}"}
        return collected
