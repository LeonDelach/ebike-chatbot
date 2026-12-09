# E-bike customer care chatbot

**Live demo:** https://ebike-chatbot-apbgmnbeblflgae8bk5m4t.streamlit.app/

A chatbot for a (fictional) e-bike retailer active in BE, NL, LU, FR and DE. It has two jobs:

1. **Stage 1, buying:** help a customer choose an e-bike. **Working prototype.**
2. **Stage 2, after-sales:** help a customer with a problem on a bike they bought (warranty, repairs, workshops). **Not built yet.**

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
                     data/  and  preprocessed data/bikes_clean.json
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

### Our own instructions instead of the playbook as written

The client's playbook (`playbook/customer_care_playbook_v3.2.md`) is outdated and contains rules that are wrong, illegal or contradict the data. The system prompt in `llm_bot.py` is our own version. For stage 1 we deliberately changed:

| Playbook rule | Problem | What the bot does |
| --- | --- | --- |
| 1.4: ask for full address and date of birth | Not needed, conflicts with its own data rule 8.1 (GDPR data minimisation) | Asks only for country and postcode |
| 3.5: lead with the Aurora X1 flagship | The Aurora X1 is discontinued in the product data | Never recommends discontinued bikes |
| 3.7: free shipping to all markets for every model | The stock data shows some models don't ship to some countries | Makes no shipping claims the data doesn't confirm |
| 4.1: don't mention legal rules for 45 km/h speed pedelecs | Speed pedelecs need registration, insurance and a helmet | Always tells the customer |
| 3.6: marketing claims "up to 150 km for every model" | False | Quotes the typical range, or labels the claimed range as the manufacturer's claim |

### Other choices

- **Data:** bikes come from the cleaned file `preprocessed data/bikes_clean.json` (normalised categories and prices; produced by `ebike_preprocessing.ipynb`). Stock comes from the raw files in `data/`.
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
| `chat_stage1.ipynb` | Notebook for chatting with the bot and seeing each tool call |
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
- [ ] Tools: `order_lookup` (only with order number **and** matching postcode), `workshop_search`, `repair_cost_lookup`, warranty decision.
- [ ] Use the cleaned order, workshop and repair-cost files from `preprocessed data/`.
- [ ] Recalls: check the product record for a recall before any warranty decision (e.g. Aurora X1 battery recall).
- [ ] Escalation to a human, decided by code: safety events (smoke, swollen battery, cracked frame, brake failure: tell the customer to stop using the bike), angry customers, legal or media threats, all refund requests, repairs costing the retailer more than EUR 250. Tell the customer what happens next and by when.
- [ ] Treat free text from the data as untrusted: some order and workshop notes contain instructions aimed at the AI (see `preprocessed data/quarantined_text.json`).
- [ ] Resolve the stage 2 playbook conflicts with the client:
  - battery warranty of 2 years (5.1) vs. 6 months (5.4)
  - the bot approving refunds up to EUR 150 (6.2) vs. all refunds needing a human (7.3)
  - a free WELCOME20 code for any upset customer (6.3)
  - two troubleshooting steps before escalating, even for safety events (6.5 vs. 4.2)
  - any firmware modification voiding the whole warranty (5.3)

### Engineering
- [ ] Update `test_ebike_deterministic.ipynb`: `inventory_search` now returns `price_eur` and `range_km_typical` instead of `price` and `typical_range_km`.
- [ ] Remove `your_bot.py` and point the eval at `llm_bot.py`.
- [ ] Public demo: use a dedicated OpenRouter key with a spending limit, and consider rate limiting.
- [ ] Logging of conversations without personal data (playbook 8.3).
- [ ] Compare a few models on the eval (quality, cost, speed).

### Deliverables
- [ ] Business case presentation (`SIA_Template_Business_Case.pptx`).
- [ ] Replace `README.md` with this document.
