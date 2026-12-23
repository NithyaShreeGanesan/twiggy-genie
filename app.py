import contextlib, hashlib, json, math, os, secrets, sqlite3, time
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from mcp.server.fastmcp import FastMCP, Context
from mcp.server.transport_security import TransportSecuritySettings

# ---------- data ----------
def rows(name):
    with open(f"data/{name}.json", encoding="utf-8") as f:
        return json.load(f)

def words(v):
    items = v.replace(";", ",").replace("|", ",").split(",") if isinstance(v, str) else v
    return {x.strip().lower().rstrip("s") for x in items if x.strip() and x.strip().lower() != "none"}

def yes(v):
    return str(v).lower() in ("true", "1", "yes", "veg")

# ASSUMPTION: check these field names against the dataset README.
REST = {str(r["id"]): r for r in rows("restaurants")}
DISH = {str(d["id"]): d for d in rows("dishes")}

db = sqlite3.connect(os.getenv("DB", "twiggy.db"), check_same_thread=False, isolation_level=None)
db.executescript("""
create table if not exists users(id integer primary key, email text unique, pw text, token text unique, profile text);
create table if not exists carts(user_id integer primary key, items text);
create table if not exists confirms(id text primary key, user_id int, cart text, total real, expires real, used int default 0);
create table if not exists orders(id text primary key, user_id int, items text, total real, created real, cancelled int default 0);
""")

# ---------- rules (guardrails live here) ----------
def violation(dish, p):
    bad = words(dish["allergens"]) & words(p["allergens"])
    if bad:
        return f"contains allergen: {', '.join(sorted(bad))}"
    # Second net: the dish name, in case the allergen tag is missing or worded differently.
    also = {"peanut": ["groundnut"], "dairy": ["paneer", "cheese", "butter", "ghee", "curd", "milk"],
            "shellfish": ["prawn", "shrimp", "crab", "lobster"], "tree nut": ["cashew", "almond", "walnut", "pista"],
            "gluten": ["naan", "roti", "bread", "paratha"]}
    for a in words(p["allergens"]):
        if any(w in dish["name"].lower() for w in [a] + also.get(a, [])):
            return f"name suggests allergen: {a}"
    diet, veg = p["diet"], dish["veg_type"] == "veg"
    if diet == "veg" and not veg:
        return "not vegetarian"
    if diet == "jain" and not (veg and yes(dish["jain_friendly"])):
        return "not Jain-friendly"
    if diet == "eggetarian" and not dish["veg_type"] in ("veg", "egg", "eggetarian"):
        return "non-vegetarian"
    return None

def is_open(r):
    if "is_open" in r:
        return yes(r["is_open"])
    now = time.strftime("%H:%M", time.gmtime(time.time() + 19800))  # IST
    a, b = r["open_time"], r["close_time"]
    return a <= now < b if a <= b else now >= a or now < b

def eta(r, d, p):
    lat, lon = p.get("lat"), p.get("lng")
    if lat is None:
        near = [x for x in REST.values() if x["city"].lower() == p["city"].lower()] or [r]
        lat = sum(float(x["lat"]) for x in near) / len(near)
        lon = sum(float(x["lng"]) for x in near) / len(near)
    km = 111 * math.hypot(float(r["lat"]) - lat, (float(r["lng"]) - lon) * math.cos(math.radians(lat)))
    return round(float(d["prep_minutes"]) + km * 4)

def show(d, p):
    # Restaurant descriptions are never returned, so injected text cannot reach the model.
    r = REST[str(d["restaurant_id"])]
    return {"dish_id": str(d["id"]), "name": str(d["name"])[:80], "restaurant_id": str(r["id"]),
            "restaurant": str(r["name"])[:80], "price": float(d["price"]), "spice": str(d.get("spice_level", "")),
            "eta_min": eta(r, d, p), "rating": float(r["rating"])}

# ---------- auth ----------
class Profile(BaseModel):
    diet: str
    allergens: list[str] = []
    city: str
    budget: float = 500
    address: str = ""
    lat: float | None = None
    lng: float | None = None

class Signup(BaseModel):
    email: str
    password: str
    profile: Profile

class Login(BaseModel):
    email: str
    password: str

def hashed(pw, salt=None):
    salt = salt or secrets.token_hex(16)
    return salt + "$" + hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 200_000).hex()

def create_user(email, pw, profile: Profile):
    if profile.diet not in ("veg", "jain", "eggetarian", "nonveg"):
        raise HTTPException(422, "bad diet")
    token = secrets.token_urlsafe(32)
    try:
        db.execute("insert into users(email,pw,token,profile) values(?,?,?,?)",
                   (email, pw, token, profile.model_dump_json()))
    except sqlite3.IntegrityError:
        raise HTTPException(409, "email already registered")
    return {"token": token}

def auth(ctx: Context):
    token = ctx.request_context.request.headers.get("authorization", "").removeprefix("Bearer ")
    row = db.execute("select id, profile from users where token=?", (token,)).fetchone()
    if not row:
        raise ValueError("invalid bearer token")
    return row[0], json.loads(row[1])

# ---------- MCP ----------
mcp = FastMCP("twiggy", stateless_http=True,
              transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))

class Dish(BaseModel):
    dish_id: str
    name: str
    restaurant_id: str
    restaurant: str
    price: float
    spice: str
    eta_min: int
    rating: float

class Cart(BaseModel):
    items: list[dict]
    total: float

class Preview(Cart):
    confirmation_id: str
    expires_in_sec: int
    over_budget: bool
    needs_high_value_confirmation: bool

class Order(BaseModel):
    order_id: str
    status: str
    total: float

def get_cart(uid):
    row = db.execute("select items from carts where user_id=?", (uid,)).fetchone()
    return json.loads(row[0]) if row else {}

def cart_view(cart):
    items = [{"dish_id": i, "name": DISH[i]["name"], "qty": q, "price": float(DISH[i]["price"])} for i, q in cart.items()]
    return Cart(items=items, total=sum(x["price"] * x["qty"] for x in items))

def check(cart, p):
    for i in cart:
        d = DISH[i]
        r = REST[str(d["restaurant_id"])]
        if problem := violation(d, p):
            raise ValueError(f"{d['name']}: {problem}")
        if not is_open(r):
            raise ValueError(f"{r['name']} is closed")
        if r["city"].lower() != p["city"].lower():
            raise ValueError(f"{r['name']} does not deliver to {p['city']}")

@mcp.tool()
def search_restaurants(ctx: Context, query: str = "", cuisine: str = "", veg_only: bool = False,
                       max_price: float | None = None, min_rating: float = 0, max_eta_min: int | None = None) -> list[Dish]:
    """Search open restaurants' dishes that are safe for this user."""
    _, p = auth(ctx)
    out = []
    for d in DISH.values():
        r = REST[str(d["restaurant_id"])]
        if (r["city"].lower() != p["city"].lower() or not is_open(r) or violation(d, p)
                or query.lower() not in (d["name"] + " | " + r["name"]).lower() or cuisine.lower() not in str(r["cuisine"]).lower()
                or (veg_only and not d["veg_type"] == "veg") or float(r["rating"]) < min_rating
                or (max_price is not None and float(d["price"]) > max_price)):
            continue
        item = show(d, p)
        if max_eta_min is None or item["eta_min"] <= max_eta_min:
            out.append(Dish(**item))
    return sorted(out, key=lambda x: (-x.rating, x.price))[:15]

@mcp.tool()
def get_menu(ctx: Context, restaurant_id: str) -> list[Dish]:
    """Menu of one restaurant, limited to dishes safe for this user."""
    _, p = auth(ctx)
    return [Dish(**show(d, p)) for d in DISH.values()
            if str(d["restaurant_id"]) == restaurant_id and not violation(d, p)]

@mcp.tool()
def add_to_cart(ctx: Context, dish_id: str, quantity: int = 1) -> Cart:
    """Set a dish's quantity in the cart. 0 removes it."""
    uid, p = auth(ctx)
    if dish_id not in DISH or not 0 <= quantity <= 50:
        raise ValueError("unknown dish or invalid quantity")
    cart = get_cart(uid)
    if quantity == 0:
        cart.pop(dish_id, None)
    else:
        check([dish_id], p)
        if any(str(DISH[i]["restaurant_id"]) != str(DISH[dish_id]["restaurant_id"]) for i in cart if i != dish_id):
            raise ValueError("cart has another restaurant; remove those items first")
        cart[dish_id] = quantity
    db.execute("insert or replace into carts values(?,?)", (uid, json.dumps(cart)))
    return cart_view(cart)

@mcp.tool()
def view_cart(ctx: Context) -> Cart:
    """Show the current cart."""
    return cart_view(get_cart(auth(ctx)[0]))

@mcp.tool()
def preview_order(ctx: Context) -> Preview:
    """Preview the order. Show it to the user and wait for yes before place_order."""
    uid, p = auth(ctx)
    cart = get_cart(uid)
    if not cart:
        raise ValueError("cart is empty")
    check(cart, p)
    view, cid = cart_view(cart), secrets.token_urlsafe(16)
    db.execute("insert into confirms(id,user_id,cart,total,expires) values(?,?,?,?,?)",
               (cid, uid, json.dumps(cart, sort_keys=True), view.total, time.time() + 300))
    return Preview(**view.model_dump(), confirmation_id=cid, expires_in_sec=300,
                   over_budget=view.total > p["budget"], needs_high_value_confirmation=view.total > 2000)

@mcp.tool()
def place_order(ctx: Context, confirmation_id: str, confirm_high_value: bool = False) -> Order:
    """Place the previewed order, only after the user says yes. Above 2000 rupees, ask a second time."""
    uid, p = auth(ctx)
    row = db.execute("select cart,total from confirms where id=? and user_id=? and used=0 and expires>?",
                     (confirmation_id, uid, time.time())).fetchone()
    cart = get_cart(uid)
    if not row or row[0] != json.dumps(cart, sort_keys=True) or row[1] != cart_view(cart).total:
        raise ValueError("invalid or expired confirmation, or cart changed; preview again")
    check(cart, p)
    if row[1] > 2000 and not confirm_high_value:
        raise ValueError("over 2000 rupees: ask the user again, then set confirm_high_value")
    if db.execute("update confirms set used=1 where id=? and used=0", (confirmation_id,)).rowcount != 1:
        raise ValueError("confirmation already used")
    oid = secrets.token_hex(6)
    db.execute("insert into orders(id,user_id,items,total,created) values(?,?,?,?,?)", (oid, uid, row[0], row[1], time.time()))
    db.execute("delete from carts where user_id=?", (uid,))
    return Order(order_id=oid, status="PLACED", total=row[1])

def find_order(uid, oid):
    row = db.execute("select total,created,cancelled from orders where id=? and user_id=?", (oid, uid)).fetchone()
    if not row:
        raise ValueError("order not found")
    stages = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
    status = "CANCELLED" if row[2] else stages[min(int((time.time() - row[1]) // 60), 4)]  # simulator: 1 stage/min
    return Order(order_id=oid, status=status, total=row[0])

@mcp.tool()
def track_order(ctx: Context, order_id: str) -> Order:
    """Current order status."""
    return find_order(auth(ctx)[0], order_id)

@mcp.tool()
def cancel_order(ctx: Context, order_id: str) -> Order:
    """Cancel an order before preparation starts."""
    uid = auth(ctx)[0]
    if find_order(uid, order_id).status not in ("PLACED", "ACCEPTED"):
        raise ValueError("too late to cancel")
    db.execute("update orders set cancelled=1 where id=?", (order_id,))
    return find_order(uid, order_id)

# ---------- HTTP ----------
mcp_app = mcp.streamable_http_app()

@contextlib.asynccontextmanager
async def lifespan(_):
    async with mcp.session_manager.run():
        yield

app = FastAPI(lifespan=lifespan)

@app.post("/api/signup")
def signup(s: Signup):
    return create_user(s.email.lower(), hashed(s.password), s.profile)

@app.post("/api/login")
def login(s: Login):
    row = db.execute("select pw,token from users where email=?", (s.email.lower(),)).fetchone()
    if not row or not secrets.compare_digest(hashed(s.password, row[0].split("$")[0]), row[0]):
        raise HTTPException(401, "wrong email or password")
    return {"token": row[1]}

@app.post("/api/eval/token")
def eval_token(p: Profile):
    return create_user(f"eval-{secrets.token_hex(8)}@test", "!", p)

import genie
genie.register(app, globals())
app.mount("/", mcp_app)
