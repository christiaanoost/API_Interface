import time
from typing import Any, Dict, List, Optional, Tuple

import httpx


POLYMARKET_API = "https://data-api.polymarket.com"
ETHERSCAN_API = "https://api.etherscan.io/v2/api"

CHAIN_ID = 137  # Polygon PoS

TIMEOUT = 30.0
SLEEP = 0.2
API_DELAY = 0.15

# Keep keys inside the script (no .env)
ETHERSCAN_KEY = "EAGTY4DWJRYZUS2WX3WJZ67E5SZJ89W4KW"

# Optional: Polygonscan key makes the price fallback more reliable.
# If you don't have one, leave it empty and we still try CoinGecko first.
POLYGONSCAN_KEY = ""  # paste if you have it

# Last-resort fallback (only used if every external price source fails)
FALLBACK_USD = 0.75
FALLBACK_EUR = 0.70


def hex_to_int(v: Optional[str]) -> Optional[int]:
    if v is None:
        return None
    s = str(v)
    try:
        return int(s, 16) if s.startswith(("0x", "0X")) else int(s)
    except Exception:
        return None


def wei_to_native(wei: Optional[int]) -> Optional[float]:
    return (wei / 1e18) if wei is not None else None


def safe_float(x) -> Optional[float]:
    try:
        if x is None or x == "":
            return None
        return float(x)
    except Exception:
        return None


def get_json(url: str, params: Dict[str, Any], timeout: float = TIMEOUT) -> Any:
    with httpx.Client(timeout=timeout) as client:
        r = client.get(url, params=params)
        r.raise_for_status()
        return r.json()


# ----------------------------
# Price helpers 
# ----------------------------
def _coingecko_polygon_native_usd_eur() -> Optional[Tuple[float, float, str]]:
    """
    Try CoinGecko. Returns (usd, eur, provider_id) or None.
    We try MATIC first, then POL id as fallback.
    """
    url = "https://api.coingecko.com/api/v3/simple/price"
    for coin_id in ("matic-network", "polygon"):
        try:
            j = get_json(url, {"ids": coin_id, "vs_currencies": "usd,eur"}, timeout=10.0)
            blob = j.get(coin_id) if isinstance(j, dict) else None
            if not isinstance(blob, dict):
                continue
            usd = blob.get("usd")
            eur = blob.get("eur")
            if usd is None or eur is None:
                continue
            return float(usd), float(eur), f"coingecko:{coin_id}"
        except Exception:
            continue
    return None


def _coingecko_usd_to_eur_rate() -> Optional[float]:
    """
    Get USD->EUR FX rate via CoinGecko (using a common, stable endpoint).
    Returns EUR per 1 USD.
    """
    url = "https://api.coingecko.com/api/v3/simple/price"
    try:
        j = get_json(url, {"ids": "usd", "vs_currencies": "eur"}, timeout=10.0)
        # Not always available; if missing just return None.
        blob = j.get("usd") if isinstance(j, dict) else None
        if isinstance(blob, dict) and "eur" in blob:
            return float(blob["eur"])
    except Exception:
        return None
    return None


def _polygonscan_matic_price_usd() -> Optional[float]:
    """
    Polygonscan provides a 'maticprice' endpoint (USD).
    Requires POLYGONSCAN_KEY in most cases.
    """
    if not POLYGONSCAN_KEY:
        return None
    url = "https://api.polygonscan.com/api"
    params = {"module": "stats", "action": "maticprice", "apikey": POLYGONSCAN_KEY}
    try:
        j = get_json(url, params, timeout=15.0)
        # Example: {"status":"1","message":"OK","result":{"maticusd":"0.7", ...}}
        result = j.get("result") if isinstance(j, dict) else None
        if isinstance(result, dict) and result.get("maticusd"):
            return float(result["maticusd"])
    except Exception:
        return None
    return None


def get_polygon_native_price_usd_eur() -> Tuple[float, float, str]:
    """
    Returns (usd, eur, source_label).
    Strategy:
      1) CoinGecko USD+EUR (preferred)
      2) Polygonscan USD + FX to EUR
      3) Hard fallback
    """
    cg = _coingecko_polygon_native_usd_eur()
    if cg:
        return cg

    ps_usd = _polygonscan_matic_price_usd()
    if ps_usd is not None:
        fx = _coingecko_usd_to_eur_rate()
        eur = ps_usd * fx if fx is not None else (ps_usd * 0.92)  # simple fallback fx
        return float(ps_usd), float(eur), "polygonscan:maticprice(+fx)"

    return float(FALLBACK_USD), float(FALLBACK_EUR), "fallback:static"


# ----------------------------
# Polymarket + Etherscan
# ----------------------------
def fetch_merged_activity(user: str, limit: int, max_pages: int) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    offset = 0

    for _ in range(max_pages):
        params = {"user": user, "type": "MERGE", "limit": min(limit, 500), "offset": offset}
        data = get_json(f"{POLYMARKET_API}/activity", params)

        if not data:
            break

        if isinstance(data, list):
            out.extend(data)
            offset += len(data)
            if len(data) < params["limit"]:
                break
        else:
            break

        time.sleep(API_DELAY)

    return out


def get_tx_receipt(txhash: str) -> Optional[Dict[str, Any]]:
    params = {
        "chainid": CHAIN_ID,
        "module": "proxy",
        "action": "eth_getTransactionReceipt",
        "txhash": txhash,
        "apikey": ETHERSCAN_KEY,
    }
    with httpx.Client(timeout=TIMEOUT) as client:
        r = client.get(ETHERSCAN_API, params=params)
        r.raise_for_status()
        return r.json().get("result")


def get_tx_data(txhash: str) -> Optional[Dict[str, Any]]:
    params = {
        "chainid": CHAIN_ID,
        "module": "proxy",
        "action": "eth_getTransactionByHash",
        "txhash": txhash,
        "apikey": ETHERSCAN_KEY,
    }
    with httpx.Client(timeout=TIMEOUT) as client:
        r = client.get(ETHERSCAN_API, params=params)
        r.raise_for_status()
        return r.json().get("result")


def compute_fee(txhash: str) -> Dict[str, Any]:
    receipt = get_tx_receipt(txhash)
    time.sleep(SLEEP)

    if not receipt:
        return {
            "gasUsed": None,
            "effectiveGasPrice": None,
            "gasPrice": None,
            "feeWei": None,
            "feeNative": None,
            "note": "no_receipt",
        }

    gas_used = hex_to_int(receipt.get("gasUsed"))
    eff_price = hex_to_int(receipt.get("effectiveGasPrice"))

    used_price = eff_price
    gas_price_legacy = None
    note = "effectiveGasPrice"

    if used_price is None:
        tx = get_tx_data(txhash)
        time.sleep(SLEEP)
        gas_price_legacy = hex_to_int(tx.get("gasPrice")) if tx else None
        used_price = gas_price_legacy
        note = "fallback_gasPrice" if gas_price_legacy else "no_price_found"

    if gas_used is None or used_price is None:
        return {
            "gasUsed": gas_used,
            "effectiveGasPrice": eff_price,
            "gasPrice": gas_price_legacy,
            "feeWei": None,
            "feeNative": None,
            "note": note,
        }

    fee_wei = gas_used * used_price
    return {
        "gasUsed": gas_used,
        "effectiveGasPrice": eff_price,
        "gasPrice": gas_price_legacy if eff_price is None else eff_price,
        "feeWei": fee_wei,
        "feeNative": wei_to_native(fee_wei),
        "note": note,
    }


def get_wallet_fees(wallet: str, limit: int = 50, max_pages: int = 10) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    if not ETHERSCAN_KEY or ETHERSCAN_KEY == "PASTE_YOUR_ETHERSCAN_KEY_HERE":
        raise RuntimeError("ETHERSCAN_KEY is not set. Paste your key into fees_service.py.")

    wallet = wallet.strip().lower()

    native_usd, native_eur, source = get_polygon_native_price_usd_eur()
    merges = fetch_merged_activity(wallet, limit, max_pages)

    enriched: List[Dict[str, Any]] = []
    tx_cache: Dict[str, Dict[str, Any]] = {}

    total_native = 0.0
    total_usd = 0.0
    total_eur = 0.0
    tx_count = 0

    for i, m in enumerate(merges, start=1):
        tx = m.get("transactionHash") or m.get("txHash") or m.get("transaction_hash")
        row = dict(m)

        if not tx:
            row.update({
                "feeNative": None,
                "feeUSD": None,
                "feeEUR": None,
                "net_after_fee_usd": None,
                "fee_note": "no_txhash",
            })
            enriched.append(row)
            continue

        if tx in tx_cache:
            fee = tx_cache[tx]
        else:
            try:
                fee = compute_fee(tx)
            except Exception as e:
                fee = {"feeNative": None, "note": f"error:{e}"}
            tx_cache[tx] = fee

        fee_native = safe_float(fee.get("feeNative"))
        fee_usd = fee_native * native_usd if fee_native is not None else None
        fee_eur = fee_native * native_eur if fee_native is not None else None

        usdc_size = safe_float(row.get("usdcSize"))
        net_after_usd = (usdc_size - fee_usd) if (usdc_size is not None and fee_usd is not None) else None

        if fee_native is not None:
            total_native += fee_native
            total_usd += fee_usd or 0.0
            total_eur += fee_eur or 0.0
            tx_count += 1

        row.update({
            "nativePriceSource": source,
            "nativePriceUSD": native_usd,
            "nativePriceEUR": native_eur,
            "feeNative": fee_native,
            "feeUSD": fee_usd,
            "feeEUR": fee_eur,
            "net_after_fee_usd": net_after_usd,
            "fee_note": fee.get("note"),
        })
        enriched.append(row)

        if i % 5 == 0:
            time.sleep(0.1)

    summary = {
        "wallet": wallet,
        "native_price_source": source,
        "native_price_usd": native_usd,
        "native_price_eur": native_eur,
        "rows": len(enriched),
        "tx_with_fee": tx_count,
        "total_native": total_native,
        "total_usd": total_usd,
        "total_eur": total_eur,
        "avg_native": (total_native / tx_count) if tx_count else 0.0,
        "avg_usd": (total_usd / tx_count) if tx_count else 0.0,
        "avg_eur": (total_eur / tx_count) if tx_count else 0.0,
    }

    return enriched, summary
