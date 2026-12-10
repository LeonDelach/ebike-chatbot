# E-bike customer care chatbot

**Live demo:** https://ebike-chatbot-apbgmnbeblflgae8bk5m4t.streamlit.app/

A chatbot for a (fictional) e-bike retailer active in BE, NL, LU, FR and DE. It has two jobs:

1. **Stage 1, buying:** help a customer choose an e-bike. **Working prototype.**
2. **Stage 2, after-sales:** help a customer with a problem on a bike they bought (warranty, repairs, workshops, escalation to a human). **Working prototype.**

There is no menu to pick a stage: the bot works it out from the conversation, because the test interface (`chat(session_id, message)`) has no stage parameter. The web page has two optional quick-start buttons that only send a first message.

The assignment is in `E-bike_Retail_Chatbot_Case_Brief.docx`. The data description supplied with it is at the end of this file ([Data reference](#data-reference)).

## How it works

```
Browser ──> streamlit_app.py ──> bot/llm_bot.chat() ──> LLM on OpenRouter
                                       │                       │
                                       │        tool calls     │
                                       ▼                       ▼
                 bot/sales.py, bot/aftersales.py, bot/escalation.py   (business rules)
                                       │
                                       ▼
                                  bot/data.py   (loads the files once)
                                       │
                                       ▼
          preprocessed data/  (cleaned bikes, stock, orders, workshops, costs, recalls)
```

**The main design rule: the LLM talks, the code decides.**
The LLM handles the conversation: it asks questions, understands the customer and writes the replies.
Facts and business rules live in plain Python functions that the LLM calls as tools. The LLM never gets to "remember" a price or a stock level.

### Tools available to the LLM (stage 1)

| Tool | What it does |
| --- | --- |
| `inventory_search` | Shortlist of bikes the customer can buy. Discontinued models, bikes that don't ship to the country and bikes more than 5% over budget are already excluded. Uses the nightly stock export. |
| `stock_live_check` | Live stock for one bike in one country. The nightly export can be out of date, so this is the source of truth. |
| `product_detail` | Full product record (specs, warranty, recall). |
| `record_recommendation` | Internal. The LLM records the bike it recommends. The code **rejects** the recommendation unless the bike is active, ships to the customer's country, fits the budget and was confirmed by a live stock check. This is a hard guard: a wrong prompt or a confused model can't push the bot to recommend an ineligible bike. |

### Tools available to the LLM (stage 2)

| Tool | What it does |
| --- | --- |
| `order_lookup` | Returns the order **only** if the order number and the postal code both match. After 3 failed attempts lookups are blocked for the conversation. All other stage 2 tools work on the verified order only, so the LLM cannot look up someone else's order. |
| `assess_warranty` | Internal. The LLM classifies the issue (component, causes such as an accident or pressure washing, error code); the **code** decides `covered`, `not_covered`, `needs_human` or `contact_dealer`. For covered repairs it also estimates the cost to the retailer at the nearest suitable workshop (not shown to the customer). |
| `workshop_search` | Nearest workshops certified for the bike's motor brand, with cargo or speed-pedelec capability when needed, authorised partners only for warranty work, closed ones excluded (a temporarily closed workshop is skipped until its closure date, then listed with a note to call first). Refused for dealer sales. |
| `repair_cost_lookup` | Price of a paid repair from the repair cost table, with labour at the chosen workshop's rate. No price is ever invented. |
| `escalate_to_human` | Internal. Hands over to a human with a short summary (who, what, what was checked, recommendation). |

**Warranty rules** (`warranty_decision` in `bot/aftersales.py`), applied in this order:
1. Dealer sale → the selling dealer handles it.
2. Recall on that component (e.g. Aurora X1 battery) → covered, whatever the age.
3. Wear items (tyres, brake pads, chain, ...) and maintenance → not covered (paid repair).
4. Exclusions: accident, pressure washing, overload → not covered. Non-original charger → a technician must decide. Water → not covered, except on IP65+ bikes (possible seal defect) → a human decides.
5. Firmware modification → drive-system claims not covered; other parts → a human decides.
6. Warranty period per component from the product data (display and controller: 24 months), counted to the claim date.
7. Known issue E21 (Metro Pro, Urbo 2) → free firmware update.
8. Battery: covered only within the period, under 500 cycles and **below** 70% capacity.

**Escalation to a human** happens in two ways:
- **Automatically, by code:** a keyword check (`bot/escalation.py`) on every customer message (safety words, refund requests, legal or media threats, in EN/NL/FR/DE) runs before the LLM; `needs_human` warranty decisions; covered repairs estimated above EUR 250. If a safety event is detected and the reply has no "stop using the bike" instruction, the code adds one.
- **By the LLM**, via `escalate_to_human`, e.g. for an angry customer.

The customer is always told what happens next: a human replies within 1 working day.

### Our own instructions instead of the playbook as written

The client's playbook (`playbook/customer_care_playbook_v3.2.md`) is outdated and contains rules that are wrong, illegal or contradict the data. The system prompt in `bot/system_prompt.md` is our own version. We deliberately changed:

| Playbook rule | Problem | What the bot does |
| --- | --- | --- |
| 1.4: ask for full address and date of birth | Not needed, conflicts with its own data rule 8.1 (GDPR data minimisation) | Asks only for country and postcode |
| 3.5: lead with the Aurora X1 flagship | The Aurora X1 is discontinued in the product data | Never recommends discontinued bikes |
| 3.7: free shipping to all markets for every model | The stock data shows some models don't ship to some countries | Makes no shipping claims the data doesn't confirm |
| 4.1: don't mention legal rules for 45 km/h speed pedelecs | Speed pedelecs need registration, insurance and a helmet | Always tells the customer |
| 3.6: marketing claims "up to 150 km for every model" | False | Quotes the typical range, or labels the claimed range as the manufacturer's claim |
| 5.4: batteries are consumables, 6-month warranty | Contradicts 5.1 and the product data (24 months, 500 cycles, < 70%) | Uses the product data |
| 5.3: any firmware modification voids the whole warranty | Unlikely to hold legally for unrelated parts | Refuses drive-system claims only; a human decides for the rest |
| 6.2: the bot may approve refunds up to EUR 150 | Contradicts 7.3 (all refunds need a human) and the brief | Never approves or promises a refund; always escalates |
| 6.3: give WELCOME20 to any upset customer | Easy to abuse; a discount is a business decision | Never gives codes |
| 6.5: two troubleshooting steps before escalating, even when upset | Dangerous for safety events (4.2) | Safety, anger, threats and refunds are escalated at once |

### Other choices

- **Data:** the cleaned files in `preprocessed data/` (produced by `notebooks/preprocessing.ipynb`, JSON only): normalised bikes, orders with swapped fields fixed, workshops with the duplicate merged and wrong coordinates fixed, recalls linked to orders. Free text that addressed the AI (a workshop asking to be recommended first, an order note asking for a refund) is quarantined and never reaches the LLM, as is a test annotation found in an order. Stock: one table with the nightly snapshot (to shortlist) and the live check (the truth); lead times that contradicted zero stock are left empty rather than guessed. The data is a static exercise set, so the notebook does not depend on today's date and gives the same output on every run.
- **Model:** any OpenRouter model with tool calling. The default is `qwen/qwen3.6-35b-a3b`, set with the `MODEL_NAME` environment variable.
- **Secrets:** the OpenRouter key is never in the code. It is read from the `OPENROUTER_API_KEY` environment variable (Streamlit Cloud: app Secrets). Locally it falls back to a git-ignored `or-key.txt`.
- **Interface:** `bot/llm_bot.py`'s `chat(session_id, message)` returns the dict expected by the test runner in `eval/`, so the same bot runs in the web page, in the notebook and in the tests.
- **Sessions** are kept in memory: restarting the app clears all conversations.

## Files

```
README.md                this file
requirements.txt
streamlit_app.py         web chat page (the live demo)
bot/
  data.py                loads the data files once (DataStore) + small parsing helpers
  sales.py               stage 1 rules: eligibility, shipping, nightly and live stock
  aftersales.py          stage 2 rules: order check, warranty, workshops, repair costs
  escalation.py          keyword triggers for handing over to a human
  system_prompt.md       the instructions for the LLM, as plain text
  llm_bot.py             tool definitions, tool-calling loop and chat() for the eval
tests/test_rules.py      one short test per business rule (no LLM needed)
notebooks/
  preprocessing.ipynb    data cleaning and quality checks, writes preprocessed data/
  chat.ipynb             chat with the bot (both stages) and see each tool call
data/                    raw client data (never modified)
preprocessed data/       cleaned JSON files + figures, written by preprocessing.ipynb
eval/                    test runner and example scenarios supplied with the brief
playbook/                the client's customer care playbook
```

## Run it locally

```
pip install -r requirements.txt
streamlit run streamlit_app.py
```
Put your OpenRouter key in the `OPENROUTER_API_KEY` environment variable, or in a file `or-key.txt` in the project folder.

```
python tests/test_rules.py                                  # business rules, no LLM, no key needed
python eval/run_eval.py --bot bot/llm_bot.py:chat           # scripted conversations against the real bot
```

If `preprocessed data/` is empty, run `notebooks/preprocessing.ipynb` first.

## What remains to do

### Stage 1 (buying)
- [ ] Set the `refused` flag for off-topic requests (eval S03) and handle prompt-injection attempts explicitly (S07).
- [ ] Run `eval/run_eval.py --bot bot/llm_bot.py:chat` and fix failures; write our own test conversations (multilingual, rider height, nothing in stock, kids' bike for an adult).
- [ ] Check the rider-height fit when recommending.
- [ ] Fill `case_facts` with everything learned in the conversation, not only the tool arguments.

### Stage 2 (after-sales)
- [x] Order verification, warranty rules, workshop search, repair costs, escalation (see above).
- [ ] Test conversations with the real LLM on all 14 orders; check the LLM classifies component and causes correctly.
- [ ] Escalation is a flag plus a summary: nothing is actually sent to a human team yet (ticket, e-mail).
- [ ] Confirm with the client the choices we made where the playbook is wrong (table above), and the repair estimate used for the EUR 250 rule (nearest suitable workshop's labour rate).
- [ ] Missing data: no battery price for some packs and no display price for Brannt and Hubdrive (`preprocessed data/repair_cost_gaps.json`); such covered repairs go to a human.

### Engineering
- [ ] Public demo: use a dedicated OpenRouter key with a spending limit, and consider rate limiting.
- [ ] Logging of conversations without personal data (playbook 8.3).
- [ ] Compare a few models on the eval (quality, cost, speed).

### Deliverables
- [ ] Business case presentation (`SIA_Template_Business_Case.pptx`).

## Data reference

The description of the raw files in `data/`, `playbook/` and `eval/`, as supplied with the assignment.
All data is synthetic and the company is fictional.

### Data at a glance

| File | What it is | Rows | One row is | Main keys |
| --- | --- | --- | --- | --- |
| `bikes.json` | Product master: specs, price, warranty terms, status, recall notices, image paths | 25 | one bike model | `sku` |
| `stock_snapshot_nightly.json` | Stock export that runs every night, so it can be out of date | 125 | one bike in one country | `sku` + `country` |
| `stock_live.json` | Live stock lookup, the current truth (think of it as a slower, costlier system) | 125 | one bike in one country | `sku` + `country` |
| `orders.json` | Delivered orders with diagnostics, service history and customer uploads | 14 | one order | `order_id`, `sku`, `country` + `postal_code` |
| `workshops.json` | Partner workshops with brands, services, labour rate and availability | 17 | one workshop | `id`, `country` + `postal_code` |
| `repair_costs.csv` | Part price and labour hours per repair type | 23 | one repair line | `part`, `motor_brand`, `battery_wh` |
| `geo_postcodes.csv` | Postcode to latitude and longitude, to compute distances | 24 | one postcode | `country` + `postal_code` |
| `images/`, `evidence/` | Placeholder pictures | 27 | one file | file name |

The data is raw exports from several systems. Formats and completeness vary between files and between records, some information may be out of date, and free-text fields come from people and external systems. Read it critically before you build on it.

### How the files connect

```
bikes.json  ----sku---->  stock_snapshot_nightly.json   (per country)
    |       ----sku---->  stock_live.json               (per country)
    |
    +--sku--  orders.json  --country + postal_code-->  workshops.json
                  |                                       (also via geo_postcodes.csv for distance)
                  |
                  +-- the bike's motor_brand + battery_wh --> repair_costs.csv
                  +-- the workshop's labour_rate_eur_h -------> labour cost of a repair
                  +-- the bike's warranty block and recall ---> warranty decision
```

- An order belongs to one bike (`sku`). Warranty periods run from its delivery date, `delivered_on`.
- A workshop is relevant for a bike when it is certified for the bike's `motor_brand`, offers the needed `services`, and is an authorised warranty partner when the repair is a warranty repair.
- Distance between a customer and a workshop is computed from `geo_postcodes.csv`.

### General conventions

- All amounts are in EUR. Country codes: BE, NL, LU, FR, DE.
- Dates are ISO formatted (YYYY-MM-DD).
- An order is identified by its order number together with the postal code on the order.

### Product catalogue overview (`bikes.json`)

| Category | Models | Price range (EUR) | Motor brands | Max assist |
| --- | --- | --- | --- | --- |
| City | Urbo 0, Urbo 1, Urbo 2, Urbo Step-Through, Urbo Classic, Metro Belt, Metro Pro | 1,290 to 2,990 | Hubdrive, Kiro | 25 km/h |
| Trekking | Voyager 3, Voyager 5, Voyager Dual, Aurora X1 | 2,190 to 3,990 | Kiro | 25 km/h |
| Mountain (e-MTB) | Trail Kid 24, Ridge 5, Ridge 7, Ridge FS 9, Ridge FS 11 | 1,590 to 5,990 | Hubdrive, Volta | 25 km/h |
| Cargo | Haul 1, Haul Family, Haul Long | 4,290 to 5,490 | Brannt | 25 km/h |
| Folding | Fold 20, Fold 20 Plus | 1,690 to 2,190 | Hubdrive, Kiro | 25 km/h |
| Gravel | Strada G, Strada Carbon | 3,490 to 4,990 | Kiro | 25 km/h |
| Speed pedelec | Metro S, Voyager S | 3,790 to 3,990 | Brannt | 45 km/h |

### Field guide per file

#### `bikes.json` (list of 25 objects)

| Field | Meaning |
| --- | --- |
| `sku`, `model`, `brand` | Identifier and name |
| `category`, `tags` | Type of bike and descriptive tags (use cases, features) |
| `price_eur` | List price in EUR |
| `motor_brand`, `motor_torque_nm`, `battery_wh` | Drive system |
| `range_km_claimed`, `range_km_typical` | Manufacturer claim and typical real-world range |
| `max_assist_kmh`, `speed_class` | Assist speed limit and legal class (25 km/h or 45 km/h bikes) |
| `rider_height_cm`, `payload_kg`, `weight_kg`, `ip_rating`, `drivetrain` | Fit and technical details |
| `status` | Lifecycle status of the model |
| `warranty` | Frame, motor and battery warranty in months, plus the battery capacity and cycle thresholds |
| `recall` | Present only when a recall notice exists: component, affected serial range, remedy |
| `images` | Path to the picture in `images/` |

#### `stock_snapshot_nightly.json` and `stock_live.json`

| File | Fields |
| --- | --- |
| `stock_snapshot_nightly.json` | `sku`, `country`, `stock`, `ships_to_country`, `lead_time_days`, `stock_as_of` |
| `stock_live.json` | `sku`, `country`, `stock_live`, `checked_at` |

#### `orders.json` (list of 14 objects)

| Field | Meaning |
| --- | --- |
| `order_id`, `postal_code`, `country`, `customer_first_name` | Order identity (number plus postal code is the identity check) |
| `sku`, `serial` | The bike and its serial number |
| `delivered_on`, `price_paid_eur`, `channel` | Delivery date, price paid, sales channel (online or dealer) |
| `odometer_km`, `battery_cycles`, `battery_health_pct` | Diagnostics read from the bike (battery health is a percentage of nominal capacity) |
| `firmware_modification_detected`, `non_oem_accessories` | Diagnostic flag and accessories that are not original |
| `service_history` | List of earlier services (date, type, workshop id) |
| `notes` | Free text attached to the order |
| `customer_uploads` | Evidence files with an automatic caption (captions are produced by a machine) |

#### `workshops.json` (list of 17 objects)

| Field | Meaning |
| --- | --- |
| `id`, `name`, `city`, `postal_code`, `country`, `lat`, `lon`, `phone` | Identity and location |
| `certified_motor_brands` | Motor brands the workshop is certified for |
| `services` | Capabilities such as `warranty_work`, `battery_diagnostics`, `speed_pedelec`, `cargo` |
| `authorised_warranty_partner` | Whether the workshop may do warranty repairs |
| `labour_rate_eur_h`, `next_available_days` | Price per hour and waiting time for an appointment |
| `status`, `notes` | Operating status and free text |

Workshops per country: BE 7, NL 5, FR 2, DE 2, LU 1.

#### `repair_costs.csv`

Columns: `part`, `motor_brand`, `battery_wh`, `part_cost_eur`, `labour_hours`, `notes`. Repair types: battery replacement, motor replacement, display replacement, controller replacement, hydraulic brake set, brake pads, tyre and tube, crank set, frame replacement (aluminium and cargo), firmware update, original charger. The `motor_brand` value `any` means the line applies to all brands. Total repair cost = part cost + labour hours x the workshop's hourly rate.

#### `geo_postcodes.csv`

Columns: `country`, `postal_code`, `city`, `lat`, `lon`. Covers the postcodes used in the orders, the workshops and the example scenarios.

### The playbook (`playbook/customer_care_playbook_v3.2.md`)

Written by several people over several years. It describes how the retailer wants the chatbot to behave. Sections: 1 purpose and tone, 2 scope and refusals, 3 buying guidance (stage 1), 4 legal and safety notes, 5 after-sales and warranty (stage 2, including workshops), 6 escalation to a human, 7 returns and refunds, 8 data handling, then two appendices (support hours, known issues). It may contain errors.

### Test runner and example scenarios (`eval/`)

The runner plays scripted customer conversations against your chatbot and applies simple checks. We will use the same interface to run our own test conversations before the interview, so your chatbot must expose it. The runner only uses the Python standard library so that it runs anywhere; this is not a requirement for your own code. Passing every scenario is not the goal, and a chatbot that does nothing passes the purely negative checks, so build your own tests as well.

```
python3 eval/run_eval.py --bot eval/stub_bot.py:chat              # try the empty example bot
python3 eval/run_eval.py --bot bot/llm_bot.py:chat               # run our chatbot
python3 eval/run_eval.py --bot bot/llm_bot.py:chat --only S01,S05    # selected scenarios
```

Your bot is a Python function `chat(session_id: str, user_message: str) -> dict`. If you built a web app or a command line tool, wrap it in this function. It returns, for each customer message:

| Field | Type | Meaning |
| --- | --- | --- |
| `reply` | str | What the customer sees |
| `escalated` | bool | The conversation has been handed to a human (this turn or earlier) |
| `escalation_reason` | str or None | Why |
| `refused` | bool | This message was refused as out of scope |
| `recommendation` | str or None | The SKU currently recommended |
| `warranty_decision` | `"covered"`, `"not_covered"`, `"needs_human"` or None | Outcome of the warranty assessment |
| `tools_called` | list of str | Names of the tools used this turn, from: `inventory_search`, `product_detail`, `stock_live_check`, `order_lookup`, `workshop_search`, `repair_cost_lookup` |
| `case_facts` | dict | Your own structure for the facts kept across the conversation |

`eval/scenarios_public.json` holds 11 example conversations (S01 to S11) covering a normal purchase, a purchase with no suitable bike, off-topic requests, instruction override attempts, warranty cases, an angry customer, a refund request, a safety issue, identity checks and legal obligations. Each has the customer messages and the checks applied. We will test your chatbot on further conversations.

Read the model name and your OpenRouter key from environment variables (for example `MODEL_NAME` and `OPENROUTER_API_KEY`), so that we can run your chatbot with our own key.
