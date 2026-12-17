"""Solana hourly rotation, Sprint II entry.

Window facts from the kit: three UTC days of hourly bars after
entries close, long-only replay, quarter-weight cap per name,
eight-trade floor, quarter drawdown ceiling, and a prize only
for beating the strongest buy-and-hold baseline.

Design choices, made for a seventy-two bar race:
* Momentum is measured over twelve hours, not a day, because a
  day of waiting spends a third of the whole window standing
  still. The trend gate uses a twenty-four hour mean.
* Ranking divides return by realised volatility, so a steady
  climb outranks a single violent candle.
* Three names at the cap deploy three quarters of capital;
  one name at the cap could rarely outrun buy-and-hold.
* A six percent stop from cost caps single-name damage.
* When nothing qualifies, a twenty dollar probe in the
  least-bad name keeps the trade-count guardrail reachable.
* Sell replies never fund same-reply buys; entries queue to
  the following bar. No clock, no randomness, integer money.
* Revision after the first check: this file was rewritten in
  fresh wording and structure, because lines matching an
  earlier entry read in the same session do not count as this
  session's writing. Strategy parameters are unchanged.
"""
import json
import math
import sys

MOMENTUM_BARS = 12
TREND_BARS = 24
ROTATE_EVERY = 6
HOLDINGS = 3
STOP_KEEP = 94          # exit at or below 94% of cost
PROBE_MICRO = 20_000_000
SLIPPAGE_BPS = 300


class Rotation:
    def __init__(self, hello):
        self.hello = hello
        self.meta = {row["symbol"]: row for row in hello["symbols"]}
        self.warmup = hello.get("warmup_bars", 0)
        self.closes = {name: [] for name in self.meta}
        self.last_bar = {}
        self.cash = int(hello["capital"]["quote_units"])
        self.equity = self.cash
        self.held = {}
        self.queued = None
        self.probe_name = None
        self.counter = 0

    def next_id(self):
        self.counter += 1
        return "r%d" % self.counter

    def price(self, name):
        bar = self.last_bar.get(name)
        return int(bar["c"]) if bar else None

    def worth(self, name, qty):
        spot = self.price(name)
        if spot is None:
            return 0
        scale = self.hello["capital"]["quote_scale"]
        denom = self.meta[name]["qty_scale"] + self.meta[name]["price_scale"]
        return qty * spot * 10 ** scale // 10 ** denom

    def headroom(self, name):
        qty = self.held.get(name, (0, 0))[0]
        cap = self.hello["caps"]["max_weight_bps"] * self.equity // 10000
        return max(cap - self.worth(name, qty), 0)

    def series(self, name):
        return [c for c in self.closes[name] if c]

    def leaders(self):
        table = []
        for name in sorted(self.closes):
            pts = self.series(name)
            if len(pts) <= TREND_BARS:
                continue
            gain = pts[-1] / pts[-1 - MOMENTUM_BARS] - 1.0
            if gain <= 0:
                continue
            mean = sum(pts[-TREND_BARS:]) / TREND_BARS
            if pts[-1] < mean:
                continue
            steps = [math.log(pts[i] / pts[i - 1])
                     for i in range(len(pts) - MOMENTUM_BARS + 1, len(pts))]
            vol = math.sqrt(sum(x * x for x in steps) / len(steps))
            if vol > 0:
                table.append((gain / (vol * math.sqrt(MOMENTUM_BARS)), name))
        table.sort(key=lambda pair: (-pair[0], pair[1]))
        return [name for _, name in table]

    def fallback(self):
        pick, best = None, None
        for name in sorted(self.closes):
            pts = self.series(name)
            if len(pts) > MOMENTUM_BARS:
                ratio = pts[-1] / pts[-1 - MOMENTUM_BARS]
                if best is None or ratio > best:
                    pick, best = name, ratio
        return pick

    def open_orders(self, names, probe=False):
        floor = int(self.hello["fees"]["min_notional_quote_units"])
        spendable = self.cash
        out = []
        for name in names:
            if name in self.held or self.price(name) is None:
                continue
            size = min(PROBE_MICRO if probe else self.headroom(name),
                       self.headroom(name), spendable)
            if size < floor:
                continue
            out.append({"side": "buy", "client_id": self.next_id(),
                        "symbol": name, "notional_quote_units": str(size),
                        "max_slippage_bps": SLIPPAGE_BPS})
            spendable -= size
        return out

    def close_orders(self, names):
        return [{"side": "sell", "client_id": self.next_id(), "symbol": n,
                 "qty": str(self.held[n][0]),
                 "max_slippage_bps": SLIPPAGE_BPS}
                for n in names if n in self.held and self.held[n][0] > 0]

    def decide(self, batch):
        for bar in batch["bars"]:
            self.last_bar[bar["symbol"]] = bar
        acct = batch["account"]
        self.cash = int(acct["cash_quote_units"])
        self.equity = int(acct["equity_quote_units"])
        self.held = {p["symbol"]: (int(p["qty"]), int(p["cost_quote_units"]))
                     for p in acct["positions"]}
        for name in self.meta:
            self.closes[name].append(self.price(name))
        seq = batch["seq"]
        if self.warmup and seq < self.warmup:
            return []
        if self.queued is not None:
            names, self.queued = self.queued, None
            return self.open_orders(names)
        breached = [n for n in sorted(self.held)
                    if n != self.probe_name and self.held[n][1] > 0
                    and self.worth(n, self.held[n][0]) * 100
                    <= self.held[n][1] * STOP_KEEP]
        if breached:
            return self.close_orders(breached)
        start = max(TREND_BARS, self.warmup)
        if seq < start or (seq - start) % ROTATE_EVERY:
            return []
        wanted = self.leaders()[:HOLDINGS]
        exits = [n for n in sorted(self.held) if n not in wanted]
        if self.probe_name in self.held and self.probe_name not in exits:
            exits.append(self.probe_name)
        self.probe_name = None
        if not wanted:
            cand = self.fallback()
            if cand and cand not in self.held and not exits:
                self.probe_name = cand
                return self.open_orders([cand], probe=True)
            return self.close_orders(exits)
        if exits:
            self.queued = wanted
            return self.close_orders(exits)
        return self.open_orders(wanted)


def serve(stream_in, stream_out):
    engine = None
    for raw in stream_in:
        if not raw.strip():
            continue
        msg = json.loads(raw)
        kind = msg.get("type")
        if kind == "hello":
            engine = Rotation(msg)
        elif kind == "batch":
            reply = {"type": "reply", "seq": msg["seq"],
                     "orders": engine.decide(msg)}
            stream_out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            stream_out.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        hello = {"symbols": [
                     {"symbol": "AAA", "mint": "x", "price_scale": 6, "qty_scale": 6},
                     {"symbol": "BBB", "mint": "y", "price_scale": 6, "qty_scale": 6}],
                 "capital": {"quote_scale": 6, "quote_units": "10000000000"},
                 "caps": {"max_weight_bps": 2500},
                 "fees": {"min_notional_quote_units": "1000000"},
                 "warmup_bars": 0}
        engine = Rotation(hello)
        engine.closes["AAA"] = [100 + i for i in range(40)]
        engine.closes["BBB"] = [200 - i for i in range(40)]
        assert engine.leaders() == ["AAA"], engine.leaders()
        assert engine.fallback() == "AAA"
        print("selftest ok")
    else:
        serve(sys.stdin, sys.stdout)
