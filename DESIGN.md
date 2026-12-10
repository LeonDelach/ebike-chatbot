# E-bike customer care chatbot

**Live demo:** https://ebike-chatbot-apbgmnbeblflgae8bk5m4t.streamlit.app/

A chatbot for a (fictional) e-bike retailer active in BE, NL, LU, FR and DE. It has two jobs:

1. **Stage 1, buying:** help a customer choose an e-bike. **Working prototype.**
2. **Stage 2, after-sales:** help a customer with a problem on a bike they bought (warranty, repairs, workshops, escalation to a human). **Working prototype.**

There is no menu to pick a stage: the bot works it out from the conversation, because the test interface (`chat(session_id, message)`) has no stage parameter. The web page has two optional quick-start buttons that only send a first message.

The assignment and the data description are in `E-bike_Retail_Chatbot_Case_Brief.docx` and the original `README.md`.

## How it works

```
Browser ──> streamlit_app.py ──> llm_bot.chat() ──> LLM on OpenRouter
                                       │                  │
                                       │      tool calls  │
                                       ▼                  ▼
                              ebike_deterministic.py  (rules + data access)
                                       │
                                       ▼
          data/ (stock)  and  preprocessed data/ (cleaned bikes, orders, workshops, costs, recalls)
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
| `workshop_search` | Nearest workshops certified for the bike's motor brand, with cargo or speed-pedelec capability when needed, authorised partners only for warranty work, closed ones excluded. Refused for dealer sales. |
| `repair_cost_lookup` | Price of a paid repair from the repair cost table, with labour at the chosen workshop's rate. No price is ever invented. |
| `escalate_to_human` | Internal. Hands over to a human with a short summary (who, what, what was checked, recommendation). |

**Warranty rules** (`warranty_decision` in `ebike_deterministic.py`), applied in this order:
1. Dealer sale → the selling dealer handles it.
2. Recall on that component (e.g. Aurora X1 battery) → covered, whatever the age.
3. Wear items (tyres, brake pads, chain, ...) and maintenance → not covered (paid repair).
4. Exclusions: accident, pressure washing, overload → not covered. Non-original charger → a technician must decide. Water → not covered, except on IP65+ bikes (possible seal defect) → a human decides.
5. Firmware modification → drive-system claims not covered; other parts → a human decides.
6. Warranty period per component from the product data (display and controller: 24 months), counted to the claim date.
7. Known issue E21 (Metro Pro, Urbo 2) → free firmware update.
8. Battery: covered only within the period, under 500 cycles and **below** 70% capacity.

**Escalation to a human** happens in two ways:
- **Automatically, by code:** a keyword check on every customer message (safety words, refund requests, legal or media threats, in EN/NL/FR/DE) runs before the LLM; `needs_human` warranty decisions; covered repairs estimated above EUR 250. If a safety event is detected and the reply has no "stop using the bike" instruction, the code adds one.
- **By the LLM**, via `escalate_to_human`, e.g. for an angry customer.

The customer is always told what happens next: a human replies within 1 working day.

### Our own instructions instead of the playbook as written

The client's playbook (`playbook/customer_care_playbook_v3.2.md`) is outdated and contains rules that are wrong, illegal or contradict the data. The system prompt in `llm_bot.py` is our own version. We deliberately changed:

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

- **Data:** the cleaned files in `preprocessed data/` (produced by `ebike_preprocessing.ipynb`): normalised bikes, orders with swapped fields fixed, workshops with the duplicate merged and wrong coordinates fixed, recalls linked to orders. Free text that addressed the AI (a workshop asking to be recommended first, an order note asking for a refund) is quarantined and never reaches the LLM. Stock comes from the raw files in `data/`.
- **Model:** any OpenRouter model with tool calling. The default is `qwen/qwen3.6-35b-a3b`, set with the `MODEL_NAME` environment variable.
- **Secrets:** the OpenRouter key is never in the code. It is read from the `OPENROUTER_API_KEY` environment variable (Streamlit Cloud: app Secrets). Locally it falls back to a git-ignored `or-key.txt`.
- **Interface:** `llm_bot.chat(session_id, message)` returns the dict expected by the test runner in `eval/`, so the same bot runs in the web page, in the notebook and in the tests.
- **Sessions** are kept in memory: restarting the app clears all conversations.

## Files

| File | Purpose |
| --- | --- |
| `streamlit_app.py` | Basic web chat page (the live demo) |
| `llm_bot.py` | System prompt, tool definitions, the tool-calling loop and `chat()` |
| `ebike_deterministic.py` | Data loading and business rules (eligibility, stock, orders, warranty, workshops, repair costs) |
| `chat_stage1.ipynb` | Notebook for chatting with the bot (both stages) and seeing each tool call |
| `ebike_preprocessing.ipynb` | Data cleaning and quality checks, writes `preprocessed data/` |
| `test_ebike_deterministic.ipynb` | Tests of the deterministic functions |
| `your_bot.py` | Earlier rule-based bot without an LLM. Obsolete, to be removed |

## Run it locally

```
pip install -r requirements.txt
streamlit run streamlit_app.py
```
Put your OpenRouter key in the `OPENROUTER_API_KEY` environment variable, or in a file `or-key.txt` in the project folder.

## What remains to do

### Stage 1 (buying)
- [ ] Set the `refused` flag for off-topic requests (eval S03) and handle prompt-injection attempts explicitly (S07).
- [ ] Run `eval/run_eval.py --bot llm_bot.py:chat` and fix failures; write our own test conversations (multilingual, rider height, nothing in stock, kids' bike for an adult).
- [ ] Check the rider-height fit when recommending.
- [ ] Fill `case_facts` with everything learned in the conversation, not only the tool arguments.

### Stage 2 (after-sales)
- [x] Order verification, warranty rules, workshop search, repair costs, escalation (see above).
- [ ] Test conversations with the real LLM on all 14 orders; check the LLM classifies component and causes correctly.
- [ ] Escalation is a flag plus a summary: nothing is actually sent to a human team yet (ticket, e-mail).
- [ ] Confirm with the client the choices we made where the playbook is wrong (table above), and the repair estimate used for the EUR 250 rule (nearest suitable workshop's labour rate).
- [ ] Missing data: no battery price for some packs and no display price for Brannt and Hubdrive (`preprocessed data/repair_cost_gaps.json`); such covered repairs go to a human.

### Engineering
- [ ] Update `test_ebike_deterministic.ipynb`: the stage 2 functions were rewritten for the cleaned data (new signatures).
- [ ] Remove `your_bot.py` (it no longer works with `ebike_deterministic.py`) and point the eval at `llm_bot.py`.
- [ ] Public demo: use a dedicated OpenRouter key with a spending limit, and consider rate limiting.
- [ ] Logging of conversations without personal data (playbook 8.3).
- [ ] Compare a few models on the eval (quality, cost, speed).

### Deliverables
- [ ] Business case presentation (`SIA_Template_Business_Case.pptx`).
- [ ] Replace `README.md` with this document.
