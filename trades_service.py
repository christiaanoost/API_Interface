import httpx
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Tuple
from zoneinfo import ZoneInfo
from collections import defaultdict

DATA_API = "https://data-api.polymarket.com"
TZ = ZoneInfo("Europe/Amsterdam")


def parse_date_local(d: str) -> datetime:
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
        out.append(
            (
                int(cur.astimezone(timezone.utc).timestamp()),
                int(nxt.astimezone(timezone.utc).timestamp()),
            )
        )
        cur = nxt
    return out


def extract_ts_seconds(trade: Dict[str, Any]) -> int | None:
    ts = trade.get("timestamp") or trade.get("ts") or trade.get("time")
    if ts is None:
        return None
    try:
        t = int(ts)
        if t > 2 * 10**10:
            t //= 1000
        return t
    except Exception:
        return None


def filter_trades_by_windows(
    trades: List[Dict[str, Any]], windows: List[Tuple[int, int]]
) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for t in trades:
        ts = extract_ts_seconds(t)
        if ts is None:
            continue
        for s, e in windows:
            if s <= ts < e:
                out.append(t)
                break
    return out


def detect_wallet_keys(trade: dict[str, Any]) -> Tuple[str | None, str | None]:
    keys = trade.keys()
    if "maker" in keys and "taker" in keys:
        return (None, "maker_taker")
    for k in (
        "proxyWallet", "wallet", "user", "account", "trader", "userAddress",
        "traderAddress", "address", "owner"
    ):
        if k in keys:
            return (k, None)
    return (None, None)


def to_float(x, default=0.0):
    try:
        return float(x)
    except Exception:
        return default


def add_agg(agg, wallet, role, size, price, side):
    notional = size * price
    a = agg[wallet]
    a["trades"] += 1
    a["gross_size"] += size
    a["gross_notional"] += notional

    if role == "maker":
        a["trades_maker"] += 1
        a["gross_notional_maker"] += notional
    elif role == "taker":
        a["trades_taker"] += 1
        a["gross_notional_taker"] += notional

    if side:
        s = str(side).lower()
        if "buy" in s or s == "yes":
            a["buy_count"] += 1
            a["buy_notional"] += notional
        elif "sell" in s or s == "no":
            a["sell_count"] += 1
            a["sell_notional"] += notional


def aggregate_wallets(trades: List[Dict[str, Any]]):
    agg = defaultdict(lambda: {
        "trades": 0,
        "trades_maker": 0,
        "trades_taker": 0,
        "gross_size": 0.0,
        "gross_notional": 0.0,
        "gross_notional_maker": 0.0,
        "gross_notional_taker": 0.0,
        "buy_count": 0,
        "buy_notional": 0.0,
        "sell_count": 0,
        "sell_notional": 0.0,
    })

    single_key = None
    dual_mode = None
    for t in trades:
        single_key, dual_mode = detect_wallet_keys(t)
        if single_key or dual_mode:
            break

    for t in trades:
        size = to_float(t.get("size"))
        price = to_float(t.get("price"))
        side = t.get("side") or t.get("outcome") or t.get("type")

        if ("maker" in t) and ("taker" in t):
            mk = t.get("maker")
            tk = t.get("taker")
            if mk:
                add_agg(agg, mk, "maker", size, price, side)
            if tk:
                add_agg(agg, tk, "taker", size, price, side)
            continue

        if single_key and single_key in t:
            w = t.get(single_key)
            if not w:
                continue

            role = None
            lr = t.get("liquidityRole") or t.get("role")
            if isinstance(lr, str):
                lr = lr.lower()
                if "maker" in lr:
                    role = "maker"
                elif "taker" in lr:
                    role = "taker"

            if role is None:
                if t.get("taker") is True or t.get("isTaker") is True:
                    role = "taker"
                elif t.get("maker") is True or t.get("isMaker") is True:
                    role = "maker"

            add_agg(agg, w, role, size, price, side)
            continue

        for k in ("wallet", "user", "account", "trader", "address", "owner"):
            if k in t and t.get(k):
                add_agg(agg, t[k], None, size, price, side)
                break

    return agg


def _build_trade_params(
    condition_id: str | None,
    event_id: str | None,
    role: str,
    limit: int,
    cursor: str | None,
    offset: int,
) -> Dict[str, Any]:
    params: Dict[str, Any] = {"limit": min(int(limit), 500)}

    # Correct parameter names for Polymarket data-api
    if condition_id:
        params["market"] = condition_id
    elif event_id:
        params["eventId"] = event_id

    # Role filter
    if role == "maker":
        params["makerOnly"] = True
        params["takerOnly"] = False
    elif role == "taker":
        params["takerOnly"] = True
    else:
        # "all" -> no maker/taker-only filters
        pass

    # Pagination
    if cursor is not None:
        params["cursor"] = cursor
    else:
        params["offset"] = offset

    return params


def get_trades_pages(
    condition_id: str | None,
    event_id: str | None,
    limit: int,
    role: str,
    max_pages: int,
) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    cursor = None
    offset = 0
    pages = 0

    if condition_id and event_id:
        raise ValueError("Use either condition_id or event_id, not both.")

    with httpx.Client(timeout=30) as client:
        # Probe (1 call) to catch wrong params early
        probe_params = _build_trade_params(condition_id, event_id, role, min(limit, 50), None, 0)
        probe = client.get(f"{DATA_API}/trades", params=probe_params)
        probe.raise_for_status()
        probe_json = probe.json()
        probe_count = 0
        if isinstance(probe_json, dict):
            probe_count = len(probe_json.get("results") or probe_json.get("data") or [])
        elif isinstance(probe_json, list):
            probe_count = len(probe_json)
        # If probe is 0, pagination will also be 0, but we still continue (sometimes probe limit is too small)
        # You can surface probe_count in Streamlit summary via returned trades length anyway.

        while True:
            params = _build_trade_params(condition_id, event_id, role, limit, cursor, offset)
            r = client.get(f"{DATA_API}/trades", params=params)
            r.raise_for_status()
            data = r.json()

            if isinstance(data, dict):
                batch = data.get("results") or data.get("data") or []
                if not batch:
                    break
                rows.extend(batch)

                cursor = data.get("nextCursor") or data.get("next") or data.get("cursor")
                pages += 1
                if not cursor or pages >= max_pages:
                    break
                continue

            if isinstance(data, list):
                if not data:
                    break
                rows.extend(data)
                pages += 1
                if len(data) < min(limit, 500) or pages >= max_pages:
                    break
                offset += min(limit, 500)
                continue

            break

    return rows


def get_trades_and_agg(
    condition_id: str | None,
    event_id: str | None,
    from_date: str | None,
    to_date: str | None,
    role: str = "all",
    limit: int = 500,
    max_pages: int = 20,
):
    trades = get_trades_pages(
        condition_id=condition_id,
        event_id=event_id,
        limit=limit,
        role=role,
        max_pages=max_pages,
    )

    filtered = trades
    if from_date and to_date and trades:
        windows = day_windows_local_to_utc(from_date, to_date)
        filtered = filter_trades_by_windows(trades, windows)

        # Important: if filter removes everything, fall back to recent trades
        if not filtered:
            filtered = trades

    wallet_agg = aggregate_wallets(filtered) if filtered else {}
    wallet_rows = [{"wallet": w, **a} for w, a in wallet_agg.items()]

    summary = {
        "total_trades": len(trades),
        "filtered_trades": len(filtered),
        "unique_wallets": len(wallet_agg),
        "top_wallet": None,
        "top_wallet_notional": 0.0,
        "top_wallet_share_pct": 0.0,
    }

    if wallet_agg:
        top_wallet, top_stats = max(wallet_agg.items(), key=lambda kv: kv[1]["gross_notional"])
        total_notional = sum(a.get("gross_notional", 0.0) for a in wallet_agg.values())
        share_pct = (top_stats["gross_notional"] / total_notional * 100.0) if total_notional else 0.0
        summary["top_wallet"] = top_wallet
        summary["top_wallet_notional"] = float(top_stats["gross_notional"])
        summary["top_wallet_share_pct"] = float(share_pct)

    return trades, wallet_rows, summary
