import asyncio, os, time, sqlite3, logging
from decimal import Decimal, InvalidOperation
from dotenv import load_dotenv
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder

load_dotenv()
TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_IDS = {int(x) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip().isdigit()}
DB_PATH = os.getenv("DB_PATH", "bot.db")
PAYMENT_BKASH = os.getenv("BKASH_NUMBER", "আপনার বিকাশ নম্বর বসান")
PAYMENT_NAGAD = os.getenv("NAGAD_NUMBER", "আপনার নগদ নম্বর বসান")
PAYMENT_BINANCE = os.getenv("BINANCE_UID_OR_ADDRESS", "আপনার Binance UID/ঠিকানা বসান")
CURRENCY = os.getenv("CURRENCY", "BDT")
ORDER_TIMEOUT_MINUTES = int(os.getenv("ORDER_TIMEOUT_MINUTES", "30"))

logging.basicConfig(level=logging.INFO)
dp = Dispatcher()

def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con

def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users(
          user_id INTEGER PRIMARY KEY, username TEXT, balance REAL NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS products(
          id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
          description TEXT DEFAULT '', price REAL NOT NULL, active INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS payments(
          id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
          method TEXT NOT NULL, amount REAL NOT NULL, txid TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'pending', created INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS orders(
          id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
          product_id INTEGER NOT NULL, amount REAL NOT NULL,
          status TEXT NOT NULL DEFAULT 'processing', created INTEGER NOT NULL,
          deadline INTEGER NOT NULL, delivery_note TEXT DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS ledger(
          id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
          amount REAL NOT NULL, kind TEXT NOT NULL, reference TEXT,
          created INTEGER NOT NULL
        );
        """)

def ensure_user(user_id, username):
    with db() as c:
        c.execute("INSERT OR IGNORE INTO users(user_id,username) VALUES(?,?)", (user_id, username or ""))
        c.execute("UPDATE users SET username=? WHERE user_id=?", (username or "", user_id))

def balance(user_id):
    with db() as c:
        r = c.execute("SELECT balance FROM users WHERE user_id=?", (user_id,)).fetchone()
        return float(r["balance"]) if r else 0.0

def is_admin(user_id): return user_id in ADMIN_IDS

def money(x):
    return f"{x:,.2f} {CURRENCY}"

def home_kb():
    b = InlineKeyboardBuilder()
    b.button(text="💰 Add Balance", callback_data="addbal")
    b.button(text="🛍️ Buy API Package", callback_data="catalog")
    b.button(text="📦 My Orders", callback_data="myorders")
    b.button(text="👛 My Balance", callback_data="mybalance")
    b.button(text="🆘 Support", callback_data="support")
    b.adjust(2,2,1)
    return b.as_markup()

def payment_kb():
    b = InlineKeyboardBuilder()
    b.button(text="bKash Personal", callback_data="pay_bkash")
    b.button(text="Nagad Personal", callback_data="pay_nagad")
    b.button(text="Binance USDT", callback_data="pay_binance")
    b.button(text="⬅️ Back", callback_data="home")
    b.adjust(1)
    return b.as_markup()

@dp.message(CommandStart())
async def start(m: Message):
    ensure_user(m.from_user.id, m.from_user.username)
    await m.answer(
        "স্বাগতম Virtual Number Bot-এ!\\n\\nএখানে অনুমোদিত WhatsApp Business/API প্যাকেজ অর্ডার করতে পারবেন।\\n"
        f"আপনার ব্যালেন্স: {money(balance(m.from_user.id))}",
        reply_markup=home_kb()
    )

@dp.callback_query(F.data == "home")
async def home(q: CallbackQuery):
    await q.message.edit_text(f"Virtual Number Bot\\nআপনার ব্যালেন্স: {money(balance(q.from_user.id))}", reply_markup=home_kb())
    await q.answer()

@dp.callback_query(F.data == "mybalance")
async def mybalance(q: CallbackQuery):
    await q.message.edit_text(f"আপনার ব্যালেন্স: {money(balance(q.from_user.id))}", reply_markup=home_kb())
    await q.answer()

@dp.callback_query(F.data == "addbal")
async def addbal(q: CallbackQuery):
    await q.message.edit_text("পেমেন্ট মেথড নির্বাচন করুন:", reply_markup=payment_kb())
    await q.answer()

@dp.callback_query(F.data.startswith("pay_"))
async def payment_method(q: CallbackQuery):
    method = q.data.split("_",1)[1]
    details = {
        "bkash": ("bKash Personal — Send Money", PAYMENT_BKASH),
        "nagad": ("Nagad Personal — Send Money", PAYMENT_NAGAD),
        "binance": ("Binance USDT", PAYMENT_BINANCE),
    }
    title, dest = details[method]
    await q.message.answer(
        f"{title}\\nপেমেন্টের গন্তব্য: {dest}\\n\\nপেমেন্ট করার পর এই ফরম্যাটে পাঠান:\\n"
        f"/submitpayment {method} AMOUNT TRANSACTION_ID\\n\\nউদাহরণ: /submitpayment {method} 500 TXN123"
    )
    await q.answer()

@dp.message(Command("submitpayment"))
async def submit_payment(m: Message):
    ensure_user(m.from_user.id, m.from_user.username)
    p = (m.text or "").split(maxsplit=3)
    if len(p) != 4 or p[1] not in {"bkash","nagad","binance"}:
        return await m.answer("ফরম্যাট: /submitpayment bkash|nagad|binance AMOUNT TRANSACTION_ID")
    try: amount = float(Decimal(p[2]))
    except (InvalidOperation, ValueError): return await m.answer("সঠিক Amount দিন।")
    if amount <= 0 or len(p[3]) < 4: return await m.answer("Amount বা Transaction ID সঠিক নয়।")
    with db() as c:
        cur = c.execute("INSERT INTO payments(user_id,method,amount,txid,created) VALUES(?,?,?,?,?)",
                        (m.from_user.id,p[1],amount,p[3],int(time.time())))
        pid = cur.lastrowid
    await m.answer(f"পেমেন্ট রিকোয়েস্ট #{pid} জমা হয়েছে। Admin যাচাই করলে ব্যালেন্স যোগ হবে।")
    for aid in ADMIN_IDS:
        try:
            await m.bot.send_message(aid, f"নতুন পেমেন্ট #{pid}\\nUser: {m.from_user.id}\\nMethod: {p[1]}\\nAmount: {money(amount)}\\nTXID: {p[3]}\\nApprove: /approvepayment {pid}\\nReject: /rejectpayment {pid}")
        except Exception: pass

@dp.callback_query(F.data == "catalog")
async def catalog(q: CallbackQuery):
    with db() as c: rows = c.execute("SELECT * FROM products WHERE active=1 ORDER BY id").fetchall()
    if not rows:
        await q.message.edit_text("এখনো কোনো প্যাকেজ যোগ করা হয়নি। Admin পরে প্যাকেজ যোগ করবেন।", reply_markup=home_kb())
    else:
        b = InlineKeyboardBuilder()
        lines = ["উপলব্ধ প্যাকেজ:"]
        for r in rows:
            lines.append(f"#{r['id']} — {r['name']} — {money(r['price'])}\\n{r['description']}")
            b.button(text=f"Buy #{r['id']} · {money(r['price'])}", callback_data=f"buy_{r['id']}")
        b.button(text="⬅️ Back", callback_data="home"); b.adjust(1)
        await q.message.edit_text("\\n\\n".join(lines), reply_markup=b.as_markup())
    await q.answer()

@dp.callback_query(F.data.startswith("buy_"))
async def buy(q: CallbackQuery):
    try: pid = int(q.data.split("_")[1])
    except ValueError: return await q.answer("Invalid item", show_alert=True)
    with db() as c:
        p = c.execute("SELECT * FROM products WHERE id=? AND active=1",(pid,)).fetchone()
        u = c.execute("SELECT balance FROM users WHERE user_id=?",(q.from_user.id,)).fetchone()
        if not p: return await q.answer("প্যাকেজটি পাওয়া যাচ্ছে না।", show_alert=True)
        bal = float(u["balance"]) if u else 0
        if bal < float(p["price"]): return await q.answer("পর্যাপ্ত ব্যালেন্স নেই। আগে Add Balance করুন।", show_alert=True)
        now = int(time.time()); deadline = now + ORDER_TIMEOUT_MINUTES*60
        c.execute("UPDATE users SET balance=balance-? WHERE user_id=?",(p["price"],q.from_user.id))
        cur = c.execute("INSERT INTO orders(user_id,product_id,amount,created,deadline) VALUES(?,?,?,?,?)",
                        (q.from_user.id,pid,p["price"],now,deadline))
        oid = cur.lastrowid
        c.execute("INSERT INTO ledger(user_id,amount,kind,reference,created) VALUES(?,?,?,?,?)",
                  (q.from_user.id,-float(p["price"]),"hold",f"order:{oid}",now))
    await q.message.answer(f"অর্ডার #{oid} তৈরি হয়েছে। {ORDER_TIMEOUT_MINUTES} মিনিটের মধ্যে Admin/Provider প্রসেস করবেন। এই অর্ডার ইউজার নিজে বাতিল করতে পারবেন না।")
    for aid in ADMIN_IDS:
        try: await q.bot.send_message(aid, f"নতুন অর্ডার #{oid}\\nUser: {q.from_user.id}\\nPackage: {p['name']}\\nAmount: {money(float(p['price']))}\\nDeliver: /deliver {oid} NOTE\\nFail+Refund: /fail {oid} REASON")
        except Exception: pass
    await q.answer("অর্ডার তৈরি হয়েছে।")

@dp.callback_query(F.data == "myorders")
async def myorders(q: CallbackQuery):
    with db() as c: rows = c.execute("SELECT o.*,p.name FROM orders o JOIN products p ON p.id=o.product_id WHERE o.user_id=? ORDER BY o.id DESC LIMIT 10",(q.from_user.id,)).fetchall()
    if not rows: s = "আপনার কোনো অর্ডার নেই।"
    else:
        s = "আপনার সাম্প্রতিক অর্ডার:\\n" + "\\n".join([f"#{r['id']} {r['name']} — {r['status']} — {money(float(r['amount']))}" for r in rows])
    await q.message.edit_text(s, reply_markup=home_kb()); await q.answer()

@dp.callback_query(F.data == "support")
async def support(q: CallbackQuery):
    await q.message.answer("সাপোর্টের জন্য Admin-এর সঙ্গে যোগাযোগ করুন।")
    await q.answer()

@dp.message(Command("admin"))
async def admin_help(m: Message):
    if not is_admin(m.from_user.id): return await m.answer("এই কমান্ড শুধু Admin-এর জন্য।")
    await m.answer(
        "ADMIN COMMANDS\\n"
        "/addproduct NAME | PRICE | DESCRIPTION\\n"
        "/delproduct ID\\n"
        "/products\\n"
        "/approvepayment ID\\n/rejectpayment ID\\n"
        "/deliver ORDER_ID DELIVERY_NOTE\\n"
        "/fail ORDER_ID REASON  (auto refund)\\n"
        "/setbalance USER_ID AMOUNT\\n"
        "/stats"
    )

@dp.message(Command("addproduct"))
async def add_product(m: Message):
    if not is_admin(m.from_user.id): return
    raw = (m.text or "")[len("/addproduct"):].strip()
    parts = [x.strip() for x in raw.split("|",2)]
    if len(parts)<2: return await m.answer("ফরম্যাট: /addproduct NAME | PRICE | DESCRIPTION")
    try: price=float(parts[1])
    except ValueError: return await m.answer("সঠিক Price দিন।")
    if price<=0: return await m.answer("Price শূন্যের বেশি হতে হবে।")
    with db() as c:
        cur=c.execute("INSERT INTO products(name,price,description) VALUES(?,?,?)",(parts[0],price,parts[2] if len(parts)>2 else ""))
    await m.answer(f"প্যাকেজ যোগ হয়েছে। ID: {cur.lastrowid}")

@dp.message(Command("delproduct"))
async def del_product(m: Message):
    if not is_admin(m.from_user.id): return
    try: pid=int(m.text.split()[1])
    except Exception: return await m.answer("ব্যবহার: /delproduct ID")
    with db() as c: c.execute("UPDATE products SET active=0 WHERE id=?",(pid,))
    await m.answer("প্যাকেজ নিষ্ক্রিয় করা হয়েছে।")

@dp.message(Command("products"))
async def products(m: Message):
    if not is_admin(m.from_user.id): return
    with db() as c: rows=c.execute("SELECT * FROM products ORDER BY id").fetchall()
    await m.answer("\\n".join([f"#{r['id']} {r['name']} — {money(r['price'])} — {'Active' if r['active'] else 'Off'}" for r in rows]) or "কোনো প্যাকেজ নেই।")

@dp.message(Command("approvepayment"))
async def approve_payment(m: Message):
    if not is_admin(m.from_user.id): return
    try: pid=int(m.text.split()[1])
    except Exception: return await m.answer("ব্যবহার: /approvepayment ID")
    with db() as c:
        p=c.execute("SELECT * FROM payments WHERE id=?",(pid,)).fetchone()
        if not p or p["status"]!="pending": return await m.answer("পেমেন্ট নেই বা আগেই প্রসেস হয়েছে।")
        c.execute("UPDATE payments SET status='approved' WHERE id=?",(pid,))
        c.execute("UPDATE users SET balance=balance+? WHERE user_id=?",(p["amount"],p["user_id"]))
        c.execute("INSERT INTO ledger(user_id,amount,kind,reference,created) VALUES(?,?,?,?,?)",(p["user_id"],p["amount"],"deposit",f"payment:{pid}",int(time.time())))
    await m.answer("পেমেন্ট Approve হয়েছে।")
    try: await m.bot.send_message(p["user_id"],f"আপনার পেমেন্ট #{pid} অনুমোদিত। ব্যালেন্স যোগ হয়েছে: {money(float(p['amount']))}")
    except Exception: pass

@dp.message(Command("rejectpayment"))
async def reject_payment(m: Message):
    if not is_admin(m.from_user.id): return
    try: pid=int(m.text.split()[1])
    except Exception: return await m.answer("ব্যবহার: /rejectpayment ID")
    with db() as c:
        p=c.execute("SELECT * FROM payments WHERE id=?",(pid,)).fetchone()
        if not p or p["status"]!="pending": return await m.answer("পেমেন্ট নেই বা আগেই প্রসেস হয়েছে।")
        c.execute("UPDATE payments SET status='rejected' WHERE id=?",(pid,))
    await m.answer("পেমেন্ট Reject করা হয়েছে।")
    try: await m.bot.send_message(p["user_id"],f"আপনার পেমেন্ট #{pid} Reject হয়েছে।")
    except Exception: pass

@dp.message(Command("deliver"))
async def deliver(m: Message):
    if not is_admin(m.from_user.id): return
    parts=(m.text or "").split(maxsplit=2)
    if len(parts)<2: return await m.answer("ব্যবহার: /deliver ORDER_ID DELIVERY_NOTE")
    try: oid=int(parts[1])
    except ValueError: return await m.answer("সঠিক Order ID দিন।")
    note=parts[2] if len(parts)>2 else "আপনার প্যাকেজ প্রস্তুত।"
    with db() as c:
        o=c.execute("SELECT * FROM orders WHERE id=?",(oid,)).fetchone()
        if not o or o["status"]!="processing": return await m.answer("অর্ডারটি পাওয়া যায়নি বা ইতিমধ্যে প্রসেস হয়েছে।")
        c.execute("UPDATE orders SET status='completed',delivery_note=? WHERE id=?",(note,oid))
        c.execute("INSERT INTO ledger(user_id,amount,kind,reference,created) VALUES(?,?,?,?,?)",(o["user_id"],0,"delivered",f"order:{oid}",int(time.time())))
    await m.answer("অর্ডার Delivered হিসেবে চিহ্নিত হয়েছে।")
    try: await m.bot.send_message(o["user_id"],f"আপনার অর্ডার #{oid} সম্পন্ন হয়েছে।\\n{note}")
    except Exception: pass

@dp.message(Command("fail"))
async def fail_order(m: Message):
    if not is_admin(m.from_user.id): return
    parts=(m.text or "").split(maxsplit=2)
    if len(parts)<2: return await m.answer("ব্যবহার: /fail ORDER_ID REASON")
    try: oid=int(parts[1])
    except ValueError: return await m.answer("সঠিক Order ID দিন।")
    reason=parts[2] if len(parts)>2 else "সার্ভিস দেওয়া সম্ভব হয়নি।"
    with db() as c:
        o=c.execute("SELECT * FROM orders WHERE id=?",(oid,)).fetchone()
        if not o or o["status"]!="processing": return await m.answer("অর্ডারটি পাওয়া যায়নি বা ইতিমধ্যে প্রসেস হয়েছে।")
        c.execute("UPDATE orders SET status='refunded',delivery_note=? WHERE id=?",(reason,oid))
        c.execute("UPDATE users SET balance=balance+? WHERE user_id=?",(o["amount"],o["user_id"]))
        c.execute("INSERT INTO ledger(user_id,amount,kind,reference,created) VALUES(?,?,?,?,?)",(o["user_id"],o["amount"],"refund",f"order:{oid}",int(time.time())))
    await m.answer(f"অর্ডার #{oid} ব্যর্থ হিসেবে চিহ্নিত; ব্যালেন্স ফেরত দেওয়া হয়েছে।")
    try: await m.bot.send_message(o["user_id"],f"অর্ডার #{oid} সম্পন্ন করা যায়নি। {money(float(o['amount']))} ফেরত দেওয়া হয়েছে। কারণ: {reason}")
    except Exception: pass

@dp.message(Command("setbalance"))
async def set_balance(m: Message):
    if not is_admin(m.from_user.id): return
    p=(m.text or "").split()
    if len(p)!=3: return await m.answer("ব্যবহার: /setbalance USER_ID AMOUNT")
    try: uid=int(p[1]); amount=float(p[2])
    except ValueError: return await m.answer("সঠিক User ID ও Amount দিন।")
    ensure_user(uid,"")
    with db() as c:
        old=c.execute("SELECT balance FROM users WHERE user_id=?",(uid,)).fetchone()["balance"]
        delta=amount-float(old)
        c.execute("UPDATE users SET balance=? WHERE user_id=?",(amount,uid))
        c.execute("INSERT INTO ledger(user_id,amount,kind,reference,created) VALUES(?,?,?,?,?)",(uid,delta,"admin_adjustment","admin",int(time.time())))
    await m.answer(f"নতুন ব্যালেন্স: {money(amount)}")

@dp.message(Command("stats"))
async def stats(m: Message):
    if not is_admin(m.from_user.id): return
    with db() as c:
        users=c.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]
        orders=c.execute("SELECT COUNT(*) n FROM orders").fetchone()["n"]
        sales=c.execute("SELECT COALESCE(SUM(amount),0) s FROM orders WHERE status='completed'").fetchone()["s"]
        pending=c.execute("SELECT COUNT(*) n FROM payments WHERE status='pending'").fetchone()["n"]
    await m.answer(f"Users: {users}\\nOrders: {orders}\\nCompleted sales: {money(float(sales))}\\nPending payments: {pending}")

async def timeout_watcher(bot: Bot):
    while True:
        now=int(time.time())
        with db() as c:
            expired=c.execute("SELECT * FROM orders WHERE status='processing' AND deadline<=?",(now,)).fetchall()
            for o in expired:
                c.execute("UPDATE orders SET status='refunded',delivery_note='সময়সীমা শেষ' WHERE id=? AND status='processing'",(o["id"],))
                c.execute("UPDATE users SET balance=balance+? WHERE user_id=?",(o["amount"],o["user_id"]))
                c.execute("INSERT INTO ledger(user_id,amount,kind,reference,created) VALUES(?,?,?,?,?)",(o["user_id"],o["amount"],"timeout_refund",f"order:{o['id']}",now))
        for o in expired:
            try: await bot.send_message(o["user_id"],f"অর্ডার #{o['id']} নির্ধারিত সময়ে সম্পন্ন হয়নি। {money(float(o['amount']))} ব্যালেন্সে ফেরত দেওয়া হয়েছে।")
            except Exception: pass
        await asyncio.sleep(20)

async def main():
    if not TOKEN: raise RuntimeError("BOT_TOKEN .env ফাইলে সেট করুন।")
    if not ADMIN_IDS: raise RuntimeError("ADMIN_IDS-এ আপনার Telegram numeric user ID সেট করুন।")
    init_db()
    bot=Bot(TOKEN)
    asyncio.create_task(timeout_watcher(bot))
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
