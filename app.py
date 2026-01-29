import streamlit as st
import pandas as pd
import requests
from datetime import datetime, timedelta

from get_crypto_markets import get_crypto_markets
from trades_service import get_trades_and_agg
from fees_service import get_wallet_fees
from wallet_positions import get_wallet_positions

st.set_page_config(page_title="Polymarket Data Interface", layout="wide")


# ----------------------------
# Session state (persist results)
# ----------------------------
def _init_state() -> None:
    defaults = {
        # Crypto
        "crypto_df": None,
        "crypto_today_top": None,
        "crypto_tomorrow_list": None,
        # Trades
        "trades_df": None,
        "wallet_leader_df": None,
        "trades_summary": None,
        # Fees
        "fees_df": None,
        "fees_summary": None,
        # Positions
        "pos_df": None,
    }
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = v


_init_state()


# ----------------------------
# Helpers
# ----------------------------
@st.cache_data(ttl=30, show_spinner=False)
def get_btc_price_usd_eur() -> tuple[float, float]:
    url = "https://api.coingecko.com/api/v3/simple/price"
    params = {"ids": "bitcoin", "vs_currencies": "usd,eur"}
    r = requests.get(url, params=params, timeout=10)
    r.raise_for_status()
    j = r.json()
    return float(j["bitcoin"]["usd"]), float(j["bitcoin"]["eur"])


def slug_date(dt: datetime) -> str:
    return f"{dt.strftime('%B').lower()}-{dt.strftime('%d').lstrip('0')}"


def box(_title: str):
    return st.container(border=True)


def to_ymd(d) -> str | None:
    if d is None:
        return None
    return d.strftime("%Y-%m-%d")


def date_preset_to_range(preset: str):
    today = datetime.utcnow().date()
    if preset == "Custom":
        return None, None
    if preset == "Today":
        return today, today
    if preset == "Yesterday":
        y = today - timedelta(days=1)
        return y, y
    if preset == "Last 7 days":
        return today - timedelta(days=7), today
    if preset == "Last 30 days":
        return today - timedelta(days=30), today
    return None, None


# ----------------------------
# Header
# ----------------------------
st.title("Polymarket Data Interface")
st.caption("Single-page dashboard: 4 features in 4 boxes. Results stay visible while you use other boxes.")

try:
    usd, eur = get_btc_price_usd_eur()
    c1, c2 = st.columns(2)
    c1.metric("BTC (USD)", f"${usd:,.2f}")
    c2.metric("BTC (EUR)", f"€{eur:,.2f}")
except Exception as e:
    st.warning(f"BTC price unavailable: {e}")

st.markdown("---")


# ----------------------------
# Layout: 2x2
# ----------------------------
top_left, top_right = st.columns(2)
bottom_left, bottom_right = st.columns(2)


# ============================
# 1) Crypto markets
# ============================
with top_left:
    with box("Crypto markets"):
        st.subheader("1) Crypto markets (event IDs)")
        st.caption("Fetch markets under a tag (default: crypto-prices). Summaries for today + tomorrow, plus optional raw table.")

        tag_slug = st.text_input("Tag slug", value="crypto-prices", key="crypto_tag_slug")
        max_pages = st.number_input("Max pages", min_value=1, max_value=20, value=3, step=1, key="crypto_max_pages")

        cbtn1, cbtn2 = st.columns(2)
        with cbtn1:
            fetch_crypto = st.button("Fetch crypto markets", key="crypto_fetch_btn")
        with cbtn2:
            clear_crypto = st.button("Clear", key="crypto_clear_btn")

        if clear_crypto:
            st.session_state.crypto_df = None
            st.session_state.crypto_today_top = None
            st.session_state.crypto_tomorrow_list = None

        if fetch_crypto:
            with st.spinner("Fetching crypto markets..."):
                try:
                    df = get_crypto_markets(tag_slug=tag_slug, max_pages=int(max_pages))
                    st.session_state.crypto_df = df

                    if df is None or df.empty:
                        st.session_state.crypto_today_top = []
                        st.session_state.crypto_tomorrow_list = []
                    else:
                        if "event_slug" not in df.columns:
                            df["event_slug"] = ""

                        today = datetime.utcnow()
                        tomorrow = today + timedelta(days=1)

                        slug_today = slug_date(today)
                        slug_tom = slug_date(tomorrow)

                        df_today = df[df["event_slug"].astype(str).str.contains(slug_today, case=False, na=False)]
                        df_tom = df[df["event_slug"].astype(str).str.contains(slug_tom, case=False, na=False)]

                        today_top = []
                        if not df_today.empty and all(c in df_today.columns for c in ["event_id", "event_slug", "market_id"]):
                            grp = (
                                df_today.groupby("event_id")
                                .agg(markets_count=("market_id", "count"), event_slug=("event_slug", "first"))
                                .reset_index()
                                .sort_values("markets_count", ascending=False)
                            )
                            today_top = grp.head(3).to_dict("records")

                        tom_list = []
                        if not df_tom.empty and all(c in df_tom.columns for c in ["event_id", "event_slug", "market_id"]):
                            grp2 = (
                                df_tom.groupby("event_id")
                                .agg(markets_count=("market_id", "count"), event_slug=("event_slug", "first"))
                                .reset_index()
                                .sort_values("markets_count", ascending=False)
                            )
                            tom_list = grp2.head(5).to_dict("records")

                        st.session_state.crypto_today_top = today_top
                        st.session_state.crypto_tomorrow_list = tom_list

                except Exception as e:
                    st.error(f"Failed to fetch crypto markets: {e}")

        if st.session_state.crypto_df is not None:
            df = st.session_state.crypto_df
            if df.empty:
                st.info("No markets found.")
            else:
                st.markdown("**Today – most active events**")
                if not st.session_state.crypto_today_top:
                    st.write("- No events detected for today.")
                else:
                    for r in st.session_state.crypto_today_top:
                        st.write(f"- ** {r['event_id']}** . '`{r['event_slug']}` — {int(r['markets_count'])} markets")

                st.markdown("**Tomorrow – events**")
                if not st.session_state.crypto_tomorrow_list:
                    st.write("- No events detected for tomorrow.")
                else:
                    for r in st.session_state.crypto_tomorrow_list:
                        st.write(f"- **{r['event_id']}** . '`{r['event_slug']}` — {int(r['markets_count'])} markets")

                with st.expander("Show raw table"):
                    st.dataframe(df, use_container_width=True, height=240)

                st.download_button(
                    "Download CSV",
                    data=df.to_csv(index=False).encode("utf-8"),
                    file_name="crypto_markets.csv",
                    mime="text/csv",
                    key="crypto_download_btn",
                )


# ============================
# 2) Trades + leaderboard
# ============================
with top_right:
    with box("Trades"):
        st.subheader("2) Trades + wallet leaderboard")
        st.caption("Fetch trades and aggregate wallets by activity / notional. Uses date picker + presets.")

        col_a, col_b = st.columns(2)
        with col_a:
            condition_id = st.text_input("Condition ID", value="", key="trades_condition_id")
        with col_b:
            event_id = st.text_input("Event ID", value="", key="trades_event_id")

        preset = st.selectbox(
            "Date range preset",
            ["Custom", "Today", "Yesterday", "Last 7 days", "Last 30 days"],
            index=0,
            key="trades_date_preset",
        )

        preset_from, preset_to = date_preset_to_range(preset)

        col_c, col_d = st.columns(2)
        with col_c:
            from_date = st.date_input(
                "From date",
                value=preset_from,
                key="trades_from_date_picker",
                disabled=(preset != "Custom"),
            )
        with col_d:
            to_date = st.date_input(
                "To date",
                value=preset_to,
                key="trades_to_date_picker",
                disabled=(preset != "Custom"),
            )

        col_e, col_f, col_g = st.columns(3)
        with col_e:
            role = st.selectbox("Role", ["all", "maker", "taker"], index=0, key="trades_role")
        with col_f:
            limit = st.number_input("Limit/page", min_value=1, max_value=500, value=500, step=50, key="trades_limit")
        with col_g:
            max_pages_tr = st.number_input("Max pages", min_value=1, max_value=200, value=20, step=5, key="trades_pages")

        cbtn1, cbtn2 = st.columns(2)
        with cbtn1:
            fetch_trades = st.button("Fetch trades", key="trades_fetch_btn")
        with cbtn2:
            clear_trades = st.button("Clear", key="trades_clear_btn")

        if clear_trades:
            st.session_state.trades_df = None
            st.session_state.wallet_leader_df = None
            st.session_state.trades_summary = None

        if fetch_trades:
            cond = condition_id.strip() or None
            evt = event_id.strip() or None

            from_str = to_ymd(from_date) if from_date else None
            to_str = to_ymd(to_date) if to_date else None

            if cond and evt:
                st.error("Use either Condition ID OR Event ID (not both).")
            elif not cond and not evt:
                st.warning("Fill at least Condition ID or Event ID.")
            elif (from_str and not to_str) or (to_str and not from_str):
                st.warning("Fill both From and To dates, or leave both empty.")
            else:
                with st.spinner("Fetching trades..."):
                    try:
                        trades, wallet_rows, summary = get_trades_and_agg(
                            condition_id=cond,
                            event_id=evt,
                            from_date=from_str,
                            to_date=to_str,
                            role=role,
                            limit=int(limit),
                            max_pages=int(max_pages_tr),
                        )

                        st.session_state.trades_df = pd.DataFrame(trades) if trades else pd.DataFrame()
                        st.session_state.wallet_leader_df = pd.DataFrame(wallet_rows) if wallet_rows else pd.DataFrame()
                        st.session_state.trades_summary = summary

                    except Exception as e:
                        st.error(f"Failed to fetch trades: {e}")

        if st.session_state.trades_df is not None:
            df_tr = st.session_state.trades_df
            summ = st.session_state.trades_summary or {}

            if df_tr.empty:
                st.info("No trades found.")
            else:
                st.write(
                    f"Trades fetched: **{summ.get('total_trades', len(df_tr))}** | "
                    f"Trades used: **{summ.get('filtered_trades', len(df_tr))}** | "
                    f"Unique wallets: **{summ.get('unique_wallets', 0)}**"
                )

                wl = st.session_state.wallet_leader_df
                if wl is not None and not wl.empty:
                    if "gross_notional" in wl.columns:
                        wl = wl.sort_values("gross_notional", ascending=False)

                    st.markdown("**Wallet leaderboard (top 20)**")
                    st.dataframe(wl.head(20), use_container_width=True, height=220)

                    st.download_button(
                        "Download leaderboard CSV",
                        data=wl.to_csv(index=False).encode("utf-8"),
                        file_name="wallet_leaderboard.csv",
                        mime="text/csv",
                        key="trades_leader_download_btn",
                    )

                with st.expander("Show raw trades table"):
                    st.dataframe(df_tr, use_container_width=True, height=260)
                    st.download_button(
                        "Download trades CSV",
                        data=df_tr.to_csv(index=False).encode("utf-8"),
                        file_name="trades.csv",
                        mime="text/csv",
                        key="trades_download_btn",
                    )


# ============================
# 3) Fees (with MATIC/POL price display)
# ============================
with bottom_left:
    with box("Fees"):
        st.subheader("3) Fees (gas costs for merges)")
        st.caption("Fetch merge activity and compute Polygon gas fees. Also shows the native token price used for conversion.")

        wallet_fees = st.text_input("Wallet address (0x...)", value="", key="fees_wallet")

        col_x, col_y = st.columns(2)
        with col_x:
            limit_fees = st.number_input("Limit/page", min_value=1, max_value=500, value=50, step=10, key="fees_limit")
        with col_y:
            max_pages_fees = st.number_input("Max pages", min_value=1, max_value=200, value=10, step=5, key="fees_pages")

        cbtn1, cbtn2 = st.columns(2)
        with cbtn1:
            fetch_fees = st.button("Fetch fees", key="fees_fetch_btn")
        with cbtn2:
            clear_fees = st.button("Clear", key="fees_clear_btn")

        if clear_fees:
            st.session_state.fees_df = None
            st.session_state.fees_summary = None

        if fetch_fees:
            if not wallet_fees.strip():
                st.warning("Please enter a wallet.")
            else:
                with st.spinner("Fetching fees..."):
                    try:
                        rows, summary = get_wallet_fees(
                            wallet=wallet_fees.strip(),
                            limit=int(limit_fees),
                            max_pages=int(max_pages_fees),
                        )
                        st.session_state.fees_df = pd.DataFrame(rows) if rows else pd.DataFrame()
                        st.session_state.fees_summary = summary
                    except Exception as e:
                        st.error(f"Failed to fetch fees: {e}")

        if st.session_state.fees_df is not None:
            df_f = st.session_state.fees_df
            summ = st.session_state.fees_summary or {}

            if df_f.empty:
                st.info("No fee rows found.")
            else:
                token_id = summ.get("native_token_id", "unknown")
                px_usd = float(summ.get("native_price_usd", 0.0) or 0.0)
                px_eur = float(summ.get("native_price_eur", 0.0) or 0.0)

                m1, m2, m3 = st.columns(3)
                m1.metric("Gas token (CoinGecko id)", token_id)
                m2.metric("Gas token price (USD)", f"${px_usd:,.4f}")
                m3.metric("Gas token price (EUR)", f"€{px_eur:,.4f}")

                st.write(
                    f"Tx with fee: **{summ.get('tx_with_fee', 0)}** | "
                    f"Total: **{summ.get('total_native', 0.0):.6f} native** | "
                    f"≈ **${summ.get('total_usd', 0.0):.4f}** / **€{summ.get('total_eur', 0.0):.4f}**"
                )

                if summ.get("tx_with_fee", 0):
                    st.write(
                        f"Average: **{summ.get('avg_native', 0.0):.6f} native** | "
                        f"≈ **${summ.get('avg_usd', 0.0):.4f}** / **€{summ.get('avg_eur', 0.0):.4f}** per tx"
                    )

                st.dataframe(df_f, use_container_width=True, height=260)
                st.download_button(
                    "Download fees CSV",
                    data=df_f.to_csv(index=False).encode("utf-8"),
                    file_name="fees.csv",
                    mime="text/csv",
                    key="fees_download_btn",
                )


# ============================
# 4) Wallet positions
# ============================
with bottom_right:
    with box("Wallet positions"):
        st.subheader("4) Wallet positions (delta / mark-to-market)")
        st.caption("Fetch wallet positions and current prices. Uses date picker + presets. Results persist.")

        wallet_pos = st.text_input("Wallet address (0x...)", value="", key="pos_wallet")

        pos_preset = st.selectbox(
            "Date range preset",
            ["Custom", "Today", "Yesterday", "Last 7 days", "Last 30 days"],
            index=0,
            key="pos_date_preset",
        )

        pos_from_p, pos_to_p = date_preset_to_range(pos_preset)

        col_p1, col_p2 = st.columns(2)
        with col_p1:
            from_pos = st.date_input(
                "From date",
                value=pos_from_p,
                key="pos_from_date_picker",
                disabled=(pos_preset != "Custom"),
            )
        with col_p2:
            to_pos = st.date_input(
                "To date",
                value=pos_to_p,
                key="pos_to_date_picker",
                disabled=(pos_preset != "Custom"),
            )

        role_pos = st.selectbox("Role", ["all", "maker", "taker"], index=0, key="pos_role")

        cbtn1, cbtn2 = st.columns(2)
        with cbtn1:
            fetch_pos = st.button("Fetch positions", key="pos_fetch_btn")
        with cbtn2:
            clear_pos = st.button("Clear", key="pos_clear_btn")

        if clear_pos:
            st.session_state.pos_df = None

        if fetch_pos:
            if not wallet_pos.strip():
                st.warning("Please enter a wallet.")
            else:
                from_pos_str = to_ymd(from_pos) if from_pos else None
                to_pos_str = to_ymd(to_pos) if to_pos else None

                if (from_pos_str and not to_pos_str) or (to_pos_str and not from_pos_str):
                    st.warning("Fill both From and To dates, or leave both empty.")
                else:
                    with st.spinner("Fetching positions..."):
                        try:
                            positions = get_wallet_positions(
                                wallet=wallet_pos.strip(),
                                event_id=None,
                                cond_id=None,
                                from_date=from_pos_str,
                                to_date=to_pos_str,
                                role=role_pos,
                            )
                            st.session_state.pos_df = pd.DataFrame(positions) if positions else pd.DataFrame()
                        except Exception as e:
                            st.error(f"Failed to fetch positions: {e}")

        if st.session_state.pos_df is not None:
            dfp = st.session_state.pos_df
            if dfp.empty:
                st.info("No positions found.")
            else:
                if "mark_value" in dfp.columns:
                    try:
                        total_mv = float(dfp["mark_value"].sum())
                        st.write(f"Total mark-to-market: **{total_mv:.4f}**")
                    except Exception:
                        pass

                st.dataframe(dfp, use_container_width=True, height=260)
                st.download_button(
                    "Download positions CSV",
                    data=dfp.to_csv(index=False).encode("utf-8"),
                    file_name="wallet_positions.csv",
                    mime="text/csv",
                    key="pos_download_btn",
                )
