"""
streamlit_app.py — Live Dashboard for Iowa Community Bank Credit Risk Engine

Run with: streamlit run streamlit_app.py

This dashboard displays:
1. Bank selector with search
2. Key metrics summary
3. Peer comparison panel
4. Time-series charts with peer median bands
5. Top 15 highest-risk banks watchlist
6. Percentile rank breakdown
"""

import streamlit as st
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from plotly.subplots import make_subplots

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
    }
    .sub-header {
        font-size: 1.2rem;
        color: #666;
        margin-bottom: 2rem;
    }
    .metric-card {
        background: #f8f9fa;
        padding: 1rem;
        border-radius: 8px;
        border-left: 4px solid #1F3864;
    }
    .risk-high {
        border-left-color: #d62728;
    }
    .risk-medium {
        border-left-color: #ff7f0e;
    }
    .risk-low {
        border-left-color: #2ca02c;
    }
</style>
""",
    unsafe_allow_html=True,
)


# ============================================================================
# SIDEBAR
# ============================================================================
st.sidebar.markdown("## 🏦 Iowa Bank Credit Risk Monitor")
st.sidebar.markdown("---")

# Load bank list
try:
    bank_list = db_queries.get_bank_list()
except FileNotFoundError as e:
    st.error(str(e))
    st.stop()

# Bank selector with search
search_term = st.sidebar.text_input("🔍 Search banks", "")

if search_term:
    filtered_banks = bank_list[
        bank_list["NAME"].str.contains(search_term, case=False)
        | bank_list["CITY"].str.contains(search_term, case=False)
    ]
else:
    filtered_banks = bank_list

if filtered_banks.empty:
    st.sidebar.warning("No banks found matching your search.")
    st.stop()

# Create display options for selectbox
bank_options = {}
for _, row in filtered_banks.iterrows():
    cert = row["CERT"]
    name = row["NAME"]
    city = row["CITY"]
    score = row["SCORE"]
    score_str = f"Risk: {score:.0f}" if pd.notna(score) else "No score"
    bank_options[cert] = f"{name} ({city}) — {score_str}"

selected_cert = st.sidebar.selectbox(
    "Select a bank to analyze",
    options=list(bank_options.keys()),
    format_func=lambda x: bank_options[x],
)

st.sidebar.markdown("---")
st.sidebar.markdown("### Quick Stats")

# Get latest quarter
latest_quarter = db_queries.get_latest_quarter()
st.sidebar.metric("Latest Quarter", latest_quarter)

# Total banks
st.sidebar.metric("Active Banks", len(bank_list))

# Banks with trend flags
conn = db_queries.get_connection()
trend_count = pd.read_sql_query(
    "SELECT COUNT(DISTINCT CERT) FROM trend_flags", conn
).iloc[0, 0]
conn.close()
st.sidebar.metric("Banks with Trend Flags", trend_count)


# ============================================================================
# MAIN CONTENT
# ============================================================================

# Header
st.markdown(
    '<div class="main-header">Iowa Community Bank Credit Surveillance</div>',
    unsafe_allow_html=True,
)
st.markdown(
    '<div class="sub-header">Peer-benchmarked early-warning system for Iowa financial institutions</div>',
    unsafe_allow_html=True,
)

# Get selected bank data
bank_details = db_queries.get_bank_details(selected_cert)
bank_ratios = db_queries.get_bank_ratios(selected_cert, last_n_quarters=20)
peer_group = db_queries.get_peer_group(selected_cert)
trend_flags = db_queries.get_trend_flags(selected_cert)

if bank_details.empty if isinstance(bank_details, pd.DataFrame) else not bank_details:
    st.error("No data found for selected bank.")
    st.stop()

# ============================================================================
# SECTION 1: Bank Overview & Key Metrics
# ============================================================================
st.markdown("## 📊 Bank Overview")

col1, col2, col3, col4 = st.columns(4)

with col1:
    st.markdown(f"**{bank_details.get('NAME', 'N/A')}**")
    st.markdown(f"{bank_details.get('CITY', 'N/A')}, IA")

with col2:
    asset = bank_details.get("ASSET", 0)
    asset_millions = asset / 1000 if asset else 0
    st.metric("Total Assets", f"${asset_millions:,.0f}M")

with col3:
    offices = bank_details.get("OFFICES", 0)
    st.metric("Branch Offices", offices)

with col4:
    # Get latest composite score
    if not bank_ratios.empty:
        latest_score_query = f"""
            SELECT SCORE FROM composite_scores
            WHERE CERT = {selected_cert}
            ORDER BY REPDATE DESC LIMIT 1
        """
        conn = db_queries.get_connection()
        score_df = pd.read_sql_query(latest_score_query, conn)
        conn.close()

        if not score_df.empty and pd.notna(score_df.iloc[0, 0]):
            score = score_df.iloc[0, 0]
            delta = None

            # Calculate change from previous quarter
            if len(score_df) > 1:
                prev_score_query = f"""
                    SELECT SCORE FROM composite_scores
                    WHERE CERT = {selected_cert}
                    ORDER BY REPDATE DESC LIMIT 1 OFFSET 1
                """
                conn = db_queries.get_connection()
                prev_df = pd.read_sql_query(prev_score_query, conn)
                conn.close()

                if not prev_df.empty and pd.notna(prev_df.iloc[0, 0]):
                    delta = score - prev_df.iloc[0, 0]

            # Determine risk level
            if score >= 70:
                risk_class = "risk-high"
                risk_label = "HIGH RISK"
            elif score >= 50:
                risk_class = "risk-medium"
                risk_label = "MODERATE RISK"
            else:
                risk_class = "risk-low"
                risk_label = "LOW RISK"

            st.markdown(
                f'<div class="metric-card {risk_class}">', unsafe_allow_html=True
            )
            st.metric("Composite Risk Score", f"{score:.1f}", delta=delta)
            st.markdown(f"**{risk_label}**")
            st.markdown("</div>", unsafe_allow_html=True)
        else:
            st.metric("Composite Risk Score", "N/A")
    else:
        st.metric("Composite Risk Score", "N/A")

# Trend flags
if trend_flags:
    st.warning(f"⚠️ **Trend Flags Detected:** {'; '.join(trend_flags)}")


# ============================================================================
# SECTION 2: Peer Comparison
# ============================================================================
st.markdown("---")
st.markdown("## 👥 Peer Group Comparison")

st.markdown(
    f"This bank is compared against **{len(peer_group)} similar Iowa banks** based on asset size and loan mix."
)

if not peer_group.empty:
    # Display peer group table
    peer_display = peer_group.copy()
    peer_display.columns = ["CERT", "Peer Bank", "City", "Similarity"]
    peer_display["Similarity"] = peer_display["Similarity"].apply(lambda x: f"{x:.3f}")
    st.dataframe(peer_display, use_container_width=True, hide_index=True)
else:
    st.info("No peer group data available.")


# ============================================================================
# SECTION 3: Time-Series Charts with Peer Bands
# ============================================================================
st.markdown("---")
st.markdown("## 📈 Ratio Trends vs. Peer Group")

if not bank_ratios.empty:
    # Ratio selector
    ratio_options = {
        "Reserve Ratio": "RESERVE_RATIO",
        "Equity to Assets": "EQUITY_TO_ASSETS",
        "Loan to Deposit": "LOAN_TO_DEPOSIT",
        "Efficiency Ratio": "EEFFR",
        "Net Interest Margin": "NIMY",
        "Return on Assets": "ROA",
    }

    selected_ratio_label = st.selectbox(
        "Select ratio to visualize",
        options=list(ratio_options.keys()),
    )
    selected_ratio = ratio_options[selected_ratio_label]

    # Get peer median band
    peer_band = db_queries.get_peer_median_band(
        selected_cert, selected_ratio, last_n_quarters=20
    )

    if not peer_band.empty:
        # Create chart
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
                showlegend=True,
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
                showlegend=True,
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

        # Determine if higher or lower is better for this ratio
        if selected_ratio in ["RESERVE_RATIO", "EQUITY_TO_ASSETS", "NIMY", "ROA"]:
            y_label = f"{selected_ratio_label} (higher = better)"
        else:
            y_label = f"{selected_ratio_label} (lower = better)"

        fig.update_layout(
            xaxis_title="Quarter",
            yaxis_title=y_label,
            hovermode="x unified",
            height=500,
            legend=dict(
                orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1
            ),
        )

        st.plotly_chart(fig, use_container_width=True)
    else:
        st.info("No peer comparison data available for this ratio.")
else:
    st.info("No ratio data available for this bank.")


# ============================================================================
# SECTION 4: Percentile Rank Breakdown
# ============================================================================
st.markdown("---")
st.markdown("## 🎯 Percentile Rank Breakdown")

st.markdown(
    "Shows where this bank ranks within its peer group on each key metric (0-100 scale, higher = riskier)."
)

percentile_ranks = db_queries.get_percentile_ranks(selected_cert)

if not percentile_ranks.empty:
    # Create horizontal bar chart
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
    fig.add_vline(x=50, line_dash="dash", line_color="gray", annotation_text="Median")
    fig.add_vline(
        x=75, line_dash="dot", line_color="orange", annotation_text="75th %ile"
    )

    st.plotly_chart(fig, use_container_width=True)

    # Display as table too
    st.dataframe(percentile_ranks, use_container_width=True, hide_index=True)
else:
    st.info("No percentile rank data available.")


# ============================================================================
# SECTION 5: Top Risk Watchlist
# ============================================================================
st.markdown("---")
st.markdown("## 🚨 Top 15 Highest-Risk Banks")

st.markdown("Ranked by composite early-warning score (higher = riskier).")

top_risk = db_queries.get_top_risk_banks(n=15)

if not top_risk.empty:
    # Add rank column
    top_risk.insert(0, "Rank", range(1, len(top_risk) + 1))

    # Format for display
    display_df = top_risk.copy()
    display_df.columns = ["Rank", "CERT", "Bank Name", "City", "Risk Score", "As Of"]
    display_df["Risk Score"] = display_df["Risk Score"].apply(
        lambda x: f"{x:.1f}" if pd.notna(x) else "N/A"
    )

    st.dataframe(
        display_df,
        use_container_width=True,
        hide_index=True,
        column_config={
            "Risk Score": st.column_config.NumberColumn(format="%.1f"),
        },
    )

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
        height=400,
        yaxis=dict(categoryorder="total ascending"),
    )

    st.plotly_chart(fig, use_container_width=True)
else:
    st.info("No risk score data available.")


# ============================================================================
# FOOTER
# ============================================================================
st.markdown("---")
st.markdown("""
**Data Source:** FDIC BankFind Suite API | **Methodology:** Peer-benchmarked composite risk score using asset decile matching and loan-mix cosine similarity

**Built for:** Iowa financial institution credit surveillance and risk analysis
""")
