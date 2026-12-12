"""Online estimators. Everything the quoting model needs is learned while trading."""
from __future__ import annotations

import math
from collections import deque

from mm.core.types import BookTop, Side

LN2 = math.log(2.0)


class EwmaVol:
    """Time-scaled EWMA volatility (ticks per sqrt-second), sampled at >= 1 s spacing
    so that bid-ask bounce does not inflate it."""

    def __init__(self, halflife_s: float = 30.0, prior_sigma: float = 1.0,
                 sample_ns: int = 1_000_000_000) -> None:
        self.halflife_s = halflife_s
        self.sample_ns = sample_ns
        self._var = prior_sigma**2
        self._last: tuple[int, float] | None = None

    def update(self, t_ns: int, mid: float) -> None:
        if self._last is None:
            self._last = (t_ns, mid)
            return
        dt_ns = t_ns - self._last[0]
        if dt_ns < self.sample_ns:
            return
        dt = dt_ns / 1e9
        weight = 1.0 - math.exp(-LN2 * dt / self.halflife_s)
        self._var += weight * ((mid - self._last[1]) ** 2 / dt - self._var)
        self._last = (t_ns, mid)

    @property
    def sigma(self) -> float:
        return max(math.sqrt(self._var), 1e-6)


class FillIntensity:
    """Fits lambda(delta) = A * exp(-kappa * delta) from our own quoting history.

    Exposure and fills are kept per 1-tick distance bucket with exponential forgetting,
    shrunk towards the prior, then fitted by weighted least squares on log-rate.
    """

    def __init__(self, window_s: float = 300.0, prior_A: float = 1.0, prior_kappa: float = 0.5,
                 prior_exposure_s: float = 5.0, min_exposure_s: float = 2.0) -> None:
        self.window_s = window_s
        self.prior_A = prior_A
        self.prior_kappa = prior_kappa
        self.prior_exposure_s = prior_exposure_s
        self.min_exposure_s = min_exposure_s
        self._exposure: dict[int, float] = {}
        self._fills: dict[int, float] = {}
        self._last_ns = 0

    def _decay(self, t_ns: int) -> None:
        if t_ns <= self._last_ns:
            return
        factor = math.exp(-(t_ns - self._last_ns) / 1e9 / self.window_s)
        self._last_ns = t_ns
        for table in (self._exposure, self._fills):
            for key in table:
                table[key] *= factor

    @staticmethod
    def _bucket(delta_ticks: float) -> int:
        return min(max(round(delta_ticks), 0), 50)

    def record_exposure(self, t_ns: int, side: Side, delta_ticks: float, dt_ns: int) -> None:
        self._decay(t_ns)
        key = self._bucket(delta_ticks)
        self._exposure[key] = self._exposure.get(key, 0.0) + dt_ns / 1e9

    def record_fill(self, t_ns: int, side: Side, delta_ticks: float) -> None:
        self._decay(t_ns)
        key = self._bucket(delta_ticks)
        self._fills[key] = self._fills.get(key, 0.0) + 1.0

    def params(self) -> tuple[float, float]:
        points = []
        for delta, exposure in self._exposure.items():
            if exposure < self.min_exposure_s:  # too little data: it would only echo the prior
                continue
            prior_rate = self.prior_A * math.exp(-self.prior_kappa * delta)
            weight = exposure + self.prior_exposure_s
            rate = (self._fills.get(delta, 0.0) + self.prior_exposure_s * prior_rate) / weight
            points.append((delta, math.log(max(rate, 1e-12)), weight))
        if not points:
            return self.prior_A, self.prior_kappa
        total = sum(w for _, _, w in points)
        mean_x = sum(x * w for x, _, w in points) / total
        mean_y = sum(y * w for _, y, w in points) / total
        sxx = sum(w * (x - mean_x) ** 2 for x, _, w in points)
        kappa = self.prior_kappa
        if sxx / total > 0.25:  # need spread in distances to identify the slope
            kappa = -sum(w * (x - mean_x) * (y - mean_y) for x, y, w in points) / sxx
        kappa = min(max(kappa, 0.05), 5.0)
        A = math.exp(mean_y + kappa * mean_x)
        return min(max(A, 0.01), 100.0), kappa


class OfiSignal:
    """Order-flow imbalance (Cont, Kukanov, Stoikov) over a rolling window, in [-1, 1]."""

    def __init__(self, window_ns: int = 1_000_000_000) -> None:
        self.window_ns = window_ns
        self._prev: BookTop | None = None
        self._events: deque[tuple[int, float, float]] = deque()
        self._flow = 0.0
        self._size = 0.0

    def update(self, top: BookTop) -> None:
        if top.best_bid is None or top.best_ask is None:
            self._prev = None
            return
        prev, self._prev = self._prev, top
        if prev is None:
            return
        flow = 0.0
        if top.best_bid >= prev.best_bid:
            flow += top.bid_size
        if top.best_bid <= prev.best_bid:
            flow -= prev.bid_size
        if top.best_ask <= prev.best_ask:
            flow -= top.ask_size
        if top.best_ask >= prev.best_ask:
            flow += prev.ask_size
        size = top.bid_size + top.ask_size
        self._events.append((top.ts_ns, flow, size))
        self._flow += flow
        self._size += size
        while self._events[0][0] < top.ts_ns - self.window_ns:
            _, old_flow, old_size = self._events.popleft()
            self._flow -= old_flow
            self._size -= old_size

    @property
    def value(self) -> float:
        if self._size <= 0:
            return 0.0
        return min(max(self._flow / self._size, -1.0), 1.0)


class OfiBeta:
    """Ridge regression (with forgetting) of the next mid change on imbalance."""

    def __init__(self, halflife: float = 60.0, ridge: float = 1.0, clip: float = 2.0) -> None:
        self.decay = 0.5 ** (1.0 / halflife)
        self.ridge = ridge
        self.clip = clip
        self._sxx = 0.0
        self._sxy = 0.0

    def update(self, ofi: float, future_dmid: float) -> None:
        self._sxx = self.decay * self._sxx + ofi * ofi
        self._sxy = self.decay * self._sxy + ofi * future_dmid

    @property
    def beta(self) -> float:
        return min(max(self._sxy / (self._sxx + self.ridge), -self.clip), self.clip)


def microprice(bid: int, ask: int, bid_size: int, ask_size: int) -> float:
    total = bid_size + ask_size
    if total <= 0:
        return (bid + ask) / 2
    return (bid * ask_size + ask * bid_size) / total


class ToxicityPosterior:
    """Beta-style estimate of the share of our fills that are informed (Glosten-Milgrom).

    After `horizon_ns` each fill is marked out: adverse if the mid moved against us by more
    than k * sigma * sqrt(horizon), favourable if it moved for us by as much. Uninformed flow
    is roughly symmetric, so it crosses both thresholds about equally often; informed flow
    almost only crosses the adverse one. The estimate is therefore the adverse share minus
    the favourable share, which nets out the noise floor a one-sided count reports as
    toxicity (about 16% of pure-noise fills at k = 1). Fills count by quantity, since
    informed traders trade larger. Counts forget both per fill and with wall time: without
    the time decay a withdrawn agent gets no fills and could never lower its estimate again.
    """

    def __init__(self, prior_a: float = 1.0, prior_b: float = 9.0, forget: float = 0.98,
                 horizon_ns: int = 2_000_000_000, k: float = 1.5,
                 time_halflife_s: float = 30.0) -> None:
        self.prior_a = prior_a
        self.prior_b = prior_b
        self.forget = forget
        self.horizon_ns = horizon_ns
        self.k = k
        self.time_halflife_s = time_halflife_s
        self._adverse = 0.0
        self._favourable = 0.0
        self._total = 0.0
        self.informed_move = 1.0
        self._pending: deque[tuple[int, int, float, int]] = deque()
        self._last_ns = 0

    def on_fill(self, t_ns: int, side: Side, price: int, mid: float, qty: int = 1) -> None:
        self._pending.append((t_ns, int(side), mid, qty))

    def on_mid(self, t_ns: int, mid: float, sigma: float) -> None:
        if t_ns > self._last_ns:
            factor = 0.5 ** ((t_ns - self._last_ns) / 1e9 / self.time_halflife_s)
            self._adverse *= factor
            self._favourable *= factor
            self._total *= factor
            self._last_ns = t_ns
        threshold = self.k * sigma * math.sqrt(self.horizon_ns / 1e9)
        while self._pending and t_ns - self._pending[0][0] >= self.horizon_ns:
            _, side, mid_then, qty = self._pending.popleft()
            against = -side * (mid - mid_then)
            self._adverse = self.forget * self._adverse + (qty if against > threshold else 0.0)
            self._favourable = (self.forget * self._favourable
                                + (qty if against < -threshold else 0.0))
            self._total = self.forget * self._total + qty
            if against > threshold:
                self.informed_move += 0.1 * (against - self.informed_move)

    @property
    def alpha(self) -> float:
        excess = self.prior_a + self._adverse - self._favourable
        return min(max(excess / (self.prior_a + self.prior_b + self._total), 0.0), 1.0)


class JumpDetector:
    """Flags a move over the last second larger than max(j * sigma, min_ticks)."""

    def __init__(self, j: float = 4.0, window_ns: int = 1_000_000_000, min_ticks: float = 4.0) -> None:
        self.j = j
        self.window_ns = window_ns
        self.min_ticks = min_ticks
        self._mids: deque[tuple[int, float]] = deque()

    def update(self, t_ns: int, mid: float, sigma: float) -> bool:
        mids = self._mids
        while mids and mids[0][0] < t_ns - self.window_ns:
            mids.popleft()
        jumped = bool(mids) and abs(mid - mids[0][1]) > max(self.j * sigma, self.min_ticks)
        if jumped:
            mids.clear()  # one signal per jump
        mids.append((t_ns, mid))
        return jumped
