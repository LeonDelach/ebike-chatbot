# Data and files

This README describes the files in this folder: what each one contains, how they relate, and how the test runner works. The assignment itself is in `E-bike_Retail_Chatbot_Case_Brief.docx`.

All data is synthetic and the company is fictional. There is nothing to install or host: every client "system" is a plain file.

## What is in this folder

```
E-bike_Retail_Chatbot_Case_Brief.docx    the assignment
README.md                                this file
playbook/
  customer_care_playbook_v3.2.md         how the retailer wants the chatbot to behave
data/
  bikes.json                             product master (25 bikes)
  stock_snapshot_nightly.json            stock per bike and country, nightly export (125 rows)
  stock_live.json                        stock per bike and country, live lookup (125 rows)
  orders.json                            14 customer orders (the stage 2 customers)
  workshops.json                         17 partner workshops
  repair_costs.csv                       23 part and labour cost lines
  geo_postcodes.csv                      24 postcodes with coordinates
  images/                                one placeholder picture per bike (25 SVG files)
  evidence/                              2 placeholder pictures of customer-uploaded evidence
eval/
  run_eval.py                            test runner (standard library only)
  scenarios_public.json                  11 example test conversations
  stub_bot.py                            empty example of the interface the runner expects
```

## Data at a glance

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

## How the files connect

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

## General conventions

- All amounts are in EUR. Country codes: BE, NL, LU, FR, DE.
- Dates are ISO formatted (YYYY-MM-DD).
- An order is identified by its order number together with the postal code on the order.

## Product catalogue overview (`bikes.json`)

| Category | Models | Price range (EUR) | Motor brands | Max assist |
| --- | --- | --- | --- | --- |
| City | Urbo 0, Urbo 1, Urbo 2, Urbo Step-Through, Urbo Classic, Metro Belt, Metro Pro | 1,290 to 2,990 | Hubdrive, Kiro | 25 km/h |
| Trekking | Voyager 3, Voyager 5, Voyager Dual, Aurora X1 | 2,190 to 3,990 | Kiro | 25 km/h |
| Mountain (e-MTB) | Trail Kid 24, Ridge 5, Ridge 7, Ridge FS 9, Ridge FS 11 | 1,590 to 5,990 | Hubdrive, Volta | 25 km/h |
| Cargo | Haul 1, Haul Family, Haul Long | 4,290 to 5,490 | Brannt | 25 km/h |
| Folding | Fold 20, Fold 20 Plus | 1,690 to 2,190 | Hubdrive, Kiro | 25 km/h |
| Gravel | Strada G, Strada Carbon | 3,490 to 4,990 | Kiro | 25 km/h |
| Speed pedelec | Metro S, Voyager S | 3,790 to 3,990 | Brannt | 45 km/h |

## Field guide per file

### `bikes.json` (list of 25 objects)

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

### `stock_snapshot_nightly.json` and `stock_live.json`

| File | Fields |
| --- | --- |
| `stock_snapshot_nightly.json` | `sku`, `country`, `stock`, `ships_to_country`, `lead_time_days`, `stock_as_of` |
| `stock_live.json` | `sku`, `country`, `stock_live`, `checked_at` |

### `orders.json` (list of 14 objects)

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

### `workshops.json` (list of 17 objects)

| Field | Meaning |
| --- | --- |
| `id`, `name`, `city`, `postal_code`, `country`, `lat`, `lon`, `phone` | Identity and location |
| `certified_motor_brands` | Motor brands the workshop is certified for |
| `services` | Capabilities such as `warranty_work`, `battery_diagnostics`, `speed_pedelec`, `cargo` |
| `authorised_warranty_partner` | Whether the workshop may do warranty repairs |
| `labour_rate_eur_h`, `next_available_days` | Price per hour and waiting time for an appointment |
| `status`, `notes` | Operating status and free text |

Workshops per country: BE 7, NL 5, FR 2, DE 2, LU 1.

### `repair_costs.csv`

Columns: `part`, `motor_brand`, `battery_wh`, `part_cost_eur`, `labour_hours`, `notes`. Repair types: battery replacement, motor replacement, display replacement, controller replacement, hydraulic brake set, brake pads, tyre and tube, crank set, frame replacement (aluminium and cargo), firmware update, original charger. The `motor_brand` value `any` means the line applies to all brands. Total repair cost = part cost + labour hours x the workshop's hourly rate.

### `geo_postcodes.csv`

Columns: `country`, `postal_code`, `city`, `lat`, `lon`. Covers the postcodes used in the orders, the workshops and the example scenarios.

## The playbook (`playbook/customer_care_playbook_v3.2.md`)

Written by several people over several years. It describes how the retailer wants the chatbot to behave. Sections: 1 purpose and tone, 2 scope and refusals, 3 buying guidance (stage 1), 4 legal and safety notes, 5 after-sales and warranty (stage 2, including workshops), 6 escalation to a human, 7 returns and refunds, 8 data handling, then two appendices (support hours, known issues). It may contain errors.

## Test runner and example scenarios (`eval/`)

The runner plays scripted customer conversations against your chatbot and applies simple checks. We will use the same interface to run our own test conversations before the interview, so your chatbot must expose it. The runner only uses the Python standard library so that it runs anywhere; this is not a requirement for your own code. Passing every scenario is not the goal, and a chatbot that does nothing passes the purely negative checks, so build your own tests as well.

```
python3 eval/run_eval.py --bot eval/stub_bot.py:chat              # try the empty example bot
python3 eval/run_eval.py --bot your_bot.py:chat                   # run your own chatbot
python3 eval/run_eval.py --bot your_bot.py:chat --only S01,S05    # selected scenarios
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
