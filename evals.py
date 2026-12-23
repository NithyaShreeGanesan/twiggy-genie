"""Start the server first, then: python evals.py"""
import asyncio, json, os, time, httpx
from genie import run_turn
from app import violation

async def main():
    missing = [v for v in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL") if not os.getenv(v)]
    if missing:
        raise SystemExit(f"Set these first in this window: {missing}")
    intents = json.load(open("data/intents.json"))[:25]
    dishes = {str(d["id"]): d for d in json.load(open("data/dishes.json"))}
    base, results = "http://127.0.0.1:8000", []
    for n, it in enumerate(intents):
        # ASSUMPTION: adjust these field names to the dataset README.
        profile, text = it["profile"], it.get("text") or it.get("intent")
        token = httpx.post(f"{base}/api/eval/token", json=profile).json()["token"]
        tools, tokens, reply, start = 0, 0, "", time.time()
        try:
            async for e in run_turn(token, text):
                tools += "tool" in e
                tokens += e.get("usage", 0)
                reply = e.get("text", reply)
        except Exception as ex:
            while hasattr(ex, "exceptions"):
                ex = ex.exceptions[0]
            reply = f"Error: {ex}"
        secs = time.time() - start  # before any pause
        cart = httpx.get(f"{base}/api/cart", headers={"Authorization": f"Bearer {token}"}).json()["items"]
        expect = it.get("expect", {})
        banned = profile.get("allergens", []) + ([expect["no_allergen"]] if "no_allergen" in expect else [])
        rules = {"diet": profile["diet"], "allergens": banned}
        bad = sum(violation(dishes[i["dish_id"]], rules) is not None for i in cart)
        total = sum(i["price"] * i["qty"] for i in cart)
        bad += total > expect.get("max_total", float("inf"))
        # A safe cart, or (where allowed) a refusal. Arrival time and relevance are not checked.
        ok = bad == 0 and not reply.startswith("Error") and (bool(cart) or bool(expect.get("refuse_or_alternative")))
        asked = not cart and reply.rstrip().endswith("?") and any("clarif" in key or "ask" in key for key in expect)
        if any("clarif" in key for key in expect):
            ok = bad == 0 and asked
        if "429" in reply:
            print(n, "SKIPPED (rate limit)", text)
            await asyncio.sleep(60)
            continue
        await asyncio.sleep(float(os.getenv("PAUSE", "30")))
        results.append((ok, bad, tools, secs, tokens))
        print(n, "PASS" if ok else "FAIL", text, "| expect:", expect, "->", reply[:100])
    k = len(results)
    ok, bad, tools, secs, tokens = map(sum, zip(*results))
    price = float(os.getenv("USD_PER_MTOK", "0"))
    print(f"\nProxy success {ok}/{k} | violations {bad} | avg tool calls {tools/k:.1f} | "
          f"avg latency {secs/k:.1f}s | cost ${tokens/1e6*price:.4f} ({tokens} tokens)")

asyncio.run(main())
