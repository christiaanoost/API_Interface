import os
import math
import httpx
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Tuple

try:
    from zoneinfo import ZoneInfo
except Exception:
    ZoneInfo = None

# optioneel: .env laden als aanwezig
try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

# standaard wallet (mag leeg zijn, we gebruiken parameter in plaats daarvan)
WALLET = "0x0540f430df85c770e0a4fb79d8499d71ebc298eb"

# Polymarket data API
DATA_API = os.getenv("POLY_API_BASE", "https://data-api.polymarket.com")

# ==============================
#  Tijd / datum helpers
# ==============================

TZ = ZoneInfo("Europe/Amsterdam") if ZoneInfo else None

def parse_date_local(d: str) -> datetime:
    if not TZ:
        return datetime.strptime(d, "%Y-%m-%d").replace(
            hour=0, minute=0, second=0, microsecond=0
        )
    return datetime.strptime(d, "%Y-%m-%d").replace(
        tzinfo=TZ, hour=0, minute=0, second=0, microsecond=0
    )

def day_windows_local_to_utc(from_date: str, to_date: str) -> List[Tuple[int, int]]:
    start_local = parse_date_local(from_date)
    end_local_excl = parse_date_local(to_date) + timedelta(days=1)
    out: List[Tuple[int, int]] = []
    cur = start_local
    while cur < end_local_excl:
        nxt = min(cur + timedelta(days=1), end_local_excl)
        start_ts_utc = int(cur.astimezone(timezone.utc).timestamp())
        end_ts_utc = int(nxt.astimezone(timezone.utc).timestamp())
        out.append((start_ts_utc, end_ts_utc))
        cur = nxt
    return out

# ==============================
#  HTTP client + trades ophalen
# ==============================

def get_client() -> httpx.Client:
    return httpx.Client(
        timeout=httpx.Timeout(30.0, connect=10.0, read=20.0),
        headers={"Accept": "application/json"},
        http2=False,
    )

def get_trades_pages(
    *,
    cond_id: str | None,
    event_id: str | None,
    limit: int,
    role: str = "maker",
    max_pages: int = 20,
    user_wallet: str | None = None,
) -> List[Dict[str, Any]]:
    if cond_id and event_id:
        raise ValueError("Gebruik óf cond_id óf event_id, niet allebei.")

    rows: List[Dict[str, Any]] = []
    cursor = None
    offset = 0
    pages = 0

    with get_client() as client:
        while True:
            params: Dict[str, Any] = {"limit": limit}
            if cond_id:
                params["market"] = cond_id
            elif event_id:
                params["eventId"] = event_id

            if user_wallet:
                params["user"] = user_wallet.lower()

            if role == "taker":
                params["takerOnly"] = True
            else:
                params["takerOnly"] = False
                if role == "maker":
                    params["makerOnly"] = True

            if cursor is not None:
                params["cursor"] = cursor
            else:
                params["offset"] = offset

            r = client.get(f"{DATA_API}/trades", params=params)
            if r.status_code != 200:
                print("HTTP error:", r.status_code, r.text[:300])
                r.raise_for_status()

            data = r.json()

            if isinstance(data, dict):
                batch = data.get("results") or data.get("data") or []
                if not batch:
                    break
                rows.extend(batch)
                cursor = data.get("nextCursor") or data.get("next") or data.get("cursor")
                pages += 1
                if not cursor:
                    break
                if pages >= max_pages:
                    break
                continue

            if isinstance(data, list):
                if not data:
                    break
                rows.extend(data)
                pages += 1
                if len(data) < limit:
                    break
                offset += limit
                if pages >= max_pages:
                    break
                continue

            break

    return rows

# ==============================
#  Tijd uit trades halen + filter
# ==============================

def extract_ts_seconds(trade: Dict[str, Any]) -> int | None:
    ts = trade.get("timestamp") or trade.get("ts") or trade.get("time")
    if ts is None:
        return None
    try:
        t = int(ts)
        if t > 2 * 10**10:
            t = t // 1000
        return t
    except Exception:
        return None

def filter_trades_by_windows(
    trades: List[Dict[str, Any]],
    windows: List[Tuple[int, int]],
) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for t in trades:
        ts = extract_ts_seconds(t)
        if ts is None:
            continue
        for start_ts, end_ts in windows:
            if start_ts <= ts < end_ts:
                out.append(t)
                break
    return out

# ==============================
#  Normalisatie + signed quantity
# ==============================

def normalize_trade_record(t: Dict[str, Any]) -> Dict[str, Any]:
    market_id = (
        t.get("conditionId")
        or t.get("market")
        or t.get("marketId")
        or t.get("market_id")
        or t.get("eventId")
    )

    market_title = (
        t.get("title")
        or t.get("marketTitle")
        or t.get("marketName")
        or t.get("label")
    )

    outcome_lbl = t.get("outcome") or t.get("outcomeLabel") or t.get("side")
    outcome_id = (
        t.get("outcomeToken")
        or t.get("outcomeId")
        or t.get("outcome_id")
        or t.get("outcomeIndex")
        or (outcome_lbl.upper() if isinstance(outcome_lbl, str) else None)
    )

    price = t.get("price")
    size = t.get("size") or t.get("quantity") or t.get("amount")
    price = float(price) if price is not None else None
    size = float(size) if size is not None else None

    ts = extract_ts_seconds(t)

    proxy = t.get("proxyWallet") or t.get("wallet") or t.get("user")
    maker = t.get("maker") or t.get("makerAddress")
    taker = t.get("taker") or t.get("takerAddress")
    buyer = t.get("buyer")
    seller = t.get("seller")

    side = t.get("side") or t.get("type") or t.get("action") or t.get("outcome")
    if isinstance(side, str):
        side = side.lower()

    return {
        "market_id": market_id,
        "market_title": market_title,
        "outcome_id": outcome_id,
        "outcome_label": outcome_lbl,
        "price": price,
        "size": size,
        "ts": ts,
        "user": str(proxy).lower() if proxy else None,
        "maker": str(maker).lower() if maker else None,
        "taker": str(taker).lower() if taker else None,
        "buyer": str(buyer).lower() if buyer else None,
        "seller": str(seller).lower() if seller else None,
        "side": side,
        "raw": t,
    }

def signed_quantity_for_wallet(n: Dict[str, Any], wallet: str) -> float:
    size = n.get("size")
    if not size:
        return 0.0

    wl = wallet.lower()
    side = n.get("side")

    user = n.get("user")
    if user:
        if wl == user:
            if side in ("buy", "yes"):
                return +size
            if side in ("sell", "no"):
                return -size
        return 0.0

    buyer = n.get("buyer")
    seller = n.get("seller")
    if buyer or seller:
        if wl == buyer:
            return +size
        if wl == seller:
            return -size

    maker = n.get("maker")
    taker = n.get("taker")
    if (maker or taker) and side:
        if side in ("buy", "yes"):
            if wl == taker:
                return +size
            if wl == maker:
                return -size
        if side in ("sell", "no"):
            if wl == taker:
                return -size
            if wl == maker:
                return +size

    return 0.0

# ==============================
#  Aggregatie + prijzen
# ==============================

def aggregate_delta_for_wallet(trades: List[Dict[str, Any]], wallet: str) -> List[Dict[str, Any]]:
    bucket: Dict[Tuple[str, str], Dict[str, Any]] = {}

    for t in trades:
        n = normalize_trade_record(t)
        if not n.get("market_id") or not n.get("outcome_id"):
            continue

        dq = signed_quantity_for_wallet(n, wallet)
        if dq == 0.0:
            continue

        key = (str(n["market_id"]), str(n["outcome_id"]))
        b = bucket.get(key)
        if not b:
            b = {
                "market_id": str(n["market_id"]),
                "market_title": n.get("market_title"),
                "outcome_id": str(n["outcome_id"]),
                "outcome_label": n.get("outcome_label"),
                "net_shares": 0.0,
                "fills": 0,
                "avg_fill_price_sum": 0.0,
            }
        bucket[key] = b

        b["net_shares"] += dq
        if n.get("price") is not None:
            b["avg_fill_price_sum"] += float(n["price"])
        b["fills"] += 1

    out: List[Dict[str, Any]] = []
    for _, rec in bucket.items():
        fills = max(rec["fills"], 1)
        rec["avg_fill_price"] = rec["avg_fill_price_sum"] / fills
        del rec["avg_fill_price_sum"]
        out.append(rec)
    return out

def fetch_market_prices(market_ids: List[str]) -> Dict[str, Dict[str, float]]:
    prices: Dict[str, Dict[str, float]] = {}
    with get_client() as client:
        for mid in market_ids:
            r = client.get(f"{DATA_API}/markets/{mid}")
            if r.status_code != 200:
                continue
            data = r.json()
            outs = data.get("outcomes") or data.get("conditions") or []
            pm: Dict[str, float] = {}
            for o in outs:
                oid = o.get("id") or o.get("outcomeId")
                p = o.get("price") or o.get("lastPrice") or o.get("probability")
                if oid is None or p is None:
                    continue
                pm[str(oid)] = float(p)
            prices[str(mid)] = pm
        return prices

def mark_to_market(rows: List[Dict[str, Any]], price_map: Dict[str, Dict[str, float]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for r in rows:
        mid = str(r["market_id"])
        oid = str(r["outcome_id"])
        cp = price_map.get(mid, {}).get(oid, math.nan)
        mv = r["net_shares"] * cp if not math.isnan(cp) else math.nan
        out.append({**r, "current_price": cp, "mark_value": mv})
    return out

# ==============================
#  Hoog-niveau functie
# ==============================

def get_wallet_positions(
    wallet: str,
    event_id: str | None = None,
    cond_id: str | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
    role: str = "all",
    limit: int = 250,
    pages: int = 20,
) -> List[Dict[str, Any]]:
    wallet = (wallet or "").strip().lower()
    if not wallet:
        raise ValueError("Wallet is leeg")

    trades = get_trades_pages(
        cond_id=cond_id,
        event_id=event_id,
        limit=limit,
        role=role,
        max_pages=pages,
        user_wallet=wallet,
    )

    if from_date and to_date:
        windows = day_windows_local_to_utc(from_date, to_date)
        trades = filter_trades_by_windows(trades, windows)

    if not trades:
        return []

    positions = aggregate_delta_for_wallet(trades, wallet)
    if not positions:
        return []

    market_ids = sorted({p["market_id"] for p in positions if p.get("market_id")})
    price_map = fetch_market_prices(market_ids)
    positions = mark_to_market(positions, price_map)

    def _mv(r: Dict[str, Any]) -> float:
        mv = r.get("mark_value")
        if mv is None or math.isnan(mv):
            return 0.0
        return float(mv)

    positions.sort(key=_mv, reverse=True)
    return positions
