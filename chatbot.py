"""
GridNetX Intelligent AI Assistant (Local Rule-Based Implementation)
------------------------------------------------------------------
Provides secure, read-only grid telemetry explanations, alert summaries,
machine learning forecast interpretations, renewable solar energy flow breakdowns,
and energy conservation recommendations.

Safety & Security Guarantees:
1. 100% Local & Rule-Based: Zero external API calls, zero third-party data transmission.
2. Read-Only: Never inserts or mutates sensor readings, alerts, users, or model files.
3. No Code Execution: User inputs are sanitized; arbitrary commands/eval are never run.
4. Role-Aware: Respects the user's role (admin, operator, viewer) and tailors guidance.
5. Strict Attribution: Clearly distinguishes physical concepts from synthetic academic simulations.
"""

import re
import datetime
import math
import numpy as np

from location_demand import geocode_location, generate_location_demand_profile

DISCLAIMER_TEXT = (
    "Disclaimer: GridNetX Assistant explanations and recommendations are for academic and demonstration "
    "purposes. Telemetry and solar flows in this project are synthetic simulations and not certified physical grid measurements."
)

POPULAR_DEMO_TOWNS = ['dharmapuri', 'tiruchengode', 'salem', 'coimbatore', 'chennai', 'madurai', 'erode']

def classify_intent(text: str) -> str:
    """Classify user query into a domain-specific grid monitoring intent."""
    q = text.lower().strip()

    # 1. Location-based Evening Peak explanation
    if (re.search(r'\bwhy\b', q) and re.search(r'\b(evening|night|dusk)\b', q) and re.search(r'\b(demand|peak|higher|high|load)\b', q)) or \
       re.search(r'\bwhy\s+is\s+simulated\s+demand\s+higher\s+in\s+the\s+evening\b', q):
        return 'evening_peak_explanation'

    # 2. Location Highest / Peak demand query
    if (re.search(r'\bwhich\b', q) and re.search(r'\b(highest|maximum|peak|greatest)\b', q) and re.search(r'\b(demand|predicted)\b', q)) or \
       re.search(r'\b(highest|maximum|peak)\s+predicted\s+demand\b', q):
        return 'location_highest'

    # 3. Location Compare query
    if re.search(r'\bcompare\b', q) and (
        any(town in q for town in POPULAR_DEMO_TOWNS) or re.search(r'\bcompare\s+[a-z\s]+?\s+(?:and|with|to)\s+[a-z\s]+', q)
    ):
        return 'location_compare'

    # 4. Location Forecast query ("Predict demand in Salem after 30 minutes")
    if (re.search(r'\b(predict|forecast)\b', q) and any(town in q for town in POPULAR_DEMO_TOWNS)) or \
       (re.search(r'\b(predict|forecast)\b.*?\b(?:demand|power|load)\b.*?\bin\s+[a-z]+', q)):
        return 'location_forecast'

    # 5. Location Demand query ("What is the demand in Dharmapuri?")
    if (re.search(r'\b(?:demand|power|consumption|load)\s+(?:in|for|at)\s+[a-z]+', q) or
        any(f"demand in {town}" in q or f"demand for {town}" in q or f"{town} demand" in q for town in POPULAR_DEMO_TOWNS) or
        (any(town in q for town in POPULAR_DEMO_TOWNS) and re.search(r'\b(demand|power|load|status)\b', q))):
        return 'location_demand'

    # 6. Machine Learning forecast (highest priority for model / prediction / forecast queries)
    if re.search(r'\b(forecast|predict|prediction|ml|machine learning|ridge|horizon)\b', q):
        return 'ml_forecast'

    # 2. Renewables & Solar
    if re.search(r'\b(solar|renewable|renewables|pv|photovoltaic|sun|export|clean energy)\b', q):
        return 'renewables_solar'

    # 3. Alerts & faults
    if re.search(r'\b(alert|alerts|fault|faults|warning|warnings|alarm|alarms|issue|issues|problem|problems|unack|incident)\b', q):
        return 'alerts_summary'

    # 4. Energy savings & optimization
    if re.search(r'\b(save|saving|savings|efficiency|efficient|conserve|conservation|tips?|recommend|recommendation|recommendations|reduce|cost|optimize|optimization)\b', q):
        return 'energy_saving'

    # 5. Role & Permissions
    if re.search(r'\b(role|roles|permission|permissions|privilege|privileges|admin|operator|viewer|access level)\b', q):
        return 'role_permissions'

    # 6. Specific single metrics (when explicitly focused on one metric)
    if re.search(r'\b(voltage|volts?)\b', q) and not re.search(r'\b(all|telemetry|reading|readings|metrics|overview)\b', q):
        return 'voltage_specific'
    if re.search(r'\b(frequency|hz|hertz)\b', q) and not re.search(r'\b(all|telemetry|reading|readings|metrics|overview)\b', q):
        return 'frequency_specific'
    if re.search(r'\b(amperage|amps?|electric current)\b', q) and not re.search(r'\b(all|telemetry|reading|readings|metrics|overview)\b', q):
        return 'current_specific'

    # 7. General telemetry / readings / status
    if re.search(r'\b(reading|readings|telemetry|metric|metrics|sensor|measure|measurement|grid status|how is the grid|overview|status)\b', q) or \
       re.search(r'\b(voltage|power|frequency|energy)\b', q):
        return 'telemetry_overview'

    # 8. Greeting / Help
    if re.search(r'\b(hi|hello|hey|greetings|help|who are you|what can you do|about you)\b', q) or len(q) < 4:
        return 'greeting_help'

    return 'general_help'


def format_telemetry_response(readings) -> str:
    if not readings:
        return (
            "**Grid Telemetry Status:** No historical sensor readings are currently recorded in the database.\n\n"
            "Once telemetry data arrives via MQTT or simulated readings, you will be able to monitor Voltage, Current, "
            "Power, Frequency, and Cumulative Energy here."
        )

    r = readings[0]
    v = float(r.voltage)
    i = float(r.current)
    p = float(r.power)
    f = float(r.frequency)
    e = float(r.energy)
    ts = r.timestamp.strftime('%Y-%m-%d %H:%M:%S UTC') if hasattr(r.timestamp, 'strftime') else str(r.timestamp)

    v_status = "Nominal (Within 114V – 126V ANSI range)" if 114.0 <= v <= 126.0 else "Out of normal nominal tolerance"
    f_status = "Synchronized (Within 59.8 – 60.2 Hz standard)" if 59.8 <= f <= 60.2 else "Frequency deviation"

    return (
        f"### Current Grid Telemetry Analysis\n"
        f"*Latest reading recorded at: `{ts}`*\n\n"
        f"- **Voltage:** **{v:.2f} V** — *Electrical pressure driving current.* {v_status}.\n"
        f"- **Current:** **{i:.2f} A** — *Flow rate of electric charge through the monitored feeder.* Healthy residential/light-commercial load.\n"
        f"- **Active Power:** **{p:.2f} W** ({p/1000.0:.3f} kW) — *Real energy consumed per second* ($P = V \\times I$).\n"
        f"- **Grid Frequency:** **{f:.2f} Hz** — *Rotational speed of grid generators.* {f_status}.\n"
        f"- **Cumulative Energy:** **{e:.2f} kWh** — *Total electrical work performed over time.*\n\n"
        f"**Engineering Note:** Active power in Watts represents instantaneous demand. Running high-wattage equipment simultaneously pushes both current and power upward."
    )


def format_voltage_response(readings) -> str:
    v_val = f"{float(readings[0].voltage):.2f} V" if readings else "120.00 V (Nominal baseline)"
    return (
        f"### Voltage Parameter & Status\n\n"
        f"**What is Voltage?**\n"
        f"Voltage (measured in Volts, **V**) is the electrical potential difference or 'pressure' that pushes electrical charge through conductors, analogous to water pressure in a pipe.\n\n"
        f"- **Current Monitored Reading:** **{v_val}**\n"
        f"- **Healthy Operating Band:** Standard North American single-phase grid supplies nominal **120 V AC** (acceptable ANSI C84.1 Range A is **114 V to 126 V**).\n"
        f"- **Over-Voltage (> 126 V):** Can overheat sensitive electronics and shorten capacitor life.\n"
        f"- **Under-Voltage (< 114 V):** Can cause inductive motors to draw excess current, run hot, or stall.\n\n"
        f"*Note: In this demonstration platform, voltage readings are generated by the simulation pipeline.*"
    )


def format_frequency_response(readings) -> str:
    f_val = f"{float(readings[0].frequency):.2f} Hz" if readings else "60.00 Hz (Nominal baseline)"
    return (
        f"### Grid Frequency Parameter & Status\n\n"
        f"**What is Grid Frequency?**\n"
        f"Frequency (measured in Hertz, **Hz**) indicates how many times per second alternating current (AC) cycles back and forth. In the North American interconnection, the standard is **60.0 Hz**.\n\n"
        f"- **Current Monitored Reading:** **{f_val}**\n"
        f"- **Grid Balance Indicator:** Frequency reflects the instantaneous balance between electricity generation and electricity demand.\n"
        f"  - **Generation > Demand:** Generators spin faster, causing frequency to rise above 60.0 Hz.\n"
        f"  - **Demand > Generation:** Heavy load drags generators down, causing frequency to drop below 60.0 Hz.\n"
        f"- **Healthy Thresholds:** Power grids tightly govern frequency within **59.9 Hz to 60.1 Hz**."
    )


def format_current_response(readings) -> str:
    i_val = f"{float(readings[0].current):.2f} A" if readings else "10.00 A (Nominal baseline)"
    return (
        f"### Current Parameter & Status\n\n"
        f"**What is Electrical Current?**\n"
        f"Current (measured in Amperes, **A**) is the volume or flow rate of electric charge traversing the monitored circuit per second.\n\n"
        f"- **Current Monitored Reading:** **{i_val}**\n"
        f"- **Thermal Protection:** Cable cross-sections and circuit breakers are rated for specific maximum currents. High currents generate resistive heat ($P_{{loss}} = I^2 \\times R$).\n"
        f"- **GridNetX Threshold:** The system automatically flags alerts when current exceeds **12.0 A** to protect simulated branch circuits from thermal overload."
    )


def format_alerts_response(alerts, user_role: str) -> str:
    if not alerts:
        return (
            "### System Faults and Alerts Summary\n\n"
            "**All Clear:** There are currently **0 alerts** recorded in the database.\n"
            "The system is operating under nominal grid conditions with no over-voltage or over-current events detected."
        )

    total = len(alerts)
    unacked = [a for a in alerts if not a.acknowledged]
    acked = [a for a in alerts if a.acknowledged]

    unacked_count = len(unacked)
    acked_count = len(acked)

    recent_summary = ""
    if unacked:
        recent_summary += "\n**Active (Unacknowledged) Alerts:**\n"
        for a in unacked[:5]:
            ts = a.timestamp.strftime('%H:%M:%S') if hasattr(a.timestamp, 'strftime') else str(a.timestamp)
            recent_summary += f"- `[ID #{a.id}]` **{a.message}** recorded at {ts}\n"
    else:
        recent_summary += "\n*All existing alerts have been acknowledged by the operations team.*\n"

    role_note = ""
    if user_role == 'viewer':
        role_note = "\n*Note: You are currently signed in as a **Viewer**. Alert acknowledgement requires an **Operator** or **Administrator** account.*"
    else:
        role_note = f"\n*As an **{user_role.capitalize()}**, you can acknowledge active alerts on the Faults & Alerts page (`/alerts`).*"

    return (
        f"### System Faults and Alerts Summary\n\n"
        f"- **Total Alerts Recorded:** **{total}**\n"
        f"- **Pending Unacknowledged:** **{unacked_count}**\n"
        f"- **Resolved / Acknowledged:** **{acked_count}**\n"
        f"{recent_summary}"
        f"{role_note}\n\n"
        f"**Recommended Action:** High voltage or high current alerts indicate potential feeder congestion. Verify circuit load balance and inspect downstream equipment."
    )


def format_ml_forecast_response(readings, get_model_and_metadata) -> str:
    model, metadata = get_model_and_metadata()

    if not model or len(readings) < 3:
        return (
            "### 5-Minute ML Power Forecast\n\n"
            "The ML forecast engine uses a scikit-learn **Ridge Regression Pipeline** to forecast grid power demand 5 minutes ahead.\n\n"
            "**Status:** Waiting for at least 3 historical readings to compute lag features and rolling averages.\n\n"
            "**Model Architecture:**\n"
            r"- **Features:** 3 historical power lags ($P_{t}, P_{t-1}, P_{t-2}$), 3-step rolling average, voltage, current, frequency, and cyclical diurnal time features ($\sin, \cos$ of hour)." + "\n"
            "- **Horizon:** 1 step ahead (5 minutes).\n"
            "- **Limitations:** Trained on synthetic diurnal load curves for academic demonstration. Sudden industrial surges or unexpected grid outages fall outside the linear regularization envelope."
        )

    try:
        r0, r1, r2 = readings[0], readings[1], readings[2]
        p_lag0 = float(r0.power)
        p_lag1 = float(r1.power)
        p_lag2 = float(r2.power)
        p_rolling_3 = (p_lag0 + p_lag1 + p_lag2) / 3.0
        v = float(r0.voltage)
        i = float(r0.current)
        f = float(r0.frequency)

        ts = r0.timestamp
        if isinstance(ts, str):
            try:
                ts = datetime.datetime.fromisoformat(ts)
            except Exception:
                ts = datetime.datetime.utcnow()
        hour = ts.hour + (ts.minute / 60.0)

        hour_sin = float(np.sin(2.0 * np.pi * hour / 24.0))
        hour_cos = float(np.cos(2.0 * np.pi * hour / 24.0))

        feat = np.array([[p_lag0, p_lag1, p_lag2, p_rolling_3, v, i, f, hour_sin, hour_cos]], dtype=np.float64)
        pred_w = float(model.predict(feat)[0])
        pred_kw = pred_w / 1000.0
        curr_kw = p_lag0 / 1000.0
        delta_kw = pred_kw - curr_kw

        direction = "increase" if delta_kw > 0.05 else ("decrease" if delta_kw < -0.05 else "remain stable")

        eval_info = ""
        if metadata and 'evaluation_metrics' in metadata:
            m = metadata['evaluation_metrics']
            eval_info = f"\n- **Model Training Metrics:** R² Score: `{m.get('test_r2', 'N/A')}`, MAE: `{m.get('test_mae_watts', 'N/A')} W`."

        return (
            f"### 5-Minute Ahead ML Power Forecast\n\n"
            f"- **Current Active Load:** **{curr_kw:.3f} kW** ({p_lag0:.1f} W)\n"
            f"- **Forecasted Load (t + 5 min):** **{pred_kw:.3f} kW** ({pred_w:.1f} W)\n"
            f"- **Predicted Shift:** Projected to **{direction}** by **{abs(delta_kw):.3f} kW** ({delta_kw*1000:.1f} W).\n\n"
            f"**Model Specifications:**\n"
            f"- **Algorithm:** Scikit-Learn L2 Regularized Ridge Regression Pipeline.{eval_info}\n"
            f"- **Feature Engineering:** Autoregressive lags ($t, t-1, t-2$), rolling load window, and 24-hour sinusoidal harmonic features.\n\n"
            f"**Model Limitations:**\n"
            f"1. **Synthetic Training Data:** The model was trained on synthetic diurnal grid cycles, not live physical utility measurements.\n"
            f"2. **Horizon Scope:** Valid only for short-horizon 5-minute lookaheads; not suitable for multi-day dispatch planning.\n"
            f"3. **Extremes & Anomalies:** Severe grid faults or sudden non-linear industrial spikes exceed the model's standard operating bounds."
        )
    except Exception as err:
        return f"### ML Forecast\nError generating forecast interpretation: {err}"


def format_renewables_response(readings) -> str:
    if not readings:
        return (
            "### Simulated Renewable & Solar Generation\n\n"
            "No telemetry readings are currently available to compute solar energy balance.\n"
            "GridNetX models rooftop photovoltaic (PV) generation using an idealized solar sine curve (6:00 to 18:00 UTC) "
            "with configurable system capacity (default 5.0 kW) and weather clearness factor."
        )

    r = readings[0]
    p_w = float(r.power)
    demand_kw = p_w / 1000.0

    ts = r.timestamp
    if isinstance(ts, str):
        try:
            ts = datetime.datetime.fromisoformat(ts)
        except Exception:
            ts = datetime.datetime.utcnow()
    hour = ts.hour + (ts.minute / 60.0)

    # Standard daylight factor
    if 6.0 <= hour <= 18.0:
        daylight_factor = math.sin(math.pi * (hour - 6.0) / 12.0)
    else:
        daylight_factor = 0.0
    daylight_factor = max(0.0, daylight_factor)

    capacity_kw = 5.0
    weather = 0.85
    solar_kw = round(capacity_kw * daylight_factor * weather, 3)
    self_consumed_kw = round(min(demand_kw, solar_kw), 3)
    grid_import_kw = round(max(0.0, demand_kw - solar_kw), 3)
    solar_export_kw = round(max(0.0, solar_kw - demand_kw), 3)

    ren_pct = round((self_consumed_kw / demand_kw) * 100.0, 1) if demand_kw > 0 else 0.0

    status = "Exporting excess power to grid" if solar_export_kw > 0 else (
        "Importing supplemental power from central grid" if grid_import_kw > 0 else "Self-sufficient (Net Zero)"
    )

    daylight_status = f"Daylight factor is `{daylight_factor:.2f}` (Hour {hour:.1f} UTC)." if daylight_factor > 0 else "Currently nighttime (No solar PV output)."

    return (
        f"### Simulated Rooftop Solar & Renewable Energy Flow\n\n"
        f"- **Simulated Solar Output:** **{solar_kw:.2f} kW** ({daylight_status})\n"
        f"- **Total Facility Demand:** **{demand_kw:.2f} kW**\n"
        f"- **Direct Solar Self-Consumption:** **{self_consumed_kw:.2f} kW**\n"
        f"- **Renewable Contribution:** **{ren_pct}%** of current demand met by on-site solar.\n"
        f"- **Net Grid Exchange:**\n"
        f"  - Grid Import: **{grid_import_kw:.2f} kW**\n"
        f"  - Solar Export: **{solar_export_kw:.2f} kW**\n"
        f"- **Operational Mode:** {status}\n\n"
        f"**Simulation Model Attribution:**\n"
        f"Solar generation values are mathematically synthesized using a sinusoidal daylight insolation curve "
        f"and default 5.0 kW rated PV arrays. They illustrate smart grid distributed generation concepts and are clearly distinguished from physical hardware meters."
    )


def format_energy_saving_response() -> str:
    return (
        f"### GridNetX Energy Optimization & Saving Guide\n\n"
        f"Implementing smart grid energy efficiency practices reduces peak demand charges and optimizes renewable self-consumption:\n\n"
        f"1. **Peak Load Shifting:**\n"
        f"   - Stagger high-draw appliances (HVAC compressors, water heaters, EV charging) away from peak hours (typically 4:00 PM – 9:00 PM).\n"
        f"   - Leverage thermal pre-cooling during high renewable generation windows.\n\n"
        f"2. **Maximize Renewable Self-Consumption:**\n"
        f"   - Align non-critical electrical work with peak daylight hours (10:00 AM – 2:00 PM) when on-site solar generation is highest.\n"
        f"   - Minimizes grid import charges and avoids transmission losses.\n\n"
        f"3. **Power Factor Optimization:**\n"
        f"   - Inductive motor loads (pumps, fans) degrade power factor. Implement power factor correction capacitors to lower total apparent power (kVA) demand.\n\n"
        f"4. **Standby & Phantom Load Mitigation:**\n"
        f"   - Unmonitored idle transformers and control circuitry continually accumulate kWh. Smart power strips and scheduled breakers eliminate off-shift baseline bleed."
    )


def format_role_permissions_response(current_user) -> str:
    role = current_user.role if current_user else 'viewer'
    uname = current_user.username if current_user else 'Guest'

    return (
        f"### Role-Based Access Control in GridNetX\n\n"
        f"You are currently signed in as **{uname}** with the **{role.upper()}** role.\n\n"
        f"**Role Matrix:**\n"
        f"- **Administrator:** Full access across all pages. Can provision new users, disable/enable accounts, reset passwords, acknowledge alerts, and inspect system telemetry.\n"
        f"- **Operator:** Operational engineering access. Can view live dashboards, monitor real-time feeds, review ML predictions, analyze reports, and **acknowledge grid alerts**.\n"
        f"- **Viewer:** Strict read-only access. Can inspect dashboards, monitor charts, view ML forecasts, and download reports, but **cannot acknowledge alerts** or manage user accounts.\n\n"
        f"All state-changing operations are strictly validated on the backend with CSRF tokens and role decorators."
    )


def _extract_locations_from_query(text: str) -> list:
    """Helper to extract mentioned locations from user text."""
    q = text.lower().strip()
    found = [k.capitalize() for k in POPULAR_DEMO_TOWNS if k in q]
    if found:
        return found
    m = re.search(r'\b(?:in|for|at|around)\s+([a-zA-Z\s]+?)(?:\s+after|\s+in|\s+at|\s+for|\?|$|\.|\,)', text, re.I)
    if m:
        cand = m.group(1).strip()
        if cand.lower() not in ('the evening', 'the morning', 'the night', 'the grid', 'minutes', 'hours'):
            return [cand.capitalize()]
    return []

def format_evening_peak_explanation() -> str:
    return (
        "### Diurnal Grid Dynamics: Evening Demand Peak\n\n"
        "Simulated electricity demand naturally surges between **18:00 and 21:30 (6:00 PM – 9:30 PM)** "
        "due to key diurnal demand factors modeled in smart grid engineering:\n\n"
        "1. **Residential Load Coincidence:**\n"
        "   - As occupants return from work and schools, major appliances operate simultaneously: indoor lighting, cooking appliances, air conditioning/fans, entertainment systems, and water heating.\n\n"
        "2. **Commercial & Municipal Overlap:**\n"
        "   - Retail shops, restaurants, commercial offices, and municipal street lighting remain active during early evening transition hours, overlapping with domestic peak consumption.\n\n"
        "3. **Loss of Rooftop Solar PV Generation:**\n"
        "   - During daytime hours (10:00 AM – 3:00 PM), local solar generation offsets building loads. Once the sun sets, solar generation drops to zero, transferring 100% of the evening load onto the grid.\n\n"
        "**Grid Analysis Context:** In power systems engineering, this steep late-afternoon ramp-up and evening peak is famously known as the *Duck Curve*.\n\n"
        "**Simulation Disclosure:** Synthetic demand estimate — not real electricity consumption. Generated for academic simulation and learning."
    )

def format_location_demand_response(user_query: str) -> str:
    locs = _extract_locations_from_query(user_query)
    target = locs[0] if locs else "Dharmapuri"
    results, err = geocode_location(target, limit=1)
    if not results:
        return f"### Location Demand Explorer\n\nCould not resolve location '{target}'. Please check the spelling or search for another city."

    top = results[0]
    p = generate_location_demand_profile(top['name'], top['lat'], top['lon'], top['display_name'], top.get('district', ''), top.get('state', ''))
    
    cur_kw = p['current_demand_kw']
    level = p['demand_level']
    f15 = p['forecasts']['15m']['demand_kw']
    d15 = p['forecasts']['15m']['delta_pct']
    f30 = p['forecasts']['30m']['demand_kw']
    d30 = p['forecasts']['30m']['delta_pct']
    f60 = p['forecasts']['60m']['demand_kw']
    d60 = p['forecasts']['60m']['delta_pct']
    
    return (
        f"### Simulated Electricity Demand: {p['location']['name']}\n"
        f"*{p['location']['display_name']}*\n\n"
        f"- **Current Simulated Demand:** **{cur_kw:.2f} kW**\n"
        f"- **Demand Level:** **{level}** *(Thresholds: Low < 500 kW, Moderate 500-1200 kW, High > 1200 kW)*\n"
        f"- **Short-Term Projections:**\n"
        f"  - **+15 Minutes:** **{f15:.2f} kW** ({d15:+.2f}%)\n"
        f"  - **+30 Minutes:** **{f30:.2f} kW** ({d30:+.2f}%)\n"
        f"  - **+60 Minutes:** **{f60:.2f} kW** ({d60:+.2f}%)\n"
        f"- **Coordinates:** Lat `{top['lat']:.4f}°`, Lon `{top['lon']:.4f}°`\n"
        f"- **Updated:** `{p['updated_at']}`\n\n"
        f"**Simulation Disclosure:** {p['disclaimer']}"
    )

def format_location_forecast_response(user_query: str) -> str:
    locs = _extract_locations_from_query(user_query)
    target = locs[0] if locs else "Salem"
    
    horizon_key = '30m'
    horizon_label = '30 minutes'
    if re.search(r'\b15\s*min', user_query, re.I):
        horizon_key = '15m'
        horizon_label = '15 minutes'
    elif re.search(r'\b60\s*min', user_query, re.I) or re.search(r'\b1\s*hour', user_query, re.I):
        horizon_key = '60m'
        horizon_label = '60 minutes (1 hour)'
        
    results, err = geocode_location(target, limit=1)
    if not results:
        return f"### Location Forecast Explorer\n\nCould not resolve location '{target}'. Please check the spelling or search for another city."

    top = results[0]
    p = generate_location_demand_profile(top['name'], top['lat'], top['lon'], top['display_name'], top.get('district', ''), top.get('state', ''))
    
    cur_kw = p['current_demand_kw']
    fore = p['forecasts'][horizon_key]
    fore_kw = fore['demand_kw']
    d_pct = fore['delta_pct']
    trend_desc = "upward demand surge" if d_pct > 1.0 else ("downward load reduction" if d_pct < -1.0 else "steady / stable load")

    return (
        f"### {horizon_label} Demand Forecast: {p['location']['name']}\n"
        f"*{p['location']['display_name']}*\n\n"
        f"- **Current Demand:** **{cur_kw:.2f} kW** [{p['demand_level']} Demand]\n"
        f"- **Projected Demand in {horizon_label}:** **{fore_kw:.2f} kW**\n"
        f"- **Percentage Change:** **{d_pct:+.2f}%** ({trend_desc})\n"
        f"- **Other Horizons:**\n"
        f"  - +15m: **{p['forecasts']['15m']['demand_kw']:.2f} kW** ({p['forecasts']['15m']['delta_pct']:+.2f}%)\n"
        f"  - +30m: **{p['forecasts']['30m']['demand_kw']:.2f} kW** ({p['forecasts']['30m']['delta_pct']:+.2f}%)\n"
        f"  - +60m: **{p['forecasts']['60m']['demand_kw']:.2f} kW** ({p['forecasts']['60m']['delta_pct']:+.2f}%)\n\n"
        f"**Simulation Disclosure:** {p['disclaimer']}"
    )

def format_location_compare_response(user_query: str) -> str:
    locs = _extract_locations_from_query(user_query)
    loc1_name = locs[0] if len(locs) >= 1 else "Dharmapuri"
    loc2_name = locs[1] if len(locs) >= 2 else "Tiruchengode"
    
    res1, _ = geocode_location(loc1_name, limit=1)
    res2, _ = geocode_location(loc2_name, limit=1)
    
    if not res1 or not res2:
        return f"Could not resolve one of the requested locations for comparison ('{loc1_name}' or '{loc2_name}')."
        
    p1 = generate_location_demand_profile(res1[0]['name'], res1[0]['lat'], res1[0]['lon'], res1[0]['display_name'], res1[0].get('district', ''), res1[0].get('state', ''))
    p2 = generate_location_demand_profile(res2[0]['name'], res2[0]['lat'], res2[0]['lon'], res2[0]['display_name'], res2[0].get('district', ''), res2[0].get('state', ''))
    
    n1, n2 = p1['location']['name'], p2['location']['name']
    c1, c2 = p1['current_demand_kw'], p2['current_demand_kw']
    diff_kw = abs(c1 - c2)
    higher_loc = n1 if c1 >= c2 else n2
    
    return (
        f"### Synthetic Demand Comparison: {n1} vs {n2}\n\n"
        f"| Metric | {n1} | {n2} | Variance |\n"
        f"| :--- | :--- | :--- | :--- |\n"
        f"| **Current Demand** | **{c1:.2f} kW** [{p1['demand_level']}] | **{c2:.2f} kW** [{p2['demand_level']}] | {higher_loc} is higher by {diff_kw:.2f} kW |\n"
        f"| **+15m Forecast** | {p1['forecasts']['15m']['demand_kw']:.2f} kW ({p1['forecasts']['15m']['delta_pct']:+.2f}%) | {p2['forecasts']['15m']['demand_kw']:.2f} kW ({p2['forecasts']['15m']['delta_pct']:+.2f}%) | — |\n"
        f"| **+30m Forecast** | {p1['forecasts']['30m']['demand_kw']:.2f} kW ({p1['forecasts']['30m']['delta_pct']:+.2f}%) | {p2['forecasts']['30m']['demand_kw']:.2f} kW ({p2['forecasts']['30m']['delta_pct']:+.2f}%) | — |\n"
        f"| **+60m Forecast** | {p1['forecasts']['60m']['demand_kw']:.2f} kW ({p1['forecasts']['60m']['delta_pct']:+.2f}%) | {p2['forecasts']['60m']['demand_kw']:.2f} kW ({p2['forecasts']['60m']['delta_pct']:+.2f}%) | — |\n\n"
        f"**Analysis:** {higher_loc} reflects a higher simulated load profile due to municipal scale differences. Both follow standardized diurnal cycle trends.\n\n"
        f"**Simulation Disclosure:** Synthetic demand estimate — not real electricity consumption. Generated for academic simulation and learning."
    )

def format_location_highest_response(user_query: str) -> str:
    locs = _extract_locations_from_query(user_query)
    if len(locs) < 2:
        locs = ["Dharmapuri", "Tiruchengode", "Salem", "Coimbatore"]
        
    profiles = []
    for loc in locs:
        res, _ = geocode_location(loc, limit=1)
        if res:
            p = generate_location_demand_profile(res[0]['name'], res[0]['lat'], res[0]['lon'], res[0]['display_name'], res[0].get('district', ''), res[0].get('state', ''))
            profiles.append(p)
            
    if not profiles:
        return "Could not resolve candidate locations to evaluate highest demand."
        
    profiles.sort(key=lambda x: x['forecasts']['60m']['demand_kw'], reverse=True)
    top = profiles[0]
    
    rows = ""
    for rank, p in enumerate(profiles, 1):
        rows += f"| {rank}. **{p['location']['name']}** | {p['current_demand_kw']:.2f} kW | **{p['forecasts']['60m']['demand_kw']:.2f} kW** | {p['demand_level']} |\n"
        
    return (
        f"### Location Demand Ranking and Highest Projected Load\n\n"
        f"| Location | Current Demand | +60m Projected Peak | Level |\n"
        f"| :--- | :---: | :---: | :---: |\n"
        f"{rows}\n"
        f"**Highest Predicted Demand:** **{top['location']['name']}** has the highest projected load at **{top['forecasts']['60m']['demand_kw']:.2f} kW** ({top['demand_level']} level), representing the largest modeled load center among the evaluated sites.\n\n"
        f"**Simulation Disclosure:** Synthetic demand estimate — not real electricity consumption. Generated for academic demonstration and learning."
    )

def format_help_response(current_user) -> str:
    uname = current_user.username if current_user else 'Engineer'
    role = current_user.role if current_user else 'viewer'

    return (
        f"### GridNetX Operations Assistant ({uname})\n\n"
        f"Local operations assistant (Role: `{role.capitalize()}`). Queries are processed on this workstation with read-only database operations.\n\n"
        f"**Suggested topics:**\n"
        f"- *\"What is the demand in Dharmapuri?\"* — Area simulated load and multi-horizon predictions.\n"
        f"- *\"Predict demand in Salem after 30 minutes\"* — Forecast trend and projected percentage changes.\n"
        f"- *\"Compare Dharmapuri and Tiruchengode\"* — Side-by-side demand profile comparison.\n"
        f"- *\"Which of these locations has the highest predicted demand?\"* — Area load ranking.\n"
        f"- *\"Why is simulated demand higher in the evening?\"* — Grid diurnal peak analysis and solar offset.\n"
        f"- *\"Explain current grid readings\"* — Live Voltage, Current, Power, Frequency & Energy breakdown.\n"
        f"- *\"Summarize active alerts\"* — Summary of faults, open issues, and resolution guidance.\n"
        f"- *\"Explain ML power forecast\"* — 5-minute Ridge regression forecast, features, and model limitations.\n"
        f"- *\"What is the solar generation status?\"* — PV output, self-consumption %, and grid import/export.\n"
        f"- *\"Give me energy saving recommendations\"* — Peak shaving and power factor conservation strategies.\n"
        f"- *\"What permissions does my role have?\"* — Role privileges and security boundaries.\n\n"
        f"Type a question below to continue."
    )


def process_chat_message(user_message: str, current_user, Session, get_latest_readings, get_all_alerts, get_model_and_metadata) -> dict:
    """
    Main entry point for processing chat queries safely using read-only operations.
    """
    clean_msg = (user_message or '').strip()
    if not clean_msg:
        return {
            'status': 'error',
            'reply': 'Please type a question or select one of the suggested topics.',
            'intent': 'empty',
            'disclaimer': DISCLAIMER_TEXT
        }

    intent = classify_intent(clean_msg)

    # Route intent to dedicated safe formatter
    if intent == 'evening_peak_explanation':
        reply = format_evening_peak_explanation()
    elif intent == 'location_highest':
        reply = format_location_highest_response(clean_msg)
    elif intent == 'location_compare':
        reply = format_location_compare_response(clean_msg)
    elif intent == 'location_forecast':
        reply = format_location_forecast_response(clean_msg)
    elif intent == 'location_demand':
        reply = format_location_demand_response(clean_msg)
    elif intent == 'telemetry_overview':
        readings = get_latest_readings(limit=1)
        reply = format_telemetry_response(readings)
    elif intent == 'voltage_specific':
        readings = get_latest_readings(limit=1)
        reply = format_voltage_response(readings)
    elif intent == 'frequency_specific':
        readings = get_latest_readings(limit=1)
        reply = format_frequency_response(readings)
    elif intent == 'current_specific':
        readings = get_latest_readings(limit=1)
        reply = format_current_response(readings)
    elif intent == 'alerts_summary':
        alerts = get_all_alerts()
        user_role = current_user.role if current_user else 'viewer'
        reply = format_alerts_response(alerts, user_role)
    elif intent == 'ml_forecast':
        readings = get_latest_readings(limit=3)
        reply = format_ml_forecast_response(readings, get_model_and_metadata)
    elif intent == 'renewables_solar':
        readings = get_latest_readings(limit=1)
        reply = format_renewables_response(readings)
    elif intent == 'energy_saving':
        reply = format_energy_saving_response()
    elif intent == 'role_permissions':
        reply = format_role_permissions_response(current_user)
    elif intent == 'greeting_help':
        reply = format_help_response(current_user)
    else:
        # General / fallback with friendly guidance
        reply = (
            f"I understood your query, but here is what I specialize in:\n\n"
            f"1. **Grid Telemetry:** Ask about current voltage, current, active power, or frequency.\n"
            f"2. **Fault Alerts:** Ask for an overview of open alerts or recent threshold violations.\n"
            f"3. **ML Prediction:** Ask about the 5-minute Ridge power forecast and its limitations.\n"
            f"4. **Rooftop Solar:** Ask about simulated PV output and renewable self-consumption.\n"
            f"5. **Energy Efficiency:** Ask for industrial and commercial load-reduction advice.\n\n"
            f"*Try asking: 'Explain the current voltage' or 'Summarize recent alerts'.*"
        )

    return {
        'status': 'success',
        'intent': intent,
        'reply': reply,
        'timestamp': datetime.datetime.utcnow().isoformat() + 'Z',
        'disclaimer': DISCLAIMER_TEXT
    }
