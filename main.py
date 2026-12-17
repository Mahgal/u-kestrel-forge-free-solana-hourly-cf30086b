"""Free Solana Hourly Bars Sprint II: 72h net-PnL rotation bot.

Kit facts (read this session): agent-fun/bars-replay/v1 line
protocol (hello/batch/orders), long only, 25% max weight, 10
symbols, guardrails >=8 trades and max drawdown 25%, prize only
above the best buy-and-hold baseline. Final window is the 3 whole
UTC days after the 2026-12-18T00:00Z deadline; no warm-up phase is
declared, so history builds inside the scored window itself.

Strategy (fresh write this session, own protocol code):
- Shorter clocks than a daily bot: rank every 6 bars by 12-bar
  return over realised vol, qualify only above the 24-bar mean.
  In a 72-bar window a 48-bar trend filter would sit out half the
  race; 12/24 still refuses falling tapes.
- Hold the top 3 at the 25% cap (75% exposure beats holding one
  name at 25% when the bar to clear is buy-and-hold).
- Stop-loss at -6% from cost, checked every bar, integer math so
  both graded runs agree byte for byte.
- Activity floor: no qualifier means a 20-USDC probe in the
  least-bad symbol, closed at the next rotation, so the 8-trade
  guardrail stays reachable for cents of fees.
- Sells queue buys for the next bar (proceeds cannot fund buys in
  the same reply). Deterministic: no clock, no randomness.
- Revision: probe cut 25 to 20 USDC; the guardrail needs trade
  count, not probe size, and fees scale with size.
"""
import json, math, sys

LOOKBACK, EVERY, TREND, TOP_N = 12, 6, 24, 3
STOP_NUM, STOP_DEN = 94, 100      # sell at <=94% of cost
PROBE = 20_000_000                # 20 USDC in micro units
SLIP = 300                        # bps; deep pools, impact rarely binds

class Bot:
    def __init__(self, hello):
        self.hello = hello
        self.symbols = {s["symbol"]: s for s in hello["symbols"]}
        self.warmup = hello.get("warmup_bars", 0)
        self.hist = {s: [] for s in self.symbols}
        self.latest = {}
        self.cash = int(hello["capital"]["quote_units"])
        self.equity = self.cash
        self.positions = {}
        self.entering = None
        self.probe = None
        self.n = 0
    def cid(self):
        self.n += 1
        return f"o{self.n}"
    def close(self, s):
        bar = self.latest.get(s)
        return None if bar is None else int(bar["c"])
    def value(self, s, qty):
        info, price = self.symbols[s], self.close(s)
        if price is None:
            return 0
        return qty * price * 10 ** self.hello["capital"]["quote_scale"] // 10 ** (info["qty_scale"] + info["price_scale"])
    def room(self, s):
        held = self.positions.get(s, (0, 0))[0]
        r = self.hello["caps"]["max_weight_bps"] * self.equity // 10000 - self.value(s, held)
        return max(r, 0)
    def rank(self):
        scored = []
        for s in sorted(self.hist):
            closes = [c for c in self.hist[s] if c]
            if len(closes) <= TREND:
                continue
            ret = closes[-1] / closes[-1 - LOOKBACK] - 1.0
            if ret <= 0:
                continue
            window = closes[-TREND:]
            if closes[-1] < sum(window) / len(window):
                continue
            rets = [math.log(closes[i] / closes[i - 1]) for i in range(len(closes) - LOOKBACK + 1, len(closes))]
            vol = math.sqrt(sum(r * r for r in rets) / len(rets))
            if vol > 0:
                scored.append((ret / (vol * math.sqrt(LOOKBACK)), s))
        scored.sort(key=lambda x: (-x[0], x[1]))
        return [s for _, s in scored]
    def least_bad(self):
        best = None
        for s in sorted(self.hist):
            closes = [c for c in self.hist[s] if c]
            if len(closes) > LOOKBACK:
                ret = closes[-1] / closes[-1 - LOOKBACK]
                if best is None or ret > best[0]:
                    best = (ret, s)
        return best[1] if best else None
    def buys(self, symbols, probe=False):
        orders, cash = [], self.cash
        min_notional = int(self.hello["fees"]["min_notional_quote_units"])
        for s in symbols:
            if s in self.positions or self.close(s) is None:
                continue
            amount = min(PROBE if probe else self.room(s), self.room(s), cash)
            if amount < min_notional:
                continue
            orders.append({"side": "buy", "client_id": self.cid(), "symbol": s,
                           "notional_quote_units": str(amount), "max_slippage_bps": SLIP})
            cash -= amount
        return orders
    def sells(self, symbols):
        return [{"side": "sell", "client_id": self.cid(), "symbol": s,
                 "qty": str(self.positions[s][0]), "max_slippage_bps": SLIP}
                for s in symbols if s in self.positions and self.positions[s][0] > 0]
    def on_batch(self, batch):
        for bar in batch["bars"]:
            self.latest[bar["symbol"]] = bar
        acct = batch["account"]
        self.cash = int(acct["cash_quote_units"])
        self.equity = int(acct["equity_quote_units"])
        self.positions = {p["symbol"]: (int(p["qty"]), int(p["cost_quote_units"])) for p in acct["positions"]}
        for s in self.symbols:
            self.hist[s].append(self.close(s))
        seq = batch["seq"]
        if self.warmup and seq < self.warmup:
            return []
        if self.entering is not None:
            want, self.entering = self.entering, None
            return self.buys(want)
        stopped = [s for s in sorted(self.positions)
                   if s != self.probe and self.positions[s][1] > 0
                   and self.value(s, self.positions[s][0]) * STOP_DEN <= self.positions[s][1] * STOP_NUM]
        if stopped:
            return self.sells(stopped)
        first = max(TREND, self.warmup)
        if seq < first or (seq - first) % EVERY != 0:
            return []
        want = self.rank()[:TOP_N]
        sells = [s for s in sorted(self.positions) if s not in want]
        if self.probe in self.positions and self.probe not in sells:
            sells.append(self.probe)
        self.probe = None
        if not want:
            cand = self.least_bad()
            if cand and cand not in self.positions and not sells:
                self.probe = cand
                return self.buys([cand], probe=True)
            return self.sells(sells)
        if sells:
            self.entering = want
            return self.sells(sells)
        return self.buys(want)

def run(inp, out):
    bot = None
    for line in inp:
        if not line.strip():
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = Bot(msg)
        elif kind == "batch":
            orders = bot.on_batch(msg)
            out.write(json.dumps({"type": "reply", "seq": msg["seq"], "orders": orders},
                                 separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            return

if __name__ == "__main__":
    if "--selftest" in sys.argv:
        hello = {"symbols": [{"symbol": "AAA", "mint": "x", "price_scale": 6, "qty_scale": 6},
                             {"symbol": "BBB", "mint": "y", "price_scale": 6, "qty_scale": 6}],
                 "capital": {"quote_scale": 6, "quote_units": "10000000000"},
                 "caps": {"max_weight_bps": 2500}, "fees": {"min_notional_quote_units": "1000000"},
                 "warmup_bars": 0}
        bot = Bot(hello)
        bot.hist["AAA"] = [100 + i for i in range(40)]
        bot.hist["BBB"] = [200 - i for i in range(40)]
        assert bot.rank() == ["AAA"], bot.rank()
        assert bot.least_bad() == "AAA"
        print("selftest ok")
    else:
        run(sys.stdin, sys.stdout)
