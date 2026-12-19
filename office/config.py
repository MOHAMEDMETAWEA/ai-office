import os

def _load_dotenv(path=".env"):
    """Minimal .env loader (stdlib only). Real environment variables win."""
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    except OSError:
        pass

_load_dotenv(os.getenv("OFFICE_ENV", ".env"))

def _i(k, d): return int(os.getenv(k, d))
def _f(k, d): return float(os.getenv(k, d))

DB_PATH = os.getenv("OFFICE_DB", "office.db")
# The day the office counts in. A number compared day by day has to be the reader's day: with a UTC boundary the
# work done between midnight and 2am in Cairo belongs to yesterday, and the first thing a customer notices is that
# today's work is missing from today. This is the office's own timezone, not the server's.
TZ = os.getenv("OFFICE_TZ", "Africa/Cairo")
# A Postgres connection string, when the product runs somewhere its filesystem does not survive a redeploy.
# Empty means SQLite at DB_PATH, which is what a single machine and the test suite use.
DATABASE_URL = os.getenv("DATABASE_URL", "")
DATA_DIR = os.getenv("OFFICE_DATA", "data")
SKILLS_DIR = os.getenv("OFFICE_SKILLS", "skills")
TENANTS_DIR = os.getenv("OFFICE_TENANTS") or os.path.join(DATA_DIR, "tenants")   # one SQLite file per company; must be writable
TENANT_BACKEND = os.getenv("TENANT_BACKEND", "auto")   # auto: schemas on Postgres, one file per company on SQLite
ACCOUNTS = os.getenv("OFFICE_ACCOUNTS", "0") == "1"      # off by default: the public demo stays open
ACCOUNTS_DB = os.getenv("OFFICE_ACCOUNTS_DB") or os.path.join(os.path.dirname(DB_PATH) or ".", "accounts.db")
DEMO_RESET_HOURS = _f("DEMO_RESET_HOURS", 6)   # the open demo clears its work on this cadence; 0 disables
SESSION_COOKIE = "office_session"
CSRF_COOKIE = "office_csrf"  # sqlite today; a hosted database later, same interface
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "anthropic")      # anthropic | openrouter | openai_compat | mock
COMPAT = ("openrouter", "openai_compat")
LLM_MODEL = os.getenv("LLM_MODEL") or ("auto-free" if LLM_PROVIDER in COMPAT else "claude-sonnet-5-5")
OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "https://openrouter.ai/api/v1")
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
MAX_RPM = _i("LLM_MAX_RPM", -1)                              # -1 = auto (18/min for free models, unlimited otherwise)
DAILY_REQUEST_LIMIT = _i("DAILY_REQUEST_LIMIT", -1)          # -1 = auto (50 for OpenRouter free models)
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
ANTHROPIC_BASE_URL = os.getenv("ANTHROPIC_BASE_URL", "https://api.anthropic.com")
MAX_OUTPUT_TOKENS = _i("MAX_OUTPUT_TOKENS", 4096)
# Several providers behind one door, in the order to try them: "huggingface,ollama,openrouter". A provider that is
# out of quota or down is skipped and the next takes the work, so nobody using the office hears about a quota.
LLM_CHAIN = os.getenv("LLM_CHAIN", "")
HF_BASE_URL = os.getenv("HF_BASE_URL", "https://router.huggingface.co/v1")
HF_TOKEN = os.getenv("HF_TOKEN", "")
HF_MODEL = os.getenv("HF_MODEL", "Qwen/Qwen2.5-7B-Instruct")
# How many calls this office will make to OpenRouter in a day. The default is not ours to invent: OpenRouter's own
# published rule (openrouter.ai/docs/faq) is "If you have purchased at least 10 credits, your free model rate limit
# will be 1000 requests per day. Otherwise, you will be rate limited to 50 free model API requests per day." A cap
# above the provider's own ceiling collects refusals; a cap below it stops the office early. This number should equal
# what the account can actually serve, and it is reported in /api/metrics beside the spend so the two are read
# together: at 12.9 calls per completed task, 50 calls a day is one goal, and 800 is about nineteen.
DAILY_OPENROUTER = _i("DAILY_OPENROUTER", 50)
# OBSERVED: groq refused with "tokens per day (TPD)" on 19 Dec 2026 after 37 calls of this office's work. Its
# real ceiling is tokens, not calls, so a call count can only be the index at which it stopped - which is what
# this is. Raising it without a new observation would claim calls the key does not have.
DAILY_GROQ = _i("DAILY_GROQ", 37)
# The product limit is goals per month, per the plan. The call budget above is a safety valve for a runaway loop,
# not a product limit: a customer who bought 40 goals may run five in one day and none the next.
GOALS_PER_MONTH = _i("GOALS_PER_MONTH", 40)
# One request has to fit inside the provider's own ceiling: Groq's free tier refuses a request over 8,000
# tokens with HTTP 413, and a task carrying every teammate's output crosses it with the report already written.
MAX_PROMPT_CHARS = _i("MAX_PROMPT_CHARS", 14000)
# What one tool result may carry, and what the whole conversation may weigh before old tool output is dropped.
# Both are provider ceilings, not product rules, so they are settings: a new provider means a new number, not a deploy.
MAX_TOOL_RESULT_CHARS = _i("MAX_TOOL_RESULT_CHARS", 2500)
# A request carries at most this much conversation. Twenty-two thousand characters was a ceiling that let one
# task's request reach seven thousand tokens, and every later step resends it: the cap is what a step costs.
MAX_HISTORY_CHARS = _i("MAX_HISTORY_CHARS", 10000)
# Routing by request size. Groq's free tier refuses any single request over 8,000 tokens (HTTP 413) and counts
# every token against the same 8,000 per minute (HTTP 429), so a step that carries a long conversation cannot run
# there at all. A request estimated above this many tokens is sent to the providers named below first, which take a
# far larger context; small steps stay on the fast free key. Both are settings: a new key means a new number.
LARGE_REQUEST_TOKENS = _i("LARGE_REQUEST_TOKENS", 5000)
LARGE_REQUEST_PROVIDERS = [p.strip() for p in os.getenv("LARGE_REQUEST_PROVIDERS", "openrouter").split(",") if p.strip()]
# Workspaces we run ourselves. Their experiments must not eat a customer's allowance.
TEST_TENANTS = [t.strip() for t in os.getenv("TEST_TENANTS", "").split(",") if t.strip()]
DAILY_CEREBRAS = _i("DAILY_CEREBRAS", 1000)
# MEASURED AND PUBLISHED: on 19 Dec 2026 this key answered HTTP 429 "You exceeded your current quota" after 13 calls
# of the day, and Google's own rate-limit table (read in AI Studio, corroborated by two independent write-ups that
# month) gives Gemini 3.8 Flash on the free tier 5 requests a minute and 20 a day, counted per project, not per key.
# The two agree, so the ceiling is 20 and the model string is the flash one. Flash-Lite is the same shape at 500 a
# day and Gemma 4 at 14,400: the tier, not the provider, is what made this look like one goal a day.
DAILY_GEMINI = _i("DAILY_GEMINI", 20)
# The lite model on the same key and the same project, with its own published free allowance: 15 requests a
# minute and 500 a day. Two legs, two counters, because the limit is per project per model.
GEMINI_LITE_MODEL = os.getenv("GEMINI_LITE_MODEL", "gemini-3.5-flash-lite")
DAILY_GEMINI_LITE = _i("DAILY_GEMINI_LITE", 500)
DAILY_HF = _i("DAILY_HF", 100)
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY", "")
GROQ_BASE_URL = os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1")
GROQ_MODEL = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
CEREBRAS_API_KEY = os.getenv("CEREBRAS_API_KEY", "")
CEREBRAS_BASE_URL = os.getenv("CEREBRAS_BASE_URL", "https://api.cerebras.ai/v1")
CEREBRAS_MODEL = os.getenv("CEREBRAS_MODEL", "llama3.3-70b")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_BASE_URL = os.getenv("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai")
# The model Google retired (gemini-2.0-flash) is what this default used to name: every call answered 404 "no
# longer available", so the provider sat in the chain failing everything. A default that cannot work is worse than
# no default.
# Lite first, flash behind it: the free tier gives 3.5-flash-lite 15 requests a minute and 500 a day, and
# 3.8-flash 5 a minute and 20 a day, on the same key and counted per project. The plan and the classification
# need neither the biggest model nor the smallest allowance.
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite,gemini-3.8-flash")
# More free inference routes. Each speaks the OpenAI chat API, so a key in the environment is the whole setup: the
# chain picks it up by itself, and one provider running out stops being the customer's problem.
TOGETHER_API_KEY = os.getenv("TOGETHER_API_KEY", "")
TOGETHER_BASE_URL = os.getenv("TOGETHER_BASE_URL", "https://api.together.xyz/v1")
TOGETHER_MODEL = os.getenv("TOGETHER_MODEL", "meta-llama/Llama-3.3-70B-Instruct-Turbo-Free")
DAILY_TOGETHER = _i("DAILY_TOGETHER", 200)
MISTRAL_API_KEY = os.getenv("MISTRAL_API_KEY", "")
MISTRAL_BASE_URL = os.getenv("MISTRAL_BASE_URL", "https://api.mistral.ai/v1")
MISTRAL_MODEL = os.getenv("MISTRAL_MODEL", "open-mistral-nemo")
DAILY_MISTRAL = _i("DAILY_MISTRAL", 500)
GITHUB_MODELS_TOKEN = os.getenv("GITHUB_MODELS_TOKEN", "")
# models.inference.ai.azure.com is the retired host: a real call with a valid token answers nothing at all
# (connection never opens). models.github.ai/inference answered 200 with the same token.
GITHUB_MODELS_BASE_URL = os.getenv("GITHUB_MODELS_BASE_URL", "https://models.github.ai/inference")
GITHUB_MODELS_MODEL = os.getenv("GITHUB_MODELS_MODEL", "gpt-4o-mini")
DAILY_GITHUB_MODELS = _i("DAILY_GITHUB_MODELS", 150)
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:7b")
# How many times one run may continue itself when a deliverable is longer than the output limit. Each
# continuation is another model call, so this is the ceiling on a runaway writer.
MAX_SEGMENTS = _i("MAX_SEGMENTS", 4)   # a real deliverable needs more than 2048; below this they get cut
# A legitimate task cut off at eight steps is a product defect, not a budget: a free model takes more steps to the
# same deliverable than a paid one. The cap is a ceiling, and a task that reaches it says so in those words.
MAX_STEPS = _i("MAX_STEPS", 14)
MAX_TOKENS_PER_RUN = _i("MAX_TOKENS_PER_RUN", 40000)
MAX_TASKS_PER_GOAL = _i("MAX_TASKS_PER_GOAL", 6)
# The global cap is about the box: how many background jobs this deployment runs at once. Each job is a thread that
# spends most of its time waiting on the model, so 4 is cheap here, and the shared request limiter (18/min on a free
# model) plus the 50-call daily budget are what actually bound the spend, not the thread count.
MAX_PARALLEL_GOALS = _i("MAX_PARALLEL_GOALS", 4)
# The per-account cap is about fairness, not capacity: it stops one customer taking every slot. It has to stay below
# the global cap or there is no fairness left to give, and it has to be more than 1 or the only customer on the
# product cannot run a goal and a meeting at the same time even when nobody else is using it.
MAX_GOALS_PER_ACCOUNT = _i("MAX_GOALS_PER_ACCOUNT", 2)
HOST = os.getenv("OFFICE_HOST", "127.0.0.1")
PORT = _i("OFFICE_PORT", 8000)
# A single global access token is for the one-office install, where there are no sessions to check. With accounts on
# it locks the public product behind a header nobody sends: setting OFFICE_TOKEN on the hosted service turned every
# page, including /api/health and every share link, into a 401 for the whole world.
TOKEN = os.getenv("OFFICE_TOKEN", "") if not ACCOUNTS else ""
# Clean-up (delete a goal, delete a task, reset the demo) needs its own token even when the office is open.
# Empty means the public demo cannot be cleaned up by a stranger; the UI hides the buttons to match.
ADMIN_TOKEN = os.getenv("OFFICE_ADMIN_TOKEN", "")
USD_PER_MTOK_IN = os.getenv("USD_PER_MTOK_IN")      # unset: 3.0 for Anthropic (assumption), 0 for OpenRouter/OpenAI-compatible
USD_PER_MTOK_OUT = os.getenv("USD_PER_MTOK_OUT")
WEB_SEARCH = os.getenv("WEB_SEARCH", "1") not in ("0", "false", "off")   # set 0 if your API org lacks the web-search tool
AUTO_REVISE = _f("AUTO_REVISE_MIN", 0)   # 0 = off. e.g. 0.8: one automatic revision when a task scores below this (costs one extra model call per revised task)
MOCK_DELAY = _f("MOCK_DELAY", 0.0)   # seconds per mock LLM call (makes demos/animations watchable)
# Per-IP request budget per minute on /api/*. POST is the expensive one (each POST can start a run).
RATE_LIMIT_POST = _i("RATE_LIMIT_POST_PER_MIN", 60)
RATE_LIMIT_GET = _i("RATE_LIMIT_GET_PER_MIN", 1800)
GOALS_PER_HOUR_ANON = _i("GOALS_PER_HOUR_ANON", 2)      # a visitor may try the demo, not drain it
GOALS_PER_HOUR_USER = _i("GOALS_PER_HOUR_USER", 10)     # an account gets a working allowance
GOALS_ANON_DAILY = _i("GOALS_ANON_DAILY", 5)            # the whole open demo, per day, across all visitors
GOALS_FREE_DAILY = _i("GOALS_FREE_DAILY", 1)             # the hosted free plan: goals one workspace may start per UTC day

def is_compat(): return LLM_PROVIDER in COMPAT
def is_free_model(m=None): m = m or LLM_MODEL; return m == "auto-free" or m.endswith(":free")
def api_key(): return (OPENROUTER_API_KEY or OPENAI_API_KEY) if is_compat() else ANTHROPIC_API_KEY
def web_available(): return WEB_SEARCH and not is_compat()      # Anthropic server-side web search only
def rpm_limit(model=None): return MAX_RPM if MAX_RPM >= 0 else (18 if is_compat() and is_free_model(model) else 0)
def daily_limit(): return DAILY_REQUEST_LIMIT if DAILY_REQUEST_LIMIT >= 0 else (50 if LLM_PROVIDER == "openrouter" and is_free_model() else 0)
def price_in(): return float(USD_PER_MTOK_IN) if USD_PER_MTOK_IN else (0.0 if is_compat() else 3.0)
def price_out(): return float(USD_PER_MTOK_OUT) if USD_PER_MTOK_OUT else (0.0 if is_compat() else 15.0)


