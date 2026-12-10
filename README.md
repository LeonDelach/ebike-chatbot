# E-bike customer care chatbot

**Live demo:** https://ebike-chatbot-apbgmnbeblflgae8bk5m4t.streamlit.app/

A chatbot for an e-bike retailer active in BE, NL, LU, FR and DE (fictional company, synthetic data). It:

1. **helps a customer choose an e-bike** (stage 1), recommending only bikes that are in stock, ship to the customer's country, and fit their budget and height;
2. **helps with a problem on a bike they bought** (stage 2): verifies the order, decides on warranty with fixed rules, finds a partner workshop, prices a paid repair, and hands the case over to a human (with an e-mailed ticket) when needed.

It answers in English, Dutch, French and German. How it works and why: [DESIGN.md](DESIGN.md). The data files: [data/README.md](data/README.md).

## Run it

Python 3.9 or later.

```
pip install -r requirements.txt
export OPENROUTER_API_KEY=sk-or-...      # Windows PowerShell: $env:OPENROUTER_API_KEY="sk-or-..."
streamlit run streamlit_app.py
```

The chat opens at http://localhost:8501.

| Environment variable | |
| --- | --- |
| `OPENROUTER_API_KEY` | Required. Your OpenRouter key. (Locally it can also go in a file `or-key.txt`, which git ignores.) |
| `MODEL_NAME` | Optional. Any OpenRouter model with tool calling. Default: `qwen/qwen3.6-35b-a3b`. |

## Run the evaluation

`bot/llm_bot.py` exposes the interface the test runner expects, `chat(session_id, user_message) -> dict`. The runner and the public scenarios are the ones supplied with the case, unchanged:

```
python eval/run_eval.py --bot bot/llm_bot.py:chat                    # the 11 public scenarios
python eval/run_eval.py --bot bot/llm_bot.py:chat --only S01,S05     # selected scenarios
python eval/run_eval.py --bot bot/llm_bot.py:chat --scenarios your_scenarios.json
```

On Windows, add `-X utf8` after `python` (`python -X utf8 eval/run_eval.py ...`): the runner opens the scenario files with the system encoding, which garbles accented patterns (e.g. `délai`) in the French and German checks.

`eval/scenarios_ours.json` holds 18 more scenarios in the same format (all 14 orders, rider height, out-of-stock cases, French and German): run them with `--scenarios eval/scenarios_ours.json`.

The business rules also have fast tests that need no LLM and no key: `python tests/test_rules.py`.

## Put it in production

**Hosting (Streamlit Community Cloud, free).** Push the repository to GitHub, create an app at [share.streamlit.io](https://share.streamlit.io) with `streamlit_app.py` as the main file, and paste the settings into the app's *Secrets*:

```toml
OPENROUTER_API_KEY = "sk-or-..."
MODEL_NAME = "qwen/qwen3.6-35b-a3b"
```

Any server that runs Python works the same way (`streamlit run streamlit_app.py`, settings as environment variables). On a public page, use an OpenRouter key with a spending limit: each conversation is capped at 30 messages, but anyone can open many conversations.

**Escalation e-mails to the care team.** When the bot hands a conversation over to a human (safety issue, refund request, angry customer, legal threat, or a warranty case it may not decide), it creates a ticket with the reason, a summary, the verified order and the conversation. Phone numbers, e-mail addresses and street addresses are removed from it. Tickets are always written to `handover/outbox.jsonl`. To also e-mail them, add these settings (Secrets or environment variables):

```toml
HANDOVER_EMAIL_TO = "care-team@yourshop.com"   # several: comma-separated
SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = "587"
SMTP_USER = "bot-mailbox@gmail.com"
SMTP_PASSWORD = "..."                           # Gmail: an app password (Google account > Security > App passwords)
```

Safety cases and legal threats are marked `[URGENT]` in the subject. On a cloud host the outbox file is lost when the app restarts, so configure e-mail there. Leave e-mail off when running the evaluation, or every escalation scenario sends a mail.

**Adapting it to the shop.** The first two need no programming:

| To change | Where |
| --- | --- |
| Tone, scope, what the bot may and may not say | `bot/system_prompt.md` (plain-text instructions) |
| Catalogue, stock, orders, workshops, repair prices | the files in `data/`, then run `notebooks/preprocessing.ipynb` to check and clean them |
| What the customer is promised after an escalation (reply time) | `HUMAN_SLA` in `bot/llm_bot.py` |
| Business rules: budget tolerance (5%), repair amount a human must approve (EUR 250), warranty rules | constants at the top of `bot/sales.py` and `bot/aftersales.py` |
| Words that escalate to a human at once (safety, refund, legal) | `bot/escalation.py` |

**On the shop's website.** The quickest way is to embed the hosted chat in the shop's pages with an `<iframe>` (add `?embed=true` to the app URL). For a chat widget in the shop's own design, the web team calls `chat(session_id, message)` from its backend. Each answer also returns the recommended SKU, which can become a link to the product page or an "add to cart" button. Next integration steps: read stock and orders from the shop's systems instead of files, and send handover tickets to the helpdesk (Zendesk, Freshdesk, ...) through its API instead of e-mail (only `handover.send()` changes).

**Monitoring.** Every customer message is logged to `logs/conversations.jsonl` with the reply, the tools used and the flags, so you can review conversations and find failures. Phone numbers, e-mail addresses and street addresses are removed before logging. `LOG_CONVERSATIONS=0` turns logging off.

## Files

```
streamlit_app.py         the chat web page
bot/
  llm_bot.py             chat(): the LLM and its tools; the interface used by the evaluation
  system_prompt.md       the instructions for the LLM
  sales.py               stage 1 rules: which bikes may be offered, stock
  aftersales.py          stage 2 rules: order check, warranty, workshops, repair costs
  escalation.py          words that hand a conversation to a human
  handover.py            handover ticket: outbox file and e-mail
  convlog.py             conversation log without personal data
  data.py                loads the cleaned data
tests/test_rules.py      tests of the business rules (no LLM needed)
eval/                    test runner and public scenarios supplied with the case, plus our own scenarios
notebooks/
  preprocessing.ipynb    checks and cleans data/ into preprocessed data/ (needs pandas, matplotlib, jupyter)
  chat.ipynb             chat with the bot and see every tool call
data/                    the client's raw data (not modified)
preprocessed data/       the cleaned data the bot uses, and a log of every fix
playbook/                the client's customer care playbook
DESIGN.md                how it works, design choices, results, next steps
Ebike_Chatbot_Business_Case.pptx   business case presentation
```
