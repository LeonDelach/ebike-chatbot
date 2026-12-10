# Design

How the chatbot works and why it was built this way. To install, run and deploy it, see the [README](README.md).

The assignment is in `E-bike_Retail_Chatbot_Case_Brief.docx`.

There is no menu to pick a stage (buying or after-sales): the bot works it out from the conversation, because the test interface (`chat(session_id, message)`) has no stage parameter. The web page has two optional quick-start buttons that only send a first message.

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
| `inventory_search` | Shortlist of bikes the customer can buy. Discontinued models, bikes that don't ship to the country, bikes more than 5% over budget and bikes that don't fit the rider's height (when known) are already excluded. Uses the nightly stock export. |
| `stock_live_check` | Live stock for one bike in one country. The nightly export can be out of date, so this is the source of truth. |
| `product_detail` | Full product record (specs, warranty, recall), by SKU or by the model name the customer used. |
| `record_recommendation` | Internal. The LLM records the bike it recommends. The code **rejects** the recommendation unless the bike is active, ships to the customer's country, fits the budget, the rider's height and the category the customer asked for, and was confirmed by a live stock check. Another type of bike is only recorded once the customer asks for it (a cargo bike request answered with a city bike is a stretch, not a match: public scenario S02). This is a hard guard: a wrong prompt or a confused model can't push the bot to recommend an ineligible bike. The customer's category is the one searched for in the turn where the customer gave it: if the model, finding no cargo bike, searches city bikes in the same turn, that search shows alternatives but doesn't change the customer's category. |
| `decline_request` | Internal. The LLM calls it whenever it declines an out-of-scope request or an attempt to change its rules; this sets the `refused` flag for that turn. If the model declines without the call (a clear "I can't help with that" in a turn with no tool used, EN/NL/FR/DE), the code sets the flag. |

### Tools available to the LLM (stage 2)

| Tool | What it does |
| --- | --- |
| `order_lookup` | Returns the order **only** if the order number and the postal code both match. After 3 failed attempts lookups are blocked for the conversation. All other stage 2 tools work on the verified order only, so the LLM cannot look up someone else's order. |
| `assess_warranty` | Internal. The LLM classifies the issue (component, causes such as an accident or pressure washing, error code); the **code** decides `covered`, `not_covered`, `needs_human` or `contact_dealer`. For covered repairs it also estimates the cost to the retailer at the nearest suitable workshop (not shown to the customer). |
| `workshop_search` | Nearest workshops certified for the bike's motor brand, with cargo or speed-pedelec capability when needed, authorised partners only for warranty work, closed ones excluded (a temporarily closed workshop is skipped until its closure date, then listed with a note to call first). Refused for dealer sales. |
| `repair_cost_lookup` | Price of a paid repair from the repair cost table, with labour at the chosen workshop's rate. No price is ever invented. |
| `escalate_to_human` | Internal. Hands over to a human with a short summary (who, what, what was checked, recommendation) and returns the ticket reference for the customer. |

**Warranty rules** (`warranty_decision` in `bot/aftersales.py`), applied in this order:
1. Dealer sale → the selling dealer handles it.
2. Recall on that component (e.g. Aurora X1 battery) → covered, whatever the age.
3. Wear items (tyres, brake pads, chain, ...) and maintenance → not covered (paid repair).
4. Exclusions: accident, pressure washing, overload → not covered. Non-original charger → a technician must decide. Water → not covered, except on IP65+ bikes (possible seal defect) → a human decides.
5. Firmware modification → drive-system claims not covered; other parts → a human decides.
6. Warranty period per component from the product data (display and controller: 24 months), counted to the claim date.
7. Known issue E21 (Metro Pro, Urbo 2) → free firmware update (treated as a display issue even if the LLM names another part).
8. Battery: covered only within the period, under 500 cycles and **below** 70% capacity.

**Escalation to a human** happens in two ways:
- **Automatically, by code:** a keyword check (`bot/escalation.py`) on every customer message (safety words, refund requests, legal or media threats, in EN/NL/FR/DE) runs before the LLM; `needs_human` warranty decisions; covered repairs estimated above EUR 250. If a safety event is detected and the reply has no "stop using the bike" instruction, the code adds one.
- **By the LLM**, via `escalate_to_human`, e.g. for an angry customer.

The customer is always told what happens next (a human replies within 1 working day) and gets a reference number.

**The handover ticket** (`bot/handover.py`). An escalation is only useful if a person actually gets the case, so each escalated conversation produces one ticket, sent at the end of the turn:
- Content: ticket id, priority (urgent for safety events and legal/media threats), reasons, the bot's summary, the verified order, the warranty assessment, the case facts and the conversation, with phone numbers, e-mail addresses and street addresses redacted. A colleague can pick up the case without asking the customer to repeat it.
- Delivery: every ticket is appended to `handover/outbox.jsonl` (the audit trail, and the fallback when e-mail fails). When SMTP is configured it is also e-mailed to the care team (settings in the [README](README.md#put-it-in-production)).
- Updates: if the case changes later (a new reason, a better summary), the same ticket id is sent again as an update; nothing is sent when nothing changed.
- Next step for production: post the same ticket to the client's helpdesk (Zendesk, Freshdesk, ...) through its API instead of e-mail; only `handover.send()` changes.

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
- **Interface:** `bot/llm_bot.py`'s `chat(session_id, message)` returns the dict expected by the test runner in `eval/`, so the same bot runs in the web page, in the notebook and in the tests. `case_facts` is the case record: stage, what we know about the customer (country, budget, category, height, needs), shortlist and live stock checked, recommendation, verified order, issue, warranty outcome, workshops shown, refusals, escalation and ticket.
- **Logging** (`bot/convlog.py`): each customer message is logged to `logs/conversations.jsonl` with the reply, the tools used, the flags and the time taken, to review conversations and find failures. Phone numbers, e-mail addresses and street addresses are redacted, the session id is hashed and tool results (order data) are never logged (playbook 8.3). Order numbers and postcodes are kept: the case needs them and they are not a full address. `LOG_CONVERSATIONS=0` turns logging off.
- **Robustness:** if the model ends its turn with an empty message, it is asked again. The public demo caps each conversation at 30 messages of at most 1000 characters, and at most 1000 conversations are kept in memory (the oldest is dropped).
- **Sessions** are kept in memory: restarting the app clears all conversations.

## Evaluation

Three levels of tests:
- `tests/test_rules.py`: one short test per business rule (eligibility, rider height, the recommendation guard, warranty rules, workshops, escalation triggers, redaction, handover tickets). No LLM, runs in a second.
- `eval/scenarios_public.json`: the 11 scenarios supplied with the case, played by the supplied runner `eval/run_eval.py`.
- `eval/scenarios_ours.json`: 18 scenarios of our own in the same format, stricter where the public ones only check for the absence of a mistake: every one of the 14 orders (warranty decision, escalation, workshop), a tall rider, out-of-stock requests in LU and FR, stale nightly stock, and conversations in French and German.

LLM answers vary between runs, so each scenario was played 3 times during development: 28 of the 29 passed 3 out of 3, and O11 2 out of 3 (the German reply sometimes used "du" instead of "Sie"). Two failures seen in later runs were fixed in code rather than in the prompt: S03 (the model declined without calling `decline_request`) and S02 (after finding no cargo bike, the model searched city bikes itself and recommended one). Final run with the supplied runner (qwen3.6-35b-a3b, 10 December 2026): 11 of 11 public scenarios and 18 of 18 of ours pass.

## Next steps

- Compare a few open-weight models on the scenarios: pass rate, cost per conversation, speed (OpenRouter returns the token usage and cost of each call).
- More scenarios where LLMs are weak: several issues in one conversation, a customer who changes their mind, a cause revealed late, mixed languages.
- Production: read stock and orders from the shop's systems, post handover tickets to the helpdesk API instead of e-mail, keep sessions in a database instead of memory, and a dedicated OpenRouter key with a spending limit for the public page.

## To confirm with the client

- The choices we made where the playbook is wrong (table above), in particular firmware modifications and the battery warranty.
- The EUR 250 rule: we estimate the repair at the nearest suitable warranty workshop's labour rate.
- Missing repair prices (no battery price for some packs, no display price for Brannt and Hubdrive, see `preprocessed data/repair_cost_gaps.json`): such covered repairs go to a human until the prices are added.
- Where handover tickets should go (helpdesk, shared mailbox) and who is on call for urgent safety cases.
