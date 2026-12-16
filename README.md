<div align="center">

# Scan Trigger

**A level-based market scanner for Indian equities, indices and commodities**

Scan Trigger computes range levels for any NSE, BSE or MCX instrument across six timeframes, shows them on a live trading desk, and scans the NIFTY 500 for stocks that have triggered a breakout setup.

![Python](https://img.shields.io/badge/Python_3.12-3776AB?logo=python&logoColor=white)
![NiceGUI](https://img.shields.io/badge/NiceGUI-5898D4)
![pandas](https://img.shields.io/badge/pandas-150458?logo=pandas&logoColor=white)
![Dhan API](https://img.shields.io/badge/Dhan_API_v2-0B5FFF)
![Yahoo Finance](https://img.shields.io/badge/Yahoo_Finance-6001D2?logo=yahoo&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white)
![GitHub Actions](https://img.shields.io/badge/GitHub_Actions-2088FF?logo=githubactions&logoColor=white)

<img src="docs/scanner.jpg" alt="Scanner Pro after a daily scan of the NIFTY 500" width="900">

</div>

---

## Contents

- [Overview](#overview)
- [Features](#features)
- [Architecture](#architecture)
- [Scan pipeline](#scan-pipeline)
- [Screenshots](#screenshots)
- [Technology](#technology)
- [Getting started](#getting-started)
- [Distribution](#distribution)
- [Credits](#credits)

## Overview

Range traders work from levels: where the previous period's range projects support, resistance and targets for the current one. Computing those levels by hand for daily, weekly, monthly, quarterly, half-yearly and yearly periods, then checking 500 stocks against them every morning, takes hours. Scan Trigger does both continuously from live market data and turns the results into a ranked list of setups.

## Features

| Feature | Details |
|---|---|
| **Level desk** | For any instrument, level tables for six timeframes, built from the previous period's range with a Fibonacci-ratio ladder (0.146 to 2.618). The live price is highlighted inside each table, alongside BDP and WDP pivots and the 5- and 10-day average daily range. |
| **Any instrument** | NSE and BSE indices, NSE stocks, index and stock futures, and MCX commodity futures, searched from the Dhan scrip master. |
| **Candlestick chart** | Daily candles with the selected timeframe's level lines overlaid; scroll to zoom, drag to pan. |
| **Scanner Pro (CR / FR)** | Scans the NIFTY 500 for stocks above the Full Range level and flags those that have triggered the Compulsory Range setup, reached CR, or failed. Results are grouped and sorted by distance left to target. |
| **BDP crossed** | Stocks whose period high has crossed the first level above BDP and whose live price holds above the 0.618 level. |
| **SB scanner** | Stocks where BDP and WDP sit in specific bands of the level table, with a confirmation signal from the opening session. |
| **Live refresh** | Auto-refresh from every 5 seconds to hourly; one morning scan is shared across all scanners. |
| **Broker login** | Dhan client ID, PIN and TOTP generate a 24-hour token that the app renews before expiry. Credentials are stored only in a local `config.json`. |

## Architecture

```mermaid
flowchart LR
    subgraph Data["Market data"]
        DHAN["Dhan API v2<br/>history and live price,<br/>NSE, BSE, MCX"]
        YF["Yahoo Finance<br/>fallback for indices and stocks"]
        SM["Dhan scrip master CSV<br/>cached for one day"]
    end

    subgraph Core["levels_desk_app.py"]
        DS["DataSource<br/>history, live quotes,<br/>automatic fallback"]
        INST["Instrument catalogue<br/>indices, stocks, futures, MCX"]
        LV["Level engine<br/>six timeframes, ratio ladder"]
        SCAN["Scanners<br/>Scanner Pro, BDP crossed, SB"]
    end

    subgraph UI["NiceGUI interface"]
        DESK["Level desk<br/>tables, pivots, chart"]
        LIST["Scanner views<br/>ranked setup cards"]
    end

    SM --> INST --> DS
    DHAN --> DS
    YF --> DS
    DS --> LV
    LV --> DESK
    LV --> SCAN --> LIST
    LIST -- "open a stock" --> DESK
```

## Scan pipeline

```mermaid
flowchart TD
    A["Scan now"] --> B["Load the NIFTY 500 list"]
    B --> C["Fetch daily history for every symbol"]
    C --> D["Apply live quotes to the latest bar"]
    D --> E["Compute levels for the chosen timeframe"]
    E --> F{"Classify each stock"}
    F --> G["CR triggered"]
    F --> H["Above FR only"]
    F --> I["CR reached"]
    F --> J["CR failed"]
    G --> K["Sort by percent left to CR<br/>and render cards"]
    H --> K
    I --> K
    J --> K
    K -. "refreshes on the desk timer" .-> D
```

## Screenshots

<table>
<tr>
<td width="50%"><img src="docs/desk.jpg" alt="Level desk for NIFTY 50"><br><sub><b>Level desk</b>: instrument search, pivots, ranges and chart</sub></td>
<td width="50%"><img src="docs/levels.jpg" alt="Level tables by timeframe"><br><sub><b>Level tables</b>: daily, weekly, monthly and quarterly levels with the live price highlighted</sub></td>
</tr>
<tr>
<td><img src="docs/scanner.jpg" alt="Scanner Pro results"><br><sub><b>Scanner Pro</b>: 497 stocks scanned, setups grouped and ranked</sub></td>
<td><img src="docs/lock.jpg" alt="Lock screen"><br><sub><b>Controlled desk</b>: passcode lock screen</sub></td>
</tr>
</table>

<sub>Screenshots taken from a local run on Yahoo Finance data, 16 December 2026.</sub>

## Technology

| Layer | Choice |
|---|---|
| Language | Python 3.12 |
| Interface | NiceGUI (browser or native window through pywebview) |
| Data | pandas, requests; Dhan API v2 with Yahoo Finance fallback |
| Authentication to broker | TOTP via pyotp, auto-renewed 24-hour token |
| Desktop packaging | `nicegui-pack` (PyInstaller) for Windows and macOS |
| Web hosting | Docker on Render |
| Automation | GitHub Actions builds the Windows executable |

## Getting started

```bash
git clone https://github.com/KaavyaGala546/AlgoTrader-ScannerPRO.git
cd AlgoTrader-ScannerPRO
python -m venv venv && source venv/bin/activate     # Windows: venv\Scripts\activate
pip install -r requirements.txt

python levels_desk_app.py            # browser UI on http://localhost:8765
python levels_desk_app.py --native   # desktop window
python levels_desk_app.py --check    # instrument counts and a test fetch, no UI
```

Without Dhan credentials the app runs on Yahoo Finance for indices and stocks. MCX commodities need a Dhan account: use **Login** in the app to add a client ID and TOTP secret.

## Distribution

| Target | How |
|---|---|
| Windows | GitHub Actions runs `nicegui-pack` and publishes `ScanTrigger-Client.exe` as a build artifact |
| macOS | `./build_mac.sh` produces `dist/ScanTrigger.app` |
| Web | `render.yaml` deploys a Docker service from the `web` branch |

## Credits

Developed by Kaavya Gala and Vishal Gala.
