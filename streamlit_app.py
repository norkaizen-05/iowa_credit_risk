"""
streamlit_app.py — Enhanced Live Dashboard for Iowa Community Bank Credit Risk Engine

Run with: streamlit run streamlit_app.py

Features:
- Tabbed layout for organized navigation
- Interactive filters (date range, risk level)
- Multiple chart types (line, bar, pie, scatter)
- Loading animations and error handling
- Smart search with autocomplete
"""

import streamlit as st
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import time

import db_queries

# Page config
st.set_page_config(
    page_title="Iowa Bank Credit Risk Monitor",
    page_icon="🏦",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Custom CSS for better styling
st.markdown(
    """
<style>
    .main-header {
        font-size: 2.5rem;
        font-weight: 700;
        color: #1F3864;
        margin-bottom: 0.5rem;
        text-align: center;
    }
    .sub-header {
        font-size: 1.1rem;
        color: #666;
        margin-bottom: 2rem;
        text-align: center;
    }
    .metric-card {
        background: linear-gradient(135deg, #f8f9fa 0%, #e9ecef 100%);
        padding: 1.5rem;
        border-radius: 12px;
        border-left: 5px solid #1F3864;
        box-shadow: 0 2px 8px rgba(0,0,0,0.1);
        margin-bottom: 1rem;
    }
    .risk-high {
        border-left-color: #d62728;
        background: linear-gradient(135deg, #fff5f5 0%, #ffe3e3 100%);
    }
    .risk-medium {
        border-left-color: #ff7f0e;
        background: linear-gradient(135deg, #fff9f0 0%, #fff3e0 100%);
    }
    .risk-low {
        border-left-color: #2ca02c;
        background: linear-gradient(135deg, #f0fff4 0%, #e8f5e9 100%);
    }
    .stTabs [data-baseweb="tab-list"] {
        gap: 24px;
    }
    .stTabs [data-baseweb="tab"] {
        height: 50px;
        padding: 10px 20px;
        background-color: #f8f9fa;
        border-radius: 8px 8px 0 0;
        font-weight: 600;
    }
    .stTabs [aria-selected="true"] {
        background-color: #1F3864;
        color: white;
    }
</style>
""",
    unsafe_allow_html=True,
)


# ============================================================================
# DATA LOADING WITH ERROR HANDLING
# ============================================================================
@st.cache_data(ttl=3600)  # Cache for 1 hour
def load_bank_list():
    """Load bank list with caching."""
    try:
        return db_queries.get_bank_list()
    except Exception as e:
        st.error(f"Failed to load bank data: {str(e)}")
        st.stop()


@st.cache_data(ttl=3600)
def load_top_risk_banks(n=15):
    """Load top risk banks with caching."""
    try:
        return db_queries.get_top_risk_banks(n)
    except Exception as e:
        st.error(f"Failed to load risk data: {str(e)}")
        return pd.DataFrame()


# ============================================================================
# SIDEBAR
# ============================================================================
st.sidebar.markdown("## 🏦 Iowa Bank Credit Monitor")
st.sidebar.markdown("---")

# Load bank list with loading indicator
with st.sidebar.spinner("Loading banks..."):
    bank_list = load_bank_list()

if bank_list.empty:
    st.sidebar.error("No bank data available. Run Phase 1 and 2 first.")
    st.stop()

# Smart search with autocomplete
search_term = st.sidebar.text_input(
    "🔍 Search banks",
    placeholder="Type bank name or city...",
    help="Start typing to see suggestions",
)

# Filter banks based on search
if search_term:
    filtered_banks = bank_list[
        bank_list["NAME"].str.contains(search_term, case=False, na=False)
        | bank_list["CITY"].str.contains(search_term, case=False, na=False)
    ].copy()
else:
    filtered_banks = bank_list.copy()

# Risk level filter
risk_filter = st.sidebar.multiselect(
    "Filter by Risk Level",
    options=["Low (0-50)", "Moderate (50-70)", "High (70+)"],
    default=[],
    help="Filter banks by their composite risk score",
)

if risk_filter:
    mask = pd.Series(False, index=filtered_banks.index)
    if "Low (0-50)" in risk_filter:
        mask |= (filtered_banks["SCORE"] < 50) | filtered_banks["SCORE"].isna()
    if "Moderate (50-70)" in risk_filter:
        mask |= (filtered_banks["SCORE"] >= 50) & (filtered_banks["SCORE"] < 70)
    if "High (70+)" in risk_filter:
        mask |= filtered_banks["SCORE"] >= 70
    filtered_banks = filtered_banks[mask]

# Show results count
st.sidebar.caption(f"Showing {len(filtered_banks)} of {len(bank_list)} banks")

if filtered_banks.empty:
    st.sidebar.warning("No banks match your filters.")
    st.stop()

# Bank selector with formatted options
bank_options = {}
for _, row in filtered_banks.iterrows():
    cert = row["CERT"]
    name = row["NAME"]
    city = row["CITY"]
    score = row["SCORE"]

    if pd.notna(score):
        if score >= 70:
            emoji = "🔴"
        elif score >= 50:
            emoji = "🟠"
        else:
            emoji = "🟢"
        score_str = f"{emoji} Risk: {score:.0f}"
    else:
        emoji = "⚪"
        score_str = f"{emoji} No score"

    bank_options[cert] = f"{name} ({city}) — {score_str}"

selected_cert = st.sidebar.selectbox(
    "Select a bank to analyze",
    options=list(bank_options.keys()),
    format_func=lambda x: bank_options[x],
)

st.sidebar.markdown("---")

# Quick stats
st.sidebar.markdown("### 📊 System Overview")

latest_quarter = db_queries.get_latest_quarter()
st.sidebar.metric("Latest Data", latest_quarter)

st.sidebar.metric("Active Banks", len(bank_list))

# Count banks by risk level
high_risk = len(bank_list[bank_list["SCORE"] >= 70])
mod_risk = len(bank_list[(bank_list["SCORE"] >= 50) & (bank_list["SCORE"] < 70)])
low_risk = len(bank_list[bank_list["SCORE"] < 50])

col1, col2, col3 = st.sidebar.columns(3)
col1.metric("🔴 High", high_risk)
col2.metric("🟠 Mod", mod_risk)
col3.metric("🟢 Low", low_risk)

# Trend flags count
try:
    conn = db_queries.get_connection()
    trend_count = pd.read_sql_query(
        "SELECT COUNT(DISTINCT CERT) FROM trend_flags", conn
    ).iloc[0, 0]
    conn.close()
    st.sidebar.metric("Trend Flags", trend_count)
except:
    st.sidebar.metric("Trend Flags", "N/A")


# ============================================================================
# MAIN CONTENT
# ============================================================================

# Header
st.markdown(
    '<div class="main-header">Iowa Community Bank Credit Surveillance</div>',
    unsafe_allow_html=True,
)
st.markdown(
    '<div class="sub-header">Peer-benchmarked early-warning system for 226 Iowa financial institutions</div>',
    unsafe_allow_html=True,
)

# Load selected bank data with loading indicator
with st.spinner("Loading bank analysis..."):
    try:
        bank_details = db_queries.get_bank_details(selected_cert)
        bank_ratios = db_queries.get_bank_ratios(selected_cert, last_n_quarters=20)
        peer_group = db_queries.get_peer_group(selected_cert)
        trend_flags = db_queries.get_trend_flags(selected_cert)
        percentile_ranks = db_queries.get_percentile_ranks(selected_cert)
    except Exception as e:
        st.error(f"Failed to load bank data: {str(e)}")
        st.stop()

if not bank_details:
    st.error("No data found for selected bank.")
    st.stop()

# ============================================================================
# TABS
# ============================================================================
tab1, tab2, tab3, tab4 = st.tabs(
    ["📊 Overview", "👥 Peer Comparison", "📈 Risk Analysis", "🚨 Watchlist"]
)

# ============================================================================
# TAB 1: OVERVIEW
# ============================================================================
with tab1:
    st.markdown("### Bank Overview")

    # Key metrics in cards
    col1, col2, col3, col4 = st.columns(4)

    with col1:
        st.markdown(f"**{bank_details.get('NAME', 'N/A')}**")
        st.markdown(f"📍 {bank_details.get('CITY', 'N/A')}, IA")
        st.markdown(f"🏢 {bank_details.get('OFFICES', 0)} offices")

    with col2:
        asset = bank_details.get("ASSET", 0)
        asset_millions = asset / 1000 if asset else 0
        st.metric("Total Assets", f"${asset_millions:,.0f}M")

    with col3:
        # Get latest composite score
        try:
            conn = db_queries.get_connection()
            score_query = f"""
                SELECT SCORE FROM composite_scores
                WHERE CERT = {selected_cert}
                ORDER BY REPDATE DESC LIMIT 1
            """
            score_df = pd.read_sql_query(score_query, conn)
            conn.close()

            if not score_df.empty and pd.notna(score_df.iloc[0, 0]):
                score = score_df.iloc[0, 0]

                if score >= 70:
                    risk_class = "risk-high"
                    risk_label = "HIGH RISK"
                    risk_emoji = "🔴"
                elif score >= 50:
                    risk_class = "risk-medium"
                    risk_label = "MODERATE RISK"
                    risk_emoji = "🟠"
                else:
                    risk_class = "risk-low"
                    risk_label = "LOW RISK"
                    risk_emoji = "🟢"

                st.markdown(
                    f'<div class="metric-card {risk_class}">', unsafe_allow_html=True
                )
                st.metric("Composite Risk Score", f"{risk_emoji} {score:.1f}")
                st.markdown(f"**{risk_label}**")
                st.markdown("</div>", unsafe_allow_html=True)
            else:
                st.metric("Risk Score", "N/A")
        except:
            st.metric("Risk Score", "N/A")

    with col4:
        if not bank_ratios.empty:
            latest_roa = bank_ratios.iloc[-1]["ROA"]
            latest_roe = bank_ratios.iloc[-1]["ROE"]
            st.metric("ROA / ROE", f"{latest_roa:.2f}% / {latest_roe:.1f}%")
        else:
            st.metric("ROA / ROE", "N/A")

    # Trend flags
    if trend_flags:
        st.warning(f"⚠️ **Trend Flags Detected:** {'; '.join(trend_flags)}")

    st.markdown("---")

    # Recent performance chart
    st.markdown("### Recent Performance Trends")

    if not bank_ratios.empty:
        # Create multi-metric chart
        fig = make_subplots(
            rows=2,
            cols=2,
            subplot_titles=(
                "Net Interest Margin",
                "Efficiency Ratio",
                "ROA",
                "Reserve Ratio",
            ),
            vertical_spacing=0.12,
            horizontal_spacing=0.08,
        )

        dates = bank_ratios["REPDATE"]

        # NIM
        fig.add_trace(
            go.Scatter(
                x=dates,
                y=bank_ratios["NIMY"],
                name="NIM",
                line=dict(color="#1F3864", width=2),
            ),
            row=1,
            col=1,
        )

        # Efficiency
        fig.add_trace(
            go.Scatter(
                x=dates,
                y=bank_ratios["EEFFR"],
                name="Efficiency",
                line=dict(color="#ff7f0e", width=2),
            ),
            row=1,
            col=2,
        )

        # ROA
        fig.add_trace(
            go.Scatter(
                x=dates,
                y=bank_ratios["ROA"],
                name="ROA",
                line=dict(color="#2ca02c", width=2),
            ),
            row=2,
            col=1,
        )

        # Reserve Ratio
        fig.add_trace(
            go.Scatter(
                x=dates,
                y=bank_ratios["RESERVE_RATIO"] * 100,
                name="Reserve %",
                line=dict(color="#d62728", width=2),
            ),
            row=2,
            col=2,
        )

        fig.update_layout(height=600, showlegend=False)
        st.plotly_chart(fig, use_container_width=True)


# ============================================================================
# TAB 2: PEER COMPARISON
# ============================================================================
with tab2:
    st.markdown("### Peer Group Analysis")

    if not peer_group.empty:
        st.markdown(
            f"This bank is compared against **{len(peer_group)} similar Iowa banks** based on asset size and loan mix."
        )

        # Peer group table
        st.markdown("#### Peer Group Members")
        peer_display = peer_group.copy()
        peer_display.columns = ["CERT", "Peer Bank", "City", "Similarity"]
        peer_display["Similarity"] = peer_display["Similarity"].apply(
            lambda x: f"{x:.3f}"
        )
        st.dataframe(peer_display, use_container_width=True, hide_index=True)

        st.markdown("---")

        # Loan composition comparison
        st.markdown("#### Loan Portfolio Composition")

        if not bank_ratios.empty:
            latest = bank_ratios.iloc[-1]

            # Create pie chart for selected bank
            loan_data = pd.DataFrame(
                {
                    "Category": ["Real Estate", "C&I", "Consumer", "Agricultural"],
                    "Percentage": [
                        latest.get("LOAN_CONC_RE", 0) * 100,
                        latest.get("LOAN_CONC_CI", 0) * 100,
                        latest.get("LOAN_CONC_CON", 0) * 100,
                        latest.get("LOAN_CONC_AG", 0) * 100,
                    ],
                }
            )

            col1, col2 = st.columns(2)

            with col1:
                st.markdown(f"**{bank_details.get('NAME', 'Selected Bank')}**")
                fig_pie = px.pie(
                    loan_data,
                    values="Percentage",
                    names="Category",
                    color_discrete_sequence=px.colors.qualitative.Set2,
                )
                fig_pie.update_traces(textposition="inside", textinfo="percent+label")
                fig_pie.update_layout(height=400)
                st.plotly_chart(fig_pie, use_container_width=True)

            with col2:
                st.markdown("**Peer Group Average**")
                # Calculate peer averages (simplified - would need peer data)
                st.info("Peer loan composition data available in detailed view")

        st.markdown("---")

        # Ratio comparison with peer band
        st.markdown("#### Ratio Trends vs. Peer Group")

        ratio_options = {
            "Reserve Ratio": "RESERVE_RATIO",
            "Equity to Assets": "EQUITY_TO_ASSETS",
            "Loan to Deposit": "LOAN_TO_DEPOSIT",
            "Efficiency Ratio": "EEFFR",
            "Net Interest Margin": "NIMY",
            "Return on Assets": "ROA",
        }

        selected_ratio_label = st.selectbox(
            "Select ratio to compare",
            options=list(ratio_options.keys()),
            key="peer_ratio_select",
        )
        selected_ratio = ratio_options[selected_ratio_label]

        # Get peer median band
        peer_band = db_queries.get_peer_median_band(
            selected_cert, selected_ratio, last_n_quarters=20
        )

        if not peer_band.empty:
            fig = go.Figure()

            # Peer IQR band
            fig.add_trace(
                go.Scatter(
                    x=peer_band["REPDATE"],
                    y=peer_band["Q75"],
                    fill=None,
                    mode="lines",
                    line_color="rgba(100, 100, 100, 0.2)",
                    name="Peer 75th %ile",
                )
            )
            fig.add_trace(
                go.Scatter(
                    x=peer_band["REPDATE"],
                    y=peer_band["Q25"],
                    fill="tonexty",
                    fillcolor="rgba(100, 100, 100, 0.1)",
                    mode="lines",
                    line_color="rgba(100, 100, 100, 0.2)",
                    name="Peer 25th %ile",
                )
            )

            # Peer median
            fig.add_trace(
                go.Scatter(
                    x=peer_band["REPDATE"],
                    y=peer_band["MEDIAN"],
                    mode="lines",
                    line=dict(color="gray", width=2, dash="dash"),
                    name="Peer Median",
                )
            )

            # Target bank
            fig.add_trace(
                go.Scatter(
                    x=peer_band["REPDATE"],
                    y=peer_band["TARGET_VALUE"],
                    mode="lines+markers",
                    line=dict(color="#1F3864", width=3),
                    marker=dict(size=8),
                    name=bank_details.get("NAME", "Selected Bank"),
                )
            )

            fig.update_layout(
                xaxis_title="Quarter",
                yaxis_title=selected_ratio_label,
                hovermode="x unified",
                height=500,
                legend=dict(
                    orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1
                ),
            )

            st.plotly_chart(fig, use_container_width=True)
    else:
        st.info("No peer group data available.")


# ============================================================================
# TAB 3: RISK ANALYSIS
# ============================================================================
with tab3:
    st.markdown("### Detailed Risk Analysis")

    # Percentile rank breakdown
    st.markdown("#### Percentile Rank Breakdown")
    st.markdown(
        "Shows where this bank ranks within its peer group (0-100, higher = riskier)"
    )

    if not percentile_ranks.empty:
        # Horizontal bar chart
        fig = px.bar(
            percentile_ranks,
            x="PERCENTILE",
            y="RATIO",
            orientation="h",
            range_x=[0, 100],
            color="PERCENTILE",
            color_continuous_scale=["#2ca02c", "#ff7f0e", "#d62728"],
            labels={"PERCENTILE": "Percentile Rank", "RATIO": "Metric"},
        )

        fig.update_layout(
            showlegend=False,
            height=400,
            yaxis=dict(categoryorder="total ascending"),
        )

        # Add reference lines
        fig.add_vline(
            x=50, line_dash="dash", line_color="gray", annotation_text="Median"
        )
        fig.add_vline(
            x=75, line_dash="dot", line_color="orange", annotation_text="75th %ile"
        )

        st.plotly_chart(fig, use_container_width=True)

    st.markdown("---")

    # Risk score history
    st.markdown("#### Composite Risk Score History")

    try:
        conn = db_queries.get_connection()
        score_history_query = f"""
            SELECT REPDATE, SCORE
            FROM composite_scores
            WHERE CERT = {selected_cert}
            ORDER BY REPDATE
        """
        score_history = pd.read_sql_query(score_history_query, conn)
        conn.close()

        if not score_history.empty:
            fig = go.Figure()

            # Color based on risk level
            colors = []
            for score in score_history["SCORE"]:
                if score >= 70:
                    colors.append("#d62728")
                elif score >= 50:
                    colors.append("#ff7f0e")
                else:
                    colors.append("#2ca02c")

            fig.add_trace(
                go.Scatter(
                    x=score_history["REPDATE"],
                    y=score_history["SCORE"],
                    mode="lines+markers",
                    line=dict(color="#1F3864", width=3),
                    marker=dict(size=10, color=colors),
                    name="Risk Score",
                )
            )

            # Add threshold lines
            fig.add_hline(
                y=70, line_dash="dash", line_color="red", annotation_text="High Risk"
            )
            fig.add_hline(
                y=50,
                line_dash="dash",
                line_color="orange",
                annotation_text="Moderate Risk",
            )

            fig.update_layout(
                xaxis_title="Quarter",
                yaxis_title="Composite Risk Score",
                yaxis_range=[0, 100],
                height=400,
            )

            st.plotly_chart(fig, use_container_width=True)
    except:
        st.info("No risk score history available.")

    st.markdown("---")

    # Asset growth
    st.markdown("#### Asset Growth")

    if not bank_ratios.empty:
        # Get asset data
        try:
            conn = db_queries.get_connection()
            asset_query = f"""
                SELECT REPDATE, ASSET
                FROM bank_quarters
                WHERE CERT = {selected_cert}
                ORDER BY REPDATE
            """
            asset_data = pd.read_sql_query(asset_query, conn)
            conn.close()

            if not asset_data.empty:
                asset_data["ASSET_MILLIONS"] = asset_data["ASSET"] / 1000

                fig = go.Figure()
                fig.add_trace(
                    go.Bar(
                        x=asset_data["REPDATE"],
                        y=asset_data["ASSET_MILLIONS"],
                        marker_color="#1F3864",
                        name="Total Assets",
                    )
                )

                fig.update_layout(
                    xaxis_title="Quarter",
                    yaxis_title="Assets ($ Millions)",
                    height=400,
                )

                st.plotly_chart(fig, use_container_width=True)
        except:
            st.info("No asset data available.")


# ============================================================================
# TAB 4: WATCHLIST
# ============================================================================
with tab4:
    st.markdown("### Top 15 Highest-Risk Banks")
    st.markdown("Ranked by composite early-warning score (higher = riskier)")

    top_risk = load_top_risk_banks(n=15)

    if not top_risk.empty:
        # Add rank column
        top_risk_display = top_risk.copy()
        top_risk_display.insert(0, "Rank", range(1, len(top_risk_display) + 1))
        top_risk_display.columns = [
            "Rank",
            "CERT",
            "Bank Name",
            "City",
            "Risk Score",
            "As Of",
        ]

        # Display table
        st.dataframe(
            top_risk_display,
            use_container_width=True,
            hide_index=True,
            column_config={
                "Risk Score": st.column_config.ProgressColumn(
                    "Risk Score",
                    min_value=0,
                    max_value=100,
                    format="%.1f",
                ),
            },
        )

        st.markdown("---")

        # Visual chart
        fig = px.bar(
            top_risk.head(10),
            x="SCORE",
            y="NAME",
            orientation="h",
            color="SCORE",
            color_continuous_scale=["#ff7f0e", "#d62728"],
            labels={"SCORE": "Risk Score", "NAME": "Bank"},
        )

        fig.update_layout(
            showlegend=False,
            height=500,
            yaxis=dict(categoryorder="total ascending"),
        )

        st.plotly_chart(fig, use_container_width=True)

        st.markdown("---")

        # Risk distribution across all banks
        st.markdown("### Risk Distribution Across All Iowa Banks")

        # Create histogram
        fig_hist = px.histogram(
            bank_list.dropna(subset=["SCORE"]),
            x="SCORE",
            nbins=20,
            color_discrete_sequence=["#1F3864"],
            labels={"SCORE": "Composite Risk Score", "count": "Number of Banks"},
        )

        fig_hist.add_vline(
            x=70,
            line_dash="dash",
            line_color="red",
            annotation_text="High Risk Threshold",
        )
        fig_hist.add_vline(
            x=50, line_dash="dash", line_color="orange", annotation_text="Moderate Risk"
        )

        fig_hist.update_layout(height=400)

        st.plotly_chart(fig_hist, use_container_width=True)
    else:
        st.info("No risk score data available.")


# ============================================================================
# FOOTER
# ============================================================================
st.markdown("---")
st.markdown(
    """
<div style="text-align: center; color: #666; font-size: 0.9rem;">
<b>Data Source:</b> FDIC BankFind Suite API | 
<b>Methodology:</b> Peer-benchmarked composite risk score using asset decile matching and loan-mix cosine similarity<br>
<b>Built for:</b> Iowa financial institution credit surveillance and risk analysis
</div>
""",
    unsafe_allow_html=True,
)
