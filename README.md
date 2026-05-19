# EV Charging Station Health Diagnostics

**Multi-agent system that diagnoses why an EV charging station's reliability score is declining.**

## The Problem

EV charging station operators see a station's reliability (CHX) score drop but have no fast way to determine *why*. The CHX score is a composite of 5 weighted components — retry rates, success rates by connector type, detected downtime, and inferred downtime. A score drop could stem from hardware faults, software issues, low traffic amplifying noise, or external factors like weather. Today, diagnosing this requires an engineer to manually query multiple data sources, cross-reference timestamps, and reason about statistical effects — a process that takes hours and is error-prone.

## The Solution

A three-phase diagnostic pipeline that combines **mathematical decomposition** with **multi-agent investigation** to produce a grounded root-cause diagnosis in ~15 seconds.

---

## Architecture

### Phase 1: CHX Score Decomposition 

The key architectural insight: **use math where math suffices**. Before dispatching any agents, we mathematically decompose the CHX score into its 5 weighted components for the "before" and "after" periods:

```
CHX = (
    (1 - retry_pct)              × 0.10   ← Retry
  + ccs_nacs_success_pct          × 0.30*  ← CCS/NACS Success
  + cha_success_pct               × 0.10*  ← CHAdeMO Success
  + (1 - det_downtime/open_secs)  × 0.25   ← Detected Downtime
  + (1 - inf_downtime/open_secs)  × 0.25   ← Inferred Downtime
) × 100

* Weights shift to 0.40/0.00 when no CHAdeMO activity exists

Early-exit rules force CHX = 0 when:
  - open_secs = 0 (charger not open)
  - No successful sessions but failed sessions exist
  - No session activity and downtime share > 10%
```

This decomposition tells us **exactly** which component(s) dropped and by how many points — before any LLM is involved. For example: "detected_downtime dropped from 22.3 to 14.1 points (-8.2), while retry stayed flat at 9.4 → downtime is the primary mathematical driver."

**Why this matters architecturally**: It prevents the LLM from hallucinating root causes. The math is the ground truth; agents investigate *why* a component changed, not *whether* it changed.

### Phase 2: Parallel Agent Dispatch

**Seven** specialist investigators run concurrently via `ThreadPoolExecutor`, each receiving the CHX decomposition and station context (`[StationDiagnostician._agents](agents/orchestrator.py)`):

```mermaid
flowchart LR
    D["CHX Decomposition\n(math, no LLM)"]

    subgraph agents["Parallel agents"]
        direction TB
        F["Fault & Downtime"]
        SQ["Session Quality"]
        TU["Traffic & Utilization"]
        WC["Weather Correlation"]
        PD["Pricing & Demand"]
        LN["Local News & Events"]
        WA["Weekly Anomaly Detection"]
    end

    D --> F & SQ & TU & WC & PD & LN & WA
    F --> S["Synthesizer\n(LLM)"]
    SQ --> S
    TU --> S
    WC --> S
    PD --> S
    LN --> S
    WA --> S
    S --> R["Diagnosis +\nconfidence +\nrecommendations"]
```



**Plain-text view:** decomposition fans out to *Fault & Downtime*, *Session Quality*, *Traffic & Utilization*, *Weather Correlation*, *Pricing & Demand*, *Local News & Events*, and *Weekly Anomaly Detection*; all converge on the synthesizer.

**Example decomposition** shared with every agent (before synthesis):

```
retry:               9.4 → 9.4
ccs_nacs_success:    28.1 → 25.3   ← −2.8 pts (session bucket)
cha_success:         0.0 → 0.0
detected_downtime:   22.3 → 14.1   ← −8.2 pts ★ (downtime bucket)
inferred_downtime:   23.8 → 22.0   ← −1.8 pts

When downtime dominates, Fault & Downtime findings drive synthesis more than Session Quality;
traffic explains low-session amplification; weather/news/pricing/anomalies add date-aligned hypotheses.
```

### Phase 3: Weighted Synthesis

The synthesizer receives:

1. The **mathematical decomposition** (ground truth)
2. All **agent findings** with severity labels
3. Each agent's **component mapping** (which CHX components it investigates)

It weights findings by their relevance to the components that actually dropped. If `detected_downtime` dropped 8.2 points but retry dropped 0 points, Fault & Downtime findings carry substantially more synthesis weight than Session Quality findings — regardless of headline severity labels. External/context agents contribute when they anchor dates but do not outweigh large component deltas unless aligned with telemetry.

Registry (see `agents/orchestrator.py` → `AGENT_COMPONENT_MAP`): Fault & Session declare direct CHX components; Traffic / Weather / News / Pricing / Weekly Anomaly are indirect or narrative (`[]` maps to relevance via synthesis prompts and finding text).

---

## Agent Design

### Agent Protocol

SQL-heavy investigators inherit `BaseAgent` with the standard LLM-assisted pattern:

```python
class BaseAgent(ABC):
    @abstractmethod
    def name(self) -> str: ...
    @abstractmethod
    def system_prompt(self) -> str: ...
    @abstractmethod
    def interpret_prompt_template(self) -> str: ...

    def investigate(self, ctx: InvestigationContext) -> AgentResult:
        # Phase 1: LLM generates investigation SQL queries
        # Phase 2: Execute each query with self-correction retry
        # Phase 3: LLM interprets results into structured findings
```

Agents that rely on DuckDB follow **two LLM calls** when using the generic loop: **plan** (generate SQL) and **interpret** (produce structured findings). SQL execution supports **self-correction**: failed queries retry once with the error text. Hybrid agents (**Weekly Anomaly**, **Local News**) fetch data deterministically then use a **single interpretation LLM** pass over aggregated tables/text.

### Specialist Agents


| Agent                        | CHX linkage                                                           | Focus                                                                            |
| ---------------------------- | --------------------------------------------------------------------- | -------------------------------------------------------------------------------- |
| **Fault & Downtime**         | Direct: `detected_downtime`, `inferred_downtime` (50% combined)       | Fault trends, downtime breakdown, charger isolation (`buckets`).                 |
| **Session Quality**          | Direct: `retry`, `ccs_nacs_success`, `cha_success` (remaining weight) | Success/retry trends, connector mix, short sessions.                             |
| **Traffic & Utilization**    | Indirect (statistical amplification)                                  | Volume, utilization shifts, peers — fewer sessions ⇒ noisier rates.              |
| **Weather Correlation**      | External / temporal                                                   | Open-Meteo + overlaid station CHX.                                               |
| **Pricing & Demand**         | Indirect (via demand / mix shifts)                                    | `pricing` ↔ `metadata` joins only; tariff stability vs CHX drift.                |
| **Local News & Events**      | External narrative                                                    | RSS headlines aligned to metro + CHX by date.                                    |
| **Weekly Anomaly Detection** | Time-series anomalies                                                 | ISO-week CHX (IQR + week-over-week), LLM narrates flagged weeks + ops snapshots. |


### Why this split?

- **Telemetry-first:** Fault & Session map 1:1 to CHX sub-scores operators own.
- **Context:** Traffic, Weather, Pricing, News explain amplification and **calendar-aligned** hypotheses (outages, cold snaps, rate changes).
- **When** not only **why:** Weekly Anomaly localizes dips to specific ISO weeks before other agents deepen the mechanics.

---

## Key Design Decisions


| Decision                                                 | Alternative                           | Rationale                                                                                                                                                                              |
| -------------------------------------------------------- | ------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Math-first decomposition**                             | LLM guesses which component dropped   | LLMs hallucinate numeric reasoning. The CHX formula is deterministic — math gives exact answers. LLM should explain *why*, not *what*.                                                 |
| **ThreadPoolExecutor parallelism**                       | asyncio                               | Agents make blocking HTTP calls to OpenAI. Threads are simpler and equally effective for I/O-bound work. No async/await complexity.                                                    |
| **Plan + interpret** (mostly 2 LLM calls for SQL agents) | One mega-call for SQL + prose         | Separation prevents SQL errors from polluting the analysis. Hybrid agents use one interpretation call after deterministic prep.                                                        |
| **Agent protocol via ABC**                               | Duck typing / plain functions         | Type safety, IDE support, explicit contract. New agents can be added by subclassing.                                                                                                   |
| **SQL self-correction retry**                            | Fail fast                             | LLMs occasionally generate bad DuckDB SQL. One retry with the error message fixes ~80% of failures. More retries have diminishing returns.                                             |
| **Open-Meteo for weather**                               | NOAA API, WeatherAPI, Visual Crossing | Free, no API key, reliable, good historical coverage. Trade-off: ~5-day lag on recent data.                                                                                            |
| **Component-weighted synthesis**                         | Equal-weight synthesis                | A 10-point drop in detected_downtime is 4x more significant than a 2.5-point drop in retry. Weighting prevents the synthesizer from over-indexing on dramatic but low-impact findings. |
| **Early-exit tracking**                                  | Ignore zero-CHX days                  | Early-exit rules can crater station averages. A station with 20% charger-days at CHX=0 due to early exits has a fundamentally different problem than one with consistently low scores. |


## Failure Modes


| Failure                               | Behavior                                                             | Recovery                                                                                                                       |
| ------------------------------------- | -------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| **Weather API down**                  | Weather agent returns graceful "data unavailable" finding            | Other agents still run; synthesis notes weather was not fully assessed                                                         |
| **Station not in DB**                 | Decomposer returns empty; agents return no-data findings             | Honest "station not found" diagnosis                                                                                           |
| **LLM generates bad SQL**             | Agent retries once with error context; if retry fails, reports error | Synthesis works with partial data from successful agents                                                                       |
| **Agent times out** (>120s)           | ThreadPool catches TimeoutError                                      | Other agents' results still synthesized                                                                                        |
| **All agents find nothing**           | Synthesizer reports "no clear root cause" with low confidence        | Honest about limitations                                                                                                       |
| **CHX decomposition shows no change** | Agents still investigate; synthesis notes score was stable           | Prevents false alarm if the "drop" was noise                                                                                   |
| **Conflicting agent findings**        | Synthesizer uses math decomposition as tiebreaker                    | E.g., if Session Quality says "failures up" but decomposition shows `ccs_nacs_success` stable → that narrative is downweighted |


---

## Data Model

### Views (DuckDB)


| View            | Grain                             | Key Columns                                                                                                                                   |
| --------------- | --------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------- |
| `buckets`       | charger_id × network × date       | Session counts (CCS/NACS/CHAdeMO × success/fail), retry counts, downtime (detected/inferred × plug1/plug2), fault_count, open_secs, chx_score |
| `metadata`      | station × charger_id × network    | Location (lat/lon/city/state/zip), ports, connectors (CCS/NACS/CHAdeMO counts), power, network hierarchy                                      |
| `pricing`       | network × charger_id × date range | wavg_price, pricing_model, customer_type, hourly prices                                                                                       |
| `network_types` | friendly_name                     | network_type (Automaker, CPO, Utility, etc.)                                                                                                  |
| `msa`           | zip × state                       | MSA name, rank (top 30 US metros)                                                                                                             |
| `amenities`     | station_id × vertical             | convenience, restaurants, supermarket                                                                                                         |


### Join Rules

- `buckets` ↔ `metadata`: `metadata.charger_id = buckets.charger_id AND metadata.md_network = buckets.network`
- `metadata` ↔ `pricing`: `metadata.charger_id = pricing.charger_id AND metadata.md_network = pricing.network`
- Never join `pricing` directly to `buckets`

---

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

### Reviewer setup (clone from GitHub)

CSV data and the DuckDB database are **not** in the repo (see `.gitignore`). After cloning, run:

```bash
python generate_demo_data.py   # creates synthetic demo CSVs locally
python setup_database.py       # builds DuckDB from those CSVs
cp .env.example .env           # add your OPENAI_API_KEY
streamlit run app.py
```

Demo stations **1001–1010** are pre-built with deliberate CHX drop scenarios (hardware fault, connector degradation, low-traffic noise, weather correlation, and a healthy control). Try diagnosing station **1001** first.

**Never commit:** `.env` (contains your API key). Only `.env.example` is safe to share.

## Modes

### Diagnose (default)

Enter a station ID → CHX decomposition → **seven** parallel investigators → unified diagnosis with component chart, severity-ranked findings, and actionable recommendations.

### Chat

Ad-hoc text-to-SQL assistant for infrastructure, utilization, pricing, amenities, and nearest-station queries.

## Tech Stack


| Layer       | Technology         | Why                                       |
| ----------- | ------------------ | ----------------------------------------- |
| Language    | Python             | Data ecosystem, OpenAI SDK                |
| LLM         | OpenAI GPT-4o      | Best SQL generation + reasoning           |
| DB          | DuckDB on Parquet  | Analytical queries, zero-config, columnar |
| UI          | Streamlit          | Rapid prototyping, built-in charts        |
| Charts      | Plotly             | Interactive, waterfall charts             |
| Weather     | Open-Meteo API     | Free, no key, historical data             |
| Parallelism | ThreadPoolExecutor | Simple, effective for I/O-bound LLM calls |


