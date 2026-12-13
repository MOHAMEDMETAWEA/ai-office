"""Company profile (name + business type) and a suggested starter team. Suggestions only: hiring still needs approval."""
from . import catalog, db

# No default owner. A hardcoded one put the same person's name on every new customer's office, which is a
# small line in code and an embarrassing thing to hand someone. The owner comes from the account, or from the
# person typing it in the card; empty means nobody has said yet.
DEFAULT_OWNER = ""
TYPES = {
 "ecommerce": ("Online store", ["customer-service", "marketing", "social-media", "ads-manager", "accountant"]),
 "services": ("Service business", ["sales-rep", "customer-service", "marketing", "accountant", "operations"]),
 "clinic": ("Clinic or health practice", ["customer-service", "social-media", "accountant", "operations"]),
 "restaurant": ("Restaurant or cafe", ["social-media", "customer-service", "operations", "accountant"]),
 "realestate": ("Real estate", ["sales-rep", "marketing", "social-media", "legal", "customer-service"]),
 "agency": ("Marketing agency", ["marketing", "social-media", "ads-manager", "data-analyst", "sales-rep"]),
 "software": ("Software or SaaS", ["sales-rep", "customer-service", "marketing", "data-analyst", "hiring-manager"]),
 "education": ("Education or training", ["marketing", "social-media", "customer-service", "operations"]),
 "other": ("Other", ["marketing", "customer-service", "operations"]),
}

def _meta(k, v=None):
    db.x("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT)")
    if v is None:
        r = db.q1("SELECT v FROM meta WHERE k=?", (k,)); return r["v"] if r else ""
    db.meta_put(k, v)

def types(): return [{"key": k, "label": v[0]} for k, v in TYPES.items()]

def get():
    t = _meta("company_type"); name = _meta("company_name")
    rec = []
    if t in TYPES:
        rows = {c["key"]: c for c in catalog.listing()}
        rec = [rows[k] for k in TYPES[t][1]]
    return {"owner": _meta("owner_name") or DEFAULT_OWNER, "name": name, "type": t if t in TYPES else "", "types": types(), "recommended": rec}

def save(name, t, owner=""):
    name = (name or "").strip(); owner = (owner or "").strip() or DEFAULT_OWNER
    if owner and not (2 <= len(owner) <= 40): raise ValueError("owner name must be 2 to 40 characters")
    if not (2 <= len(name) <= 60): raise ValueError("company name must be 2 to 60 characters")
    if t not in TYPES: raise ValueError("unknown business type")
    _meta("company_name", name); _meta("company_type", t); _meta("owner_name", owner); return get()

def request_team():
    c = get()
    if not c["type"]: raise ValueError("save the company first")
    made = []
    for r in c["recommended"]:
        if r["hired"] or r["pending"]: continue
        try: made.append(catalog.request_hire(r["key"]))
        except ValueError: continue          # e.g. a teammate with that name or role already exists: skip it, keep the rest
    return made
